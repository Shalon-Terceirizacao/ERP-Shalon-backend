"""Testes do dashboard operacional com SQLite isolado (sem PostgreSQL)."""

import unittest
from datetime import date, datetime, timedelta, timezone
from uuid import UUID
from unittest.mock import patch

import jwt
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.colaboradores import Colaborador
    from core.models.operacional import Alocacao, FeriasColaborador, PostoTrabalho, Substituicao
    from modules.dashboard import repository, service
    from modules.dashboard.routes import bp

HOJE = date(2025, 1, 15)


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        for model in (Colaborador, FeriasColaborador, Substituicao, Alocacao, PostoTrabalho):
            model.__table__.create(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self._povoar()
        session_patch = patch.object(repository, "SessionLocal", self.Session)
        session_patch.start()
        self.addCleanup(session_patch.stop)

        self.secret = "chave-de-teste"
        cfg = patch.object(Config, "JWT_SECRET_KEY", self.secret)
        cfg.start()
        self.addCleanup(cfg.stop)
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(bp, url_prefix="/api/v1/dashboard")
        self.client = app.test_client()

    def _povoar(self):
        with self.Session() as db:
            db.add_all([
                Colaborador(colaborador_id=1, nome="Ana", situacao="Ativo"),
                Colaborador(colaborador_id=2, nome="Bruno", situacao="ativo"),  # case-insensitive
                Colaborador(colaborador_id=3, nome="Carla", situacao="Ativo", data_demissao=date(2024, 12, 1)),  # demitida
                Colaborador(colaborador_id=4, nome="Davi", situacao="Inativo"),
            ])
            # Férias: #1 cobre jan (em férias no mês), #2 começa em 5 dias (próxima), #3 fora
            db.add_all([
                FeriasColaborador(ferias_id=1, colaborador_id=1, contrato_id=UUID("11111111-1111-1111-1111-111111111111"),
                                  data_inicio=date(2025, 1, 10), data_fim=date(2025, 1, 25), status_ferias="EM_ANDAMENTO"),
                FeriasColaborador(ferias_id=2, colaborador_id=2, contrato_id=UUID("11111111-1111-1111-1111-111111111111"),
                                  data_inicio=HOJE + timedelta(days=5), data_fim=HOJE + timedelta(days=20), status_ferias="AGENDADA"),
                FeriasColaborador(ferias_id=3, colaborador_id=4, contrato_id=UUID("11111111-1111-1111-1111-111111111111"),
                                  data_inicio=date(2025, 3, 1), data_fim=date(2025, 3, 10), status_ferias="AGENDADA"),
                # Cancelada e sobrepondo janeiro: NÃO deve contar em nenhum card.
                FeriasColaborador(ferias_id=4, colaborador_id=3, contrato_id=UUID("11111111-1111-1111-1111-111111111111"),
                                  data_inicio=HOJE + timedelta(days=2), data_fim=date(2025, 1, 28), status_ferias="CANCELADA"),
            ])
            db.add_all([
                PostoTrabalho(posto_id=10, nome_posto="Portaria - Hospital", ativo=True),
                Alocacao(alocacao_id=1, colaborador_id=2, posto_id=10,
                         data_inicio=date(2024, 1, 1), data_fim=None, status_alocacao="ativa"),
            ])
            # Substituições: #1 EM_ANDAMENTO (conta), #2 CONCLUIDA (não conta)
            db.add_all([
                Substituicao(substituicao_id=1, colaborador_titular_id=1, posto_id=10, motivo_substituicao="Férias",
                             data_inicio=date(2025, 1, 10), data_fim=date(2025, 1, 25), status_substituicao="EM_ANDAMENTO"),
                Substituicao(substituicao_id=2, colaborador_titular_id=1, posto_id=10, motivo_substituicao="Férias",
                             data_inicio=date(2024, 12, 1), data_fim=date(2024, 12, 20), status_substituicao="CONCLUIDA"),
            ])
            db.commit()

    def _headers(self, role="admin"):
        token = jwt.encode({"sub": "00000000-0000-0000-0000-000000000001", "role": role,
                            "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                           self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def test_resumo_calcula_indicadores(self):
        resumo = service.montar_resumo(hoje=HOJE)["data"]
        self.assertEqual(resumo["colaboradores_ativos"], 2)       # Ana + Bruno
        self.assertEqual(resumo["em_ferias_no_mes"], 2)           # férias #1 e #2 (ambas tocam janeiro)
        self.assertEqual(resumo["substituicoes_em_andamento"], 1)  # subst #1
        self.assertEqual(resumo["proximas_ferias"]["total"], 1)    # férias #2
        destaque = resumo["proximas_ferias"]["destaques"]
        self.assertEqual(len(destaque), 1)
        self.assertEqual(destaque[0]["colaborador"], "Bruno")
        self.assertEqual(destaque[0]["posto"], "Portaria - Hospital")

    def test_banco_vazio_retorna_zeros(self):
        with self.Session() as db:
            for model in (Substituicao, FeriasColaborador, Alocacao, PostoTrabalho, Colaborador):
                db.query(model).delete()
            db.commit()
        resumo = service.montar_resumo(hoje=HOJE)["data"]
        self.assertEqual(resumo["colaboradores_ativos"], 0)
        self.assertEqual(resumo["em_ferias_no_mes"], 0)
        self.assertEqual(resumo["proximas_ferias"]["destaques"], [])

    def test_rota_exige_autenticacao(self):
        self.assertEqual(self.client.get("/api/v1/dashboard").status_code, 401)

    def test_rota_exige_permissao(self):
        self.assertEqual(self.client.get("/api/v1/dashboard", headers=self._headers("usuario")).status_code, 403)

    def test_rota_sucesso(self):
        for path in ("/api/v1/dashboard", "/api/v1/dashboard/"):
            with self.subTest(path=path):
                r = self.client.get(path, headers=self._headers("gerencia"))
                self.assertEqual(r.status_code, 200)
                self.assertTrue(r.get_json()["success"])
                self.assertIn("colaboradores_ativos", r.get_json()["data"])


if __name__ == "__main__":
    unittest.main()
