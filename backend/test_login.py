"""Testes do fluxo de login com o repositório mockado (sem banco real)."""

import unittest
from unittest.mock import patch

import bcrypt
from flask import Flask

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.users import service as user_service
    from core.users.routes import bp


def _hash(senha: str) -> str:
    return bcrypt.hashpw(senha.encode(), bcrypt.gensalt()).decode()


def _conta(password, ativo=True, tipo_id=1, total=1):
    return {"conta_id": "11111111-1111-1111-1111-111111111111",
            "password": password, "ativo": ativo, "tipo_id": tipo_id, "total_usuarios": total}


class LoginTest(unittest.TestCase):
    def setUp(self):
        self.secret = patch.object(Config, "JWT_SECRET_KEY", "segredo-de-teste")
        self.secret.start()
        self.addCleanup(self.secret.stop)
        debug = patch.object(Config, "DEBUG", True)
        debug.start()
        self.addCleanup(debug.stop)
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(bp, url_prefix="/api/v1/users")
        self.client = app.test_client()

    def _post(self, body, raw=False):
        if raw:
            return self.client.post("/api/v1/users/login", data=body, content_type="text/plain")
        return self.client.post("/api/v1/users/login", json=body)

    def _mock(self, contas):
        return patch.object(user_service.user_repository, "buscar_credenciais_por_email",
                            return_value=contas)

    def test_sucesso(self):
        with self._mock([_conta(_hash("30912650"))]):
            r = self._post({"email": "thalis1@teste.com", "password": "30912650"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["success"])
        self.assertIn("token", r.get_json())

    def test_conta_inexistente_retorna_401_detalhe_debug(self):
        with self._mock([]):
            r = self._post({"email": "naoexiste@teste.com", "password": "x"})
        self.assertEqual(r.status_code, 401)
        erro = r.get_json()["error"]
        self.assertEqual(erro["code"], "INVALID_CREDENTIALS")
        self.assertEqual(erro["detail"], "ACCOUNT_NOT_FOUND")  # só porque DEBUG=True

    def test_senha_errada_401(self):
        with self._mock([_conta(_hash("outra-senha"))]):
            r = self._post({"email": "thalis1@teste.com", "password": "30912650"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.get_json()["error"]["detail"], "WRONG_PASSWORD")

    def test_conta_sem_usuario_vinculado_403(self):
        with self._mock([_conta(_hash("30912650"), tipo_id=None, total=0)]):
            r = self._post({"email": "thalis1@teste.com", "password": "30912650"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["error"]["code"], "USER_PROFILE_MISSING")

    def test_conta_inativa_403(self):
        with self._mock([_conta(_hash("30912650"), ativo=False)]):
            r = self._post({"email": "thalis1@teste.com", "password": "30912650"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json()["error"]["code"], "ACCOUNT_INACTIVE")

    def test_hash_nao_bcrypt_401(self):
        with self._mock([_conta("senha-em-texto-puro")]):
            r = self._post({"email": "thalis1@teste.com", "password": "30912650"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.get_json()["error"]["detail"], "INVALID_PASSWORD_HASH")

    def test_banco_indisponivel_503(self):
        from sqlalchemy.exc import OperationalError
        with patch.object(user_service.user_repository, "buscar_credenciais_por_email",
                          side_effect=OperationalError("x", {}, Exception("conn"))):
            r = self._post({"email": "a@b.com", "password": "x"})
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.get_json()["error"]["code"], "DATABASE_UNAVAILABLE")

    def test_corpo_invalido(self):
        for body, code in (({}, "MISSING_FIELDS"), ({"email": "a@b.com"}, "MISSING_FIELDS"),
                           ({"email": "", "password": "x"}, "EMPTY_FIELDS"),
                           ({"email": "semarroba", "password": "x"}, "INVALID_EMAIL"),
                           ({"email": "a@b.com", "password": 123}, "INVALID_TYPE")):
            with self.subTest(body=body):
                r = self._post(body)
                self.assertEqual(r.status_code, 400)
                self.assertEqual(r.get_json()["error"]["detail"], code)

    def test_sem_content_type_json(self):
        r = self._post("nada", raw=True)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["detail"], "INVALID_JSON")


if __name__ == "__main__":
    unittest.main()
