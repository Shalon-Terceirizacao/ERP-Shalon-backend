"""Testes de POST /api/v1/users/ativacao e da proteção de /register.

Usa SQLite com as cinco tabelas reais envolvidas (colaboradores, conta,
usuarios, conta_colaborador, tipo_usuario) para exercitar a transação única
que cria conta + perfil + vínculo.
"""

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import bcrypt
import jwt
from flask import Flask
from sqlalchemy import DefaultClause, create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.colaboradores import Colaborador
    from core.models.conta_colaborador import ContaColaborador
    from core.models.contas import Conta
    from core.models.tipo_usuario import TipoUsuario
    from core.models.users import Users
    from core.users import repository, service
    from core.users.routes import bp

ATIVACAO = "/api/v1/users/ativacao"
REGISTER = "/api/v1/users/register"

# CPFs válidos (dígitos verificadores conferem), como o banco guarda: mascarado.
CPF_ANA_MASCARADO = "529.982.247-25"
CPF_ANA = "52998224725"
CPF_BRUNO = "11144477735"
CPF_CARLA = "12345678909"
CPF_SEM_CADASTRO = "98765432100"

EMAIL_ANA = "ana@shalon.com.br"
NASC_ANA = date(1990, 6, 15)

CORPO_ANA = {
    "cpf": CPF_ANA_MASCARADO,
    "data_nascimento": "1990-06-15",
    "email": EMAIL_ANA,
    "password": "SenhaForte123",
}


class AtivacaoTestBase(unittest.TestCase):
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

        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        for model in (Colaborador, Conta, Users, ContaColaborador, TipoUsuario):
            model.__table__.create(self.engine)
        Session = sessionmaker(bind=self.engine)
        self.Session = Session

        with Session() as db:
            db.add_all([
                TipoUsuario(tipo_id=1, nome_tipo="admin", nivel=0),
                TipoUsuario(tipo_id=5, nome_tipo="colaborador", nivel=5),
                Colaborador(colaborador_id=1, nome="Ana", cpf=CPF_ANA_MASCARADO,
                            email=EMAIL_ANA, data_nascimento=NASC_ANA, situacao="Ativo"),
                # Já tem conta: a segunda ativação deve ser recusada.
                Colaborador(colaborador_id=2, nome="Bruno", cpf=CPF_BRUNO,
                            email="bruno@shalon.com.br",
                            data_nascimento=date(1985, 2, 1), situacao="Ativo"),
                # Desligado: não deve conseguir ativar.
                Colaborador(colaborador_id=3, nome="Carla", cpf=CPF_CARLA,
                            email="carla@shalon.com.br",
                            data_nascimento=date(1992, 3, 10), situacao="Desligado",
                            data_demissao=date(2026, 1, 31)),
            ])
            conta_bruno = Conta(login="colaborador_2", email="bruno@shalon.com.br",
                                email_recup="bruno@shalon.com.br",
                                password="$2b$12$abc", ativo=True)
            db.add(conta_bruno)
            db.flush()
            db.add(ContaColaborador(conta_id=conta_bruno.conta_id, colaborador_id=2))
            db.commit()

        session_patch = patch.object(repository, "SessionLocal", Session)
        session_patch.start()
        self.addCleanup(session_patch.stop)

        self.secret = "chave-exclusiva-dos-testes-nao-usar-em-producao"
        config = patch.object(Config, "JWT_SECRET_KEY", self.secret)
        config.start()
        self.addCleanup(config.stop)
        debug = patch.object(Config, "DEBUG", False)
        debug.start()
        self.addCleanup(debug.stop)

        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(bp, url_prefix="/api/v1/users")
        self.client = app.test_client()

    def headers(self, role="admin"):
        token = jwt.encode({
            "sub": "00000000-0000-0000-0000-000000000001", "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def contar(self, model):
        with self.Session() as db:
            return db.query(model).count()

    def vinculo_de(self, colaborador_id):
        with self.Session() as db:
            return db.query(ContaColaborador).filter(
                ContaColaborador.colaborador_id == colaborador_id).first()


class AtivacaoSucessoTest(AtivacaoTestBase):
    def test_cria_conta_perfil_e_vinculo(self):
        response = self.client.post(ATIVACAO, json=CORPO_ANA)
        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        self.assertIs(payload["success"], True)
        conta_id = payload["data"]["conta_id"]

        with self.Session() as db:
            conta = db.query(Conta).filter(Conta.login == "colaborador_1").first()
            self.assertIsNotNone(conta)
            self.assertEqual(str(conta.conta_id), conta_id)
            self.assertIs(conta.ativo, True)
            # Grava o e-mail do cadastro, e também em email_recup (NOT NULL no banco).
            self.assertEqual(conta.email, EMAIL_ANA)
            self.assertEqual(conta.email_recup, EMAIL_ANA)
            usuario = db.query(Users).filter(Users.conta_id == conta_id).first()
            self.assertIsNotNone(usuario)
            self.assertEqual(usuario.tipo_id, service.TIPO_COLABORADOR)
        vinculo = self.vinculo_de(1)
        self.assertIsNotNone(vinculo)
        self.assertEqual(str(vinculo.conta_id), conta_id)

    def test_token_devolvido_tem_perfil_colaborador(self):
        payload = self.client.post(ATIVACAO, json=CORPO_ANA).get_json()
        token = jwt.decode(payload["data"]["token"], self.secret, algorithms=["HS256"])
        self.assertEqual(token["role"], "colaborador")
        self.assertEqual(token["sub"], payload["data"]["conta_id"])

    def test_senha_gravada_com_bcrypt(self):
        self.client.post(ATIVACAO, json=CORPO_ANA)
        with self.Session() as db:
            conta = db.query(Conta).filter(Conta.login == "colaborador_1").first()
        self.assertTrue(conta.password.startswith("$2"))
        self.assertNotIn("SenhaForte123", conta.password)
        self.assertTrue(bcrypt.checkpw(b"SenhaForte123", conta.password.encode()))

    def test_resposta_nao_expoe_senha_nem_dados_pessoais(self):
        corpo = self.client.post(ATIVACAO, json=CORPO_ANA).get_data(as_text=True)
        for segredo in ("SenhaForte123", "$2b$", CPF_ANA, CPF_ANA_MASCARADO, "1990-06-15"):
            self.assertNotIn(segredo, corpo)

    def test_cpf_sem_mascara_tambem_funciona(self):
        response = self.client.post(ATIVACAO, json={**CORPO_ANA, "cpf": CPF_ANA})
        self.assertEqual(response.status_code, 201)

    def test_email_ignora_caixa_e_espacos(self):
        response = self.client.post(
            ATIVACAO, json={**CORPO_ANA, "email": f"  {EMAIL_ANA.upper()}  "})
        self.assertEqual(response.status_code, 201)
        with self.Session() as db:
            conta = db.query(Conta).filter(Conta.login == "colaborador_1").first()
        # Normaliza para o valor do cadastro, não o digitado.
        self.assertEqual(conta.email, EMAIL_ANA)

    def test_segunda_ativacao_do_mesmo_colaborador_e_recusada(self):
        self.assertEqual(self.client.post(ATIVACAO, json=CORPO_ANA).status_code, 201)
        response = self.client.post(ATIVACAO, json=CORPO_ANA)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"]["code"], "ACCOUNT_ALREADY_EXISTS")
        self.assertEqual(self.contar(Conta), 2)  # a do Bruno (seed) + a da Ana


class AtivacaoIdentidadeTest(AtivacaoTestBase):
    MENSAGEM = (
        "Não foi possível validar os dados informados com o cadastro. "
        "Procure o Departamento Pessoal"
    )

    def _nega(self, corpo):
        response = self.client.post(ATIVACAO, json=corpo)
        self.assertEqual(response.status_code, 422)
        erro = response.get_json()["error"]
        self.assertEqual(erro["code"], "IDENTITY_MISMATCH")
        self.assertEqual(erro["message"], self.MENSAGEM)
        # Sem DEBUG, o motivo interno não vai para o cliente.
        self.assertNotIn("detail", erro)
        return response

    def test_cpf_sem_cadastro(self):
        self._nega({**CORPO_ANA, "cpf": CPF_SEM_CADASTRO})
        self.assertEqual(self.contar(Conta), 1)

    def test_data_nascimento_diferente(self):
        self._nega({**CORPO_ANA, "data_nascimento": "1990-06-16"})

    def test_email_diferente_do_cadastro(self):
        self._nega({**CORPO_ANA, "email": "outro@shalon.com.br"})

    def test_colaborador_desligado(self):
        self._nega({
            "cpf": CPF_CARLA, "data_nascimento": "1992-03-10",
            "email": "carla@shalon.com.br", "password": "SenhaForte123",
        })
        self.assertIsNone(self.vinculo_de(3))

    def test_todas_as_divergencias_tem_a_mesma_resposta(self):
        """Não serve de oráculo: não dá para descobrir qual campo errou."""
        corpos = [
            {**CORPO_ANA, "cpf": CPF_SEM_CADASTRO},
            {**CORPO_ANA, "data_nascimento": "1990-06-16"},
            {**CORPO_ANA, "email": "outro@shalon.com.br"},
        ]
        respostas = {self.client.post(ATIVACAO, json=c).get_data(as_text=True) for c in corpos}
        self.assertEqual(len(respostas), 1)

    def test_motivo_interno_so_aparece_com_debug(self):
        with patch.object(Config, "DEBUG", True):
            erro = self.client.post(
                ATIVACAO, json={**CORPO_ANA, "cpf": CPF_SEM_CADASTRO}).get_json()["error"]
        self.assertEqual(erro["detail"], "CPF_NOT_FOUND")


class AtivacaoCorpoInvalidoTest(AtivacaoTestBase):
    def _400(self, corpo, codigo=None, **kwargs):
        response = self.client.post(ATIVACAO, json=corpo, **kwargs) if corpo is not None \
            else self.client.post(ATIVACAO, **kwargs)
        self.assertEqual(response.status_code, 400)
        erro = response.get_json()["error"]
        self.assertEqual(erro["code"], "INVALID_REQUEST")
        if codigo:
            with patch.object(Config, "DEBUG", True):
                detalhe = self.client.post(ATIVACAO, json=corpo).get_json()["error"]["detail"]
            self.assertEqual(detalhe, codigo)
        return response

    def test_sem_corpo_json(self):
        self._400(None)
        self._400(None, data="nao e json", content_type="application/json")
        self._400([])

    def test_campos_obrigatorios_ausentes(self):
        for campo in ("cpf", "data_nascimento", "email", "password"):
            with self.subTest(campo=campo):
                corpo = {k: v for k, v in CORPO_ANA.items() if k != campo}
                self._400(corpo, "MISSING_FIELDS")

    def test_tipos_errados(self):
        self._400({**CORPO_ANA, "cpf": 52998224725}, "INVALID_TYPE")
        self._400({**CORPO_ANA, "password": 12345678}, "INVALID_TYPE")

    def test_cpf_invalido(self):
        for cpf in ("123", "11111111111", "52998224726", "abcdefghijk"):
            with self.subTest(cpf=cpf):
                self._400({**CORPO_ANA, "cpf": cpf}, "INVALID_CPF")

    def test_data_nascimento_invalida(self):
        for valor in ("15/06/1990", "1990-13-01", "", "ontem"):
            with self.subTest(valor=valor):
                self._400({**CORPO_ANA, "data_nascimento": valor}, "INVALID_BIRTHDATE")

    def test_email_invalido(self):
        for valor in ("", "   ", "sem-arroba", "x" * 250 + "@a.com"):
            with self.subTest(valor=valor):
                self._400({**CORPO_ANA, "email": valor}, "INVALID_EMAIL")

    def test_senha_curta_e_longa(self):
        self._400({**CORPO_ANA, "password": "1234567"}, "PASSWORD_TOO_SHORT")
        self._400({**CORPO_ANA, "password": "a" * 73}, "PASSWORD_TOO_LONG")

    def test_nada_e_gravado_quando_o_corpo_e_invalido(self):
        self.client.post(ATIVACAO, json={**CORPO_ANA, "password": "123"})
        self.assertEqual(self.contar(Conta), 1)
        self.assertEqual(self.contar(Users), 0)


class AtivacaoFalhasTest(AtivacaoTestBase):
    def test_perfil_colaborador_ausente(self):
        """Sem a migration 004 a FK recusaria o INSERT: responde 500 explícito."""
        with self.engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM tipo_usuario WHERE tipo_id = 5")
        response = self.client.post(ATIVACAO, json=CORPO_ANA)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()["error"]["code"], "ROLE_NOT_CONFIGURED")
        self.assertEqual(self.contar(Conta), 1)

    def test_corrida_no_vinculo_responde_409(self):
        with patch.object(repository, "colaborador_ja_tem_conta", return_value=False), \
             patch.object(repository, "criar_conta_de_colaborador",
                          side_effect=IntegrityError("x", {}, Exception("unique"))):
            response = self.client.post(ATIVACAO, json=CORPO_ANA)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"]["code"], "ACCOUNT_ALREADY_EXISTS")

    def test_banco_indisponivel(self):
        with patch.object(repository, "obter_cadastro_por_cpf",
                          side_effect=OperationalError("x", {}, Exception("timeout"))):
            response = self.client.post(ATIVACAO, json=CORPO_ANA)
        self.assertEqual(response.status_code, 503)
        payload = response.get_json()
        self.assertEqual(payload["error"]["code"], "DATABASE_UNAVAILABLE")
        self.assertNotIn("timeout", payload["error"]["message"])

    def test_rollback_nao_deixa_conta_sem_perfil(self):
        """A transação é única: falha no vínculo não deixa conta nem usuario.

        Derruba `conta_colaborador` para que o INSERT do vínculo falhe depois de
        a conta e o perfil já terem sido adicionados à sessão. É a diferença
        em relação a `create_conta`, que faz dois commits e pode deixar uma
        conta órfã, sem registro em `usuarios`.
        """
        with self.engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE conta_colaborador")

        response = self.client.post(ATIVACAO, json=CORPO_ANA)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"]["code"], "DATABASE_UNAVAILABLE")
        # Nada ficou gravado: a conta do seed é a única, e nenhum perfil entrou.
        self.assertEqual(self.contar(Conta), 1)
        self.assertEqual(self.contar(Users), 0)


class RegisterProtegidoTest(AtivacaoTestBase):
    """A rota criava conta admin (role=1 fixo) sem exigir autenticação."""

    CORPO = {"name": "Maria", "email": "maria@shalon.com.br",
             "password": "Senha123!", "recoveryEmail": "rec@shalon.com.br"}

    def test_sem_token_responde_401(self):
        response = self.client.post(REGISTER, json=self.CORPO)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.contar(Conta), 1)

    def test_perfil_nao_admin_responde_403(self):
        for role in ("colaborador", "gerencia", "usuario"):
            with self.subTest(role=role):
                response = self.client.post(
                    REGISTER, json=self.CORPO, headers=self.headers(role))
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.contar(Conta), 1)

    def test_admin_continua_criando(self):
        with patch.object(repository, "create_conta",
                          return_value={"message": "success", "conta_id": "x"}) as criar:
            response = self.client.post(
                REGISTER, json=self.CORPO, headers=self.headers("admin"))
        self.assertEqual(response.status_code, 201)
        criar.assert_called_once()


if __name__ == "__main__":
    unittest.main()
