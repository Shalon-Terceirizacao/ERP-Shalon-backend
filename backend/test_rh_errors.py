"""Contrato dos handlers locais e coexistência com os handlers globais."""

import unittest
from unittest.mock import patch

from flask import Flask
from werkzeug.exceptions import MethodNotAllowed

from modules.rh.exceptions import (
    ContraChequeNaoEncontrado,
    ParametroInvalido,
    PermissaoNegada,
)

with patch("core.logger.configure_logging"):
    from core.middlewares import register_middlewares
    from modules.rh.routes import bp


class ContraChequeErrorsTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        register_middlewares(app)
        app.register_blueprint(bp, url_prefix="/api/v1/rh")
        self.client = app.test_client()
        token = patch("core.auth.decode_token", return_value={
            "sub": "00000000-0000-0000-0000-000000000001", "role": "admin",
        })
        token.start()
        self.addCleanup(token.stop)
        self.headers = {"Authorization": "Bearer token-sintetico-do-teste"}

    def test_excecoes_customizadas_e_logs(self):
        for error, status, code, message in (
            (ContraChequeNaoEncontrado(), 404, "CONTRACHEQUE_NOT_FOUND", "Contracheque não encontrado"),
            (PermissaoNegada(), 403, "FORBIDDEN", "Usuário sem permissão para acessar este contracheque"),
            (ParametroInvalido("mes deve estar entre 1 e 12"), 400, "INVALID_QUERY", "mes deve estar entre 1 e 12"),
        ):
            for path in ("contracheques", "contracheque", "listarccheques"):
                with (
                    self.subTest(path=path, code=code),
                    patch("modules.rh.service.listar_contra_cheques", side_effect=error),
                    self.assertLogs("rh_routes", level="WARNING") as logs,
                ):
                    response = self.client.get(f"/api/v1/rh/{path}", headers=self.headers)
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.mimetype, "application/json")
                    self.assertEqual(response.get_json(), {"success": False, "error": message, "code": code})
                    self.assertIn(code, logs.output[0])

    def test_falha_inesperada_sem_expor_mensagem_nem_stack(self):
        with (
            patch("modules.rh.service.listar_contra_cheques", side_effect=RuntimeError("conteudo-privado-de-teste")),
            self.assertLogs("rh_routes", level="ERROR") as logs,
        ):
            response = self.client.get("/api/v1/rh/contracheques", headers=self.headers)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {"success": False, "error": "Erro interno do servidor", "code": "INTERNAL_ERROR"})
        self.assertNotIn("conteudo-privado-de-teste", response.get_data(as_text=True))
        self.assertNotIn("conteudo-privado-de-teste", " ".join(logs.output))
        self.assertIn("RuntimeError", logs.output[0])

    def test_http_exception_preserva_status_e_headers(self):
        with patch("modules.rh.service.listar_contra_cheques", side_effect=MethodNotAllowed(valid_methods=["GET"])):
            response = self.client.get("/api/v1/rh/contracheques", headers=self.headers)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response.headers["Allow"], "GET")
        self.assertEqual(response.get_json(), {"success": False, "error": "Method Not Allowed", "code": "HTTP_405"})

    def test_rota_inexistente_continua_no_handler_global(self):
        response = self.client.get("/rota-inexistente")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json(), {"error": "Rota não encontrada"})

    def test_401_padronizado_preserva_desafio_bearer(self):
        response = self.client.get("/api/v1/rh/contracheques")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
        self.assertEqual(response.get_json(), {"success": False, "error": "Token ausente", "code": "TOKEN_MISSING"})
