"""Testes de GET /api/v1/colaboradores/me (perfil próprio, app mobile)."""

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
from flask import Flask
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.colaboradores import Colaborador
    from core.models.conta_colaborador import ContaColaborador
    from core.models.contas import Conta
    from modules.colaboradores import repository, service
    from modules.colaboradores.routes import bp

ME = "/api/v1/colaboradores/me"

CONTA_ANA = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
CONTA_ADMIN = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
CONTA_ORFA = UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")

# Colunas que o perfil próprio não deve devolver.
CAMPOS_PROIBIDOS = (
    "salario_base", "beneficios", "banco", "agencia", "conta", "tipo_conta",
    "pix_chave", "observacoes", "cargo_id", "data_ultima_avaliacao",
    "data_exame_medico", "validade_cnh", "criado_em", "criado_por",
    "atualizado_em", "atualizado_por",
)


class PerfilProprioTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        Colaborador.__table__.create(self.engine)
        # `conta` é criada só para resolver a FK de conta_colaborador;
        # este teste não insere contas.
        Conta.__table__.create(self.engine)
        ContaColaborador.__table__.create(self.engine)
        Session = sessionmaker(bind=self.engine)
        self.Session = Session
        with Session() as db:
            db.add_all([
                Colaborador(
                    colaborador_id=1, nome="Ana Souza", cpf="529.982.247-25",
                    rg="1234567", data_nascimento=date(1990, 6, 15), sexo="F",
                    estado_civil="Solteira", nacionalidade="Brasileira",
                    email="ana@shalon.com.br", telefone="(81) 98888-0001",
                    cep="50000-000", logradouro="Rua A", numero="10",
                    complemento="Apto 2", bairro="Boa Viagem", cidade="Recife",
                    estado="PE", cargo="Analista", centro_de_custo="Operações",
                    tipo_contrato="CLT", carga_horaria_semanal=44,
                    data_admissao=date(2024, 1, 10), situacao="Ativo",
                    contato_emergencia_nome="Bruno", contato_emergencia_telefone="81999990000",
                    contato_emergencia_parentesco="Irmão",
                    # Nada abaixo deve sair na resposta.
                    salario_base=Decimal("3500.50"), beneficios="VT, VR",
                    banco="Banco do Brasil", agencia="1234", conta="56789-0",
                    tipo_conta="Corrente", pix_chave="ana@pix.com",
                    observacoes="Observação interna do RH",
                    criado_em=datetime(2024, 1, 10, 8, 30), criado_por="rh@shalon.com.br",
                ),
                Colaborador(colaborador_id=2, nome="Outro Colaborador",
                            cpf="111.444.777-35", email="outro@shalon.com.br",
                            salario_base=Decimal("9999.99")),
            ])
            db.add_all([
                ContaColaborador(conta_id=CONTA_ANA, colaborador_id=1),
                # Vínculo apontando para colaborador que não existe mais.
                ContaColaborador(conta_id=CONTA_ORFA, colaborador_id=99),
            ])
            db.commit()

        self.sql = []
        event.listen(self.engine, "before_cursor_execute",
                     lambda *args: self.sql.append(args[2]))
        session_patch = patch.object(repository, "SessionLocal", Session)
        session_patch.start()
        self.addCleanup(session_patch.stop)

        self.secret = "chave-exclusiva-dos-testes-nao-usar-em-producao"
        config = patch.object(Config, "JWT_SECRET_KEY", self.secret)
        config.start()
        self.addCleanup(config.stop)

        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(bp, url_prefix="/api/v1/colaboradores")
        self.client = app.test_client()

    def headers(self, conta_id=CONTA_ANA, role="colaborador"):
        token = jwt.encode({
            "sub": str(conta_id), "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    # --- sucesso -----------------------------------------------------------
    def test_devolve_o_perfil_da_conta_autenticada(self):
        response = self.client.get(ME, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIs(payload["success"], True)
        data = payload["data"]
        self.assertEqual(data["colaborador_id"], 1)
        self.assertEqual(data["nome"], "Ana Souza")
        self.assertEqual(data["cpf"], "529.982.247-25")
        self.assertEqual(data["email"], "ana@shalon.com.br")
        self.assertEqual(data["data_nascimento"], "1990-06-15")
        self.assertEqual(data["cidade"], "Recife")
        self.assertEqual(data["cargo"], "Analista")
        self.assertEqual(data["carga_horaria_semanal"], 44)
        self.assertEqual(data["data_admissao"], "2024-01-10")
        self.assertEqual(data["contato_emergencia_nome"], "Bruno")
        self.assertIs(data["ativo"], True)

    def test_idade_calculada(self):
        data = self.client.get(ME, headers=self.headers()).get_json()["data"]
        hoje = date.today()
        esperada = hoje.year - 1990 - ((hoje.month, hoje.day) < (6, 15))
        self.assertEqual(data["idade"], esperada)

    def test_campos_do_contrato(self):
        data = self.client.get(ME, headers=self.headers()).get_json()["data"]
        esperados = {"colaborador_id", "idade", "ativo", *service.CAMPOS_PERFIL}
        self.assertEqual(set(data), esperados)

    # --- dados sensíveis ---------------------------------------------------
    def test_nao_devolve_salario_dados_bancarios_nem_campos_internos(self):
        response = self.client.get(ME, headers=self.headers())
        data = response.get_json()["data"]
        for campo in CAMPOS_PROIBIDOS:
            with self.subTest(campo=campo):
                self.assertNotIn(campo, data)
        corpo = response.get_data(as_text=True)
        for valor in ("3500.50", "VT, VR", "56789-0", "ana@pix.com",
                      "Observação interna do RH", "rh@shalon.com.br"):
            self.assertNotIn(valor, corpo)

    def test_colunas_sensiveis_nem_sao_lidas_do_banco(self):
        self.client.get(ME, headers=self.headers())
        selects = " ".join(s for s in self.sql if s.lstrip().upper().startswith("SELECT"))
        for coluna in ("salario_base", "pix_chave", "observacoes", "agencia"):
            with self.subTest(coluna=coluna):
                self.assertNotIn(coluna, selects)

    # --- identidade --------------------------------------------------------
    def test_identidade_vem_do_token_e_nao_da_query_string(self):
        """Tentar apontar para outro colaborador não muda o resultado."""
        for query in ("?colaborador_id=2", "?id=2", "?cpf=111.444.777-35"):
            with self.subTest(query=query):
                response = self.client.get(f"{ME}{query}", headers=self.headers())
                self.assertEqual(response.status_code, 200)
                data = response.get_json()["data"]
                self.assertEqual(data["colaborador_id"], 1)
                self.assertEqual(data["nome"], "Ana Souza")

    def test_qualquer_perfil_autenticado_com_vinculo(self):
        for role in ("colaborador", "usuario", "gerencia", "admin"):
            with self.subTest(role=role):
                response = self.client.get(ME, headers=self.headers(role=role))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json()["data"]["colaborador_id"], 1)

    def test_conta_sem_vinculo_responde_403(self):
        response = self.client.get(ME, headers=self.headers(conta_id=CONTA_ADMIN))
        self.assertEqual(response.status_code, 403)
        erro = response.get_json()["error"]
        self.assertEqual(erro["code"], "ACCOUNT_NOT_LINKED")
        self.assertIn("não está vinculada", erro["message"])

    def test_conta_desconhecida_responde_403(self):
        response = self.client.get(ME, headers=self.headers(conta_id=uuid4()))
        self.assertEqual(response.status_code, 403)

    def test_sub_fora_do_formato_uuid_responde_403(self):
        token = jwt.encode({
            "sub": "nao-e-uuid", "role": "colaborador",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        response = self.client.get(ME, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error"]["code"], "ACCOUNT_NOT_LINKED")

    def test_vinculo_orfao_responde_404(self):
        response = self.client.get(ME, headers=self.headers(conta_id=CONTA_ORFA))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"]["code"], "RESOURCE_NOT_FOUND")

    # --- autenticação e falhas ---------------------------------------------
    def test_sem_token_responde_401(self):
        response = self.client.get(ME)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error"]["code"], "TOKEN_MISSING")

    def test_token_expirado(self):
        token = jwt.encode({
            "sub": str(CONTA_ANA), "role": "colaborador",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        }, self.secret, algorithm="HS256")
        response = self.client.get(ME, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error"]["code"], "TOKEN_EXPIRED")

    def test_falha_do_banco_responde_500_sem_detalhe(self):
        with patch.object(repository, "obter_colaborador_da_conta",
                          side_effect=OperationalError("x", {}, Exception("timeout"))):
            response = self.client.get(ME, headers=self.headers())
        self.assertEqual(response.status_code, 500)
        payload = response.get_json()
        self.assertEqual(payload["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("timeout", payload["error"]["message"])

    def test_rota_me_nao_colide_com_a_de_id(self):
        """`/me` e `/<int:colaborador_id>` são rotas distintas."""
        response = self.client.get("/api/v1/colaboradores/1", headers=self.headers(role="admin"))
        self.assertEqual(response.status_code, 200)
        # A rota por id devolve o registro completo, incluindo salário.
        self.assertIn("salario_base", response.get_json()["data"])


if __name__ == "__main__":
    unittest.main()
