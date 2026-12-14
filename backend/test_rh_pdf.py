"""Testes de GET /api/v1/rh/contracheques/{id}/pdf.

O ponto central é a ordem das operações: o acesso é autorizado antes de o
BYTEA ser lido, então uma tentativa negada nunca toca o arquivo.
"""

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
from flask import Flask
from sqlalchemy import JSON, DefaultClause, create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.colaboradores import Colaborador
    from core.models.conta_colaborador import ContaColaborador
    from core.models.contas import Conta
    from core.models.contracheques import contracheques
    from core.models.tipo_usuario import TipoUsuario
    from core.models.users import Users
    from modules.rh import repository
    from modules.rh.routes import bp

BASE = "/api/v1/rh/contracheques"

CC_ANA_AGOSTO = UUID("11111111-1111-1111-1111-111111111111")
CC_ANA_SETEMBRO = UUID("22222222-2222-2222-2222-222222222222")
CC_BRUNO = UUID("33333333-3333-3333-3333-333333333333")
CC_SEM_ARQUIVO = UUID("44444444-4444-4444-4444-444444444444")
CC_CARLA = UUID("55555555-5555-5555-5555-555555555555")

PDF_ANA = b"%PDF-1.7\nconteudo do contracheque da Ana\n%%EOF"
PDF_BRUNO = b"%PDF-1.7\nconteudo do contracheque do Bruno\n%%EOF"
PDF_CARLA = b"%PDF-1.7\nconteudo do contracheque da Carla\n%%EOF"

CONTA_ADMIN = UUID("aaaaaaaa-0000-0000-0000-000000000001")
CONTA_ANA = UUID("aaaaaaaa-0000-0000-0000-000000000002")
CONTA_BRUNO = UUID("aaaaaaaa-0000-0000-0000-000000000003")
CONTA_SEM_VINCULO = UUID("aaaaaaaa-0000-0000-0000-000000000004")
CONTA_INATIVA = UUID("aaaaaaaa-0000-0000-0000-000000000005")


class PdfContrachequeTest(unittest.TestCase):
    def setUp(self):
        # SQLite devolve data+hora em CURRENT_TIMESTAMP, que o tipo Date de
        # conta.created_at/updated_at (date no PostgreSQL) não consegue ler.
        for coluna in ("created_at", "updated_at"):
            p = patch.object(
                Conta.__table__.c[coluna], "server_default",
                DefaultClause(text("CURRENT_DATE")),
            )
            p.start()
            self.addCleanup(p.stop)
        # JSONB não existe em SQLite; a rota de PDF não lê `metadados`, mas a
        # coluna faz parte da tabela.
        tipo_metadados = patch.object(
            contracheques.__table__.c["metadados"], "type", JSON(),
        )
        tipo_metadados.start()
        self.addCleanup(tipo_metadados.stop)

        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        for model in (Colaborador, Conta, Users, ContaColaborador, TipoUsuario,
                      contracheques):
            model.__table__.create(self.engine)
        Session = sessionmaker(bind=self.engine)
        self.Session = Session

        with Session() as db:
            db.add_all([
                TipoUsuario(tipo_id=1, nome_tipo="admin", nivel=0),
                TipoUsuario(tipo_id=5, nome_tipo="colaborador", nivel=5),
                Colaborador(colaborador_id=1, nome="Ana"),
                Colaborador(colaborador_id=2, nome="Bruno"),
                Colaborador(colaborador_id=3, nome="Carla"),
                contracheques(contra_cheque_id=CC_ANA_AGOSTO, colaborador_id=1,
                              vigencia_mes=8, vigencia_ano=2026, pdf=PDF_ANA,
                              # Nome de arquivo hostil: não deve chegar ao header.
                              metadados={"nome_arquivo": 'a"; rm -rf /\r\nX: y.pdf'}),
                contracheques(contra_cheque_id=CC_ANA_SETEMBRO, colaborador_id=1,
                              vigencia_mes=9, vigencia_ano=2026, pdf=PDF_ANA,
                              metadados={"nome_arquivo": "setembro.pdf"}),
                contracheques(contra_cheque_id=CC_BRUNO, colaborador_id=2,
                              vigencia_mes=8, vigencia_ano=2026, pdf=PDF_BRUNO,
                              metadados={"nome_arquivo": "bruno.pdf"}),
                # A coluna é NOT NULL no PostgreSQL; cobre o ramo defensivo.
                contracheques(contra_cheque_id=CC_SEM_ARQUIVO, colaborador_id=1,
                              vigencia_mes=7, vigencia_ano=2026, pdf=None,
                              metadados={}),
                contracheques(contra_cheque_id=CC_CARLA, colaborador_id=3,
                              vigencia_mes=8, vigencia_ano=2026, pdf=PDF_CARLA,
                              metadados={"nome_arquivo": "carla.pdf"}),
            ])
            # (tipo_id, colaborador vinculado, conta ativa).
            # `conta_colaborador.colaborador_id` é UNIQUE: um colaborador por conta.
            contas = {
                CONTA_ADMIN: (1, None, True),
                CONTA_ANA: (5, 1, True),
                CONTA_BRUNO: (5, 2, True),
                CONTA_SEM_VINCULO: (5, None, True),
                CONTA_INATIVA: (5, 3, False),
            }
            for indice, (conta_id, (tipo, colaborador, ativo)) in enumerate(contas.items()):
                db.add(Conta(conta_id=conta_id, login=f"login_{indice}",
                             email=f"c{indice}@shalon.com.br",
                             email_recup=f"c{indice}@shalon.com.br",
                             password="$2b$12$x", ativo=ativo))
                # `usuarios.conta_id` é uuid no PostgreSQL, mas o model o
                # declara VARCHAR: em SQLite o tipo Uuid de `conta.conta_id`
                # grava os 32 hexadecimais sem hífen, e o join
                # `Users.conta_id == Conta.conta_id` só casa na mesma forma.
                # Em produção as duas colunas são uuid e isso não se aplica.
                db.add(Users(nome_usuario=f"user_{indice}", tipo_id=tipo,
                             conta_id=conta_id.hex))
                if colaborador is not None:
                    db.add(ContaColaborador(conta_id=conta_id, colaborador_id=colaborador))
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
        app.register_blueprint(bp, url_prefix="/api/v1/rh")
        self.client = app.test_client()

    def headers(self, conta_id, role="colaborador"):
        token = jwt.encode({
            "sub": str(conta_id), "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def baixar(self, contra_cheque_id, conta_id, **kwargs):
        return self.client.get(f"{BASE}/{contra_cheque_id}/pdf",
                               headers=self.headers(conta_id, **kwargs))

    def selects(self):
        return " ".join(s for s in self.sql if s.lstrip().upper().startswith("SELECT"))

    # --- sucesso -----------------------------------------------------------
    def test_colaborador_baixa_o_proprio_contracheque(self):
        response = self.baixar(CC_ANA_AGOSTO, CONTA_ANA)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertEqual(response.get_data(), PDF_ANA)

    def test_admin_baixa_de_qualquer_colaborador(self):
        response = self.baixar(CC_BRUNO, CONTA_ADMIN, role="admin")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_data(), PDF_BRUNO)

    def test_cabecalhos_da_resposta(self):
        response = self.baixar(CC_ANA_AGOSTO, CONTA_ANA)
        self.assertEqual(
            response.headers["Content-Disposition"],
            'attachment; filename="contracheque_2026-08.pdf"',
        )
        self.assertEqual(response.headers["Content-Length"], str(len(PDF_ANA)))
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")

    def test_nome_do_arquivo_vem_da_competencia_nao_dos_metadados(self):
        """`metadados->>'nome_arquivo'` é dado; não entra em cabeçalho HTTP."""
        disposition = self.baixar(CC_ANA_AGOSTO, CONTA_ANA).headers["Content-Disposition"]
        self.assertEqual(disposition, 'attachment; filename="contracheque_2026-08.pdf"')
        for perigoso in ("rm -rf", "\r", "\n", "X: y"):
            self.assertNotIn(perigoso, disposition)
        # E o de setembro usa a própria competência, não "setembro.pdf".
        self.assertIn(
            "contracheque_2026-09.pdf",
            self.baixar(CC_ANA_SETEMBRO, CONTA_ANA).headers["Content-Disposition"],
        )

    # --- autorização -------------------------------------------------------
    def test_colaborador_nao_baixa_contracheque_de_outro(self):
        response = self.baixar(CC_BRUNO, CONTA_ANA)
        self.assertEqual(response.status_code, 403)
        payload = response.get_json()
        self.assertIs(payload["success"], False)
        self.assertEqual(payload["code"], "FORBIDDEN")
        self.assertNotIn(b"Bruno", response.get_data())

    def test_tentativa_negada_nao_le_o_arquivo_do_banco(self):
        self.baixar(CC_BRUNO, CONTA_ANA)
        self.assertNotIn("contra_cheques.pdf", self.selects())
        self.assertNotIn("pdf \nFROM", self.selects())

    def test_conta_sem_vinculo_e_nao_admin(self):
        response = self.baixar(CC_ANA_AGOSTO, CONTA_SEM_VINCULO)
        self.assertEqual(response.status_code, 403)

    def test_conta_inativa_nem_o_proprio_contracheque(self):
        """Conta desativada perde o acesso mesmo ao documento dela mesma."""
        response = self.baixar(CC_CARLA, CONTA_INATIVA)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(b"Carla", response.get_data())

    def test_conta_desconhecida(self):
        response = self.baixar(CC_ANA_AGOSTO, uuid4())
        self.assertEqual(response.status_code, 403)

    def test_sem_token(self):
        response = self.client.get(f"{BASE}/{CC_ANA_AGOSTO}/pdf")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["code"], "TOKEN_MISSING")

    def test_token_expirado(self):
        token = jwt.encode({
            "sub": str(CONTA_ANA), "role": "colaborador",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        }, self.secret, algorithm="HS256")
        response = self.client.get(f"{BASE}/{CC_ANA_AGOSTO}/pdf",
                                   headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["code"], "TOKEN_EXPIRED")

    # --- não encontrado e entrada inválida ---------------------------------
    def test_contracheque_inexistente(self):
        response = self.baixar(uuid4(), CONTA_ANA)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["code"], "CONTRACHEQUE_NOT_FOUND")

    def test_contracheque_sem_arquivo(self):
        response = self.baixar(CC_SEM_ARQUIVO, CONTA_ANA)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["code"], "CONTRACHEQUE_NOT_FOUND")

    def test_id_fora_do_formato_uuid(self):
        for identificador in ("123", "nao-e-uuid", "11111111-1111-1111-1111-11111111111"):
            with self.subTest(identificador=identificador):
                response = self.baixar(identificador, CONTA_ANA)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["code"], "INVALID_QUERY")

    def test_inexistente_nao_revela_de_quem_seria(self):
        """404 e 403 têm corpos distintos, mas nenhum vaza dados do documento."""
        for resposta in (self.baixar(uuid4(), CONTA_ANA), self.baixar(CC_BRUNO, CONTA_ANA)):
            corpo = resposta.get_data(as_text=True)
            self.assertNotIn("colaborador_id", corpo)
            self.assertNotIn("Bruno", corpo)

    def test_falha_do_banco_responde_500_sem_detalhe(self):
        with patch.object(repository, "obter_competencia_do_contracheque",
                          side_effect=OperationalError("x", {}, Exception("timeout"))):
            response = self.baixar(CC_ANA_AGOSTO, CONTA_ANA)
        self.assertEqual(response.status_code, 500)
        payload = response.get_json()
        self.assertEqual(payload["code"], "INTERNAL_ERROR")
        self.assertNotIn("timeout", payload["error"])


if __name__ == "__main__":
    unittest.main()
