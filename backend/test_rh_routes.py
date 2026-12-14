"""Teste HTTP do blueprint de RH com banco SQLite isolado."""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import UUID

import jwt
from flask import Flask, g, jsonify

from modules.rh.dtos import ContraChequeMetadadosDTO
from test_rh_repository import ContraChequeRepositoryTest

with patch("core.logger.configure_logging"):
    from core.config import Config
    from modules.rh.routes import bp


class ContraChequeRoutesTest(ContraChequeRepositoryTest):
    def setUp(self):
        super().setUp()
        self.secret = "chave-exclusiva-dos-testes-nao-usar-em-producao"
        config = patch.object(Config, "JWT_SECRET_KEY", self.secret)
        config.start()
        self.addCleanup(config.stop)
        app = Flask(__name__)
        app.config["TESTING"] = True
        app.register_blueprint(bp, url_prefix="/api/v1/rh")
        self.client = app.test_client()
        self.headers = self.auth_headers("admin")

    def auth_headers(self, role):
        token = jwt.encode({
            "sub": "00000000-0000-0000-0000-000000000001" if role == "admin" else "00000000-0000-0000-0000-000000000005",
            "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def test_combinacoes_opcionais_e_sql_sem_pdf(self):
        for query, expected in (
            ("", 4), ("colaborador_id=1", 3), ("mes=2", 3),
            ("ano=2026", 3), ("mes=2&ano=2026", 2),
            ("colaborador_id=1&mes=2&ano=2026", 1),
            ("colaborador_id=99", 0),
        ):
            with self.subTest(query=query):
                self.sql.clear()
                response = self.client.get(f"/api/v1/rh/contracheques?{query}", headers=self.headers)
                self.assertEqual(response.status_code, 200)
                payload = response.get_json()
                self.assertIs(payload["success"], True)
                self.assertEqual(len(payload["data"]), expected)
                self.assertEqual(payload["pagination"]["total"], expected)
                self.assertEqual(len(self.sql), 3)
                self.assertTrue(all("pdf" not in sql.lower() for sql in self.sql))
                for row in payload["data"]:
                    self.assertNotIn("pdf", row)
                    self.assertNotIn("metadados", row)

    def test_aliases_de_caminho_e_parametros(self):
        for path in ("contracheques", "contracheque", "listarccheques"):
            with self.subTest(path=path):
                response = self.client.get(
                    f"/api/v1/rh/{path}?colaborador_id=1&vigencia_mes=2&vigencia_ano=2026",
                    headers=self.headers,
                )
                self.assertEqual(response.status_code, 200)
                self.assertIs(response.get_json()["success"], True)
                self.assertEqual(len(response.get_json()["data"]), 1)

    def test_paginacao_estavel(self):
        ids = []
        for page in (1, 2):
            response = self.client.get(
                f"/api/v1/rh/contracheques?page={page}&per_page=2", headers=self.headers,
            )
            self.assertEqual(response.status_code, 200)
            payload = response.get_json()
            self.assertEqual(payload["pagination"], {
                "page": page, "per_page": 2, "total": 4, "pages": 2,
                "limit": 2, "offset": (page - 1) * 2,
                "next": 2 if page == 1 else None, "prev": 0 if page == 2 else None,
            })
            ids.extend(row["id"] for row in payload["data"])
        self.assertEqual(len(set(ids)), 4)

    def test_limit_offset_e_navegacao(self):
        for limit, offset, quantidade, proximo, anterior in (
            (1, 0, 1, 1, None), (2, 0, 2, 2, None), (2, 1, 2, 3, 0),
            (2, 2, 2, None, 0), (2, 3, 1, None, 1),
            (2, 4, 0, None, 2), (2, 99, 0, None, 2), (100, 0, 4, None, None),
        ):
            with self.subTest(limit=limit, offset=offset):
                self.sql.clear()
                response = self.client.get(
                    f"/api/v1/rh/contracheques?limit={limit}&offset={offset}", headers=self.headers,
                )
                self.assertEqual(response.status_code, 200)
                body = response.get_json()
                self.assertEqual(len(body["data"]), quantidade)
                pagination = body["pagination"]
                self.assertEqual(
                    {key: pagination[key] for key in ("total", "limit", "offset", "next", "prev")},
                    {"total": 4, "limit": limit, "offset": offset, "next": proximo, "prev": anterior},
                )
                self.assertTrue(any("count(" in sql.lower() for sql in self.sql))
                self.assertTrue(any("LIMIT" in sql and "OFFSET" in sql for sql in self.sql))
                self.assertTrue(all("pdf" not in sql.lower() for sql in self.sql))

    def test_paginacao_sem_resultados(self):
        response = self.client.get(
            "/api/v1/rh/contracheques?colaborador_id=99&limit=2&offset=10", headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["data"], [])
        self.assertEqual(body["pagination"]["total"], 0)
        self.assertIsNone(body["pagination"]["next"])
        self.assertIsNone(body["pagination"]["prev"])

    def test_total_limitado_ao_colaborador_autorizado(self):
        token = jwt.encode({
            "sub": str(UUID(int=2)), "role": "usuario",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        response = self.client.get(
            "/api/v1/rh/contracheques?limit=1&offset=1",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(len(body["data"]), 1)
        self.assertEqual(body["data"][0]["colaborador_id"], 1)
        self.assertEqual(body["pagination"]["total"], 3)

    def test_parametros_invalidos_nao_consultam_banco(self):
        for query in (
            "colaborador_id=abc", "colaborador_id=0", "colaborador_id=",
            "mes=0", "mes=13", "ano=10000", "ano=-1", "mes=2.5",
            "ano=1899", "ano=2101", "vigencia_ano=1899", "vigencia_ano=2101",
            "mes=2&mes=3", "mes=2&vigencia_mes=3", "ano=2026&vigencia_ano=2025",
            "page=0", "per_page=101", "competencia=2026-02", "filtro_inexistente=1",
            "limit=0", "limit=101", "limit=abc", "limit=", "offset=-1", "offset=1.5",
            "offset=2147483648", "limit=2&limit=3", "offset=0&offset=1",
            "limit=2&page=1", "offset=0&per_page=20", "page=2147483647&per_page=100",
        ):
            with self.subTest(query=query):
                self.sql.clear()
                response = self.client.get(f"/api/v1/rh/contracheques?{query}", headers=self.headers)
                self.assertEqual(response.status_code, 400)
                self.assertIs(response.get_json()["success"], False)
                self.assertEqual(response.get_json()["code"], "INVALID_QUERY")
                self.assertEqual(self.sql, [])

    def test_autenticacao_e_perfil_em_todos_os_caminhos(self):
        for path in ("contracheques", "contracheque", "listarccheques"):
            for headers, status in (({}, 401), ({"Authorization": "Bearer invalido"}, 401), (self.auth_headers("usuario"), 403)):
                with self.subTest(path=path, status=status):
                    self.sql.clear()
                    response = self.client.get(f"/api/v1/rh/{path}", headers=headers)
                    self.assertEqual(response.status_code, status)
                    self.assertIs(response.get_json()["success"], False)
                    self.assertEqual(
                        response.get_json()["code"],
                        "FORBIDDEN" if status == 403 else "TOKEN_INVALID" if headers else "TOKEN_MISSING",
                    )
                    if status == 401:
                        self.assertEqual(self.sql, [])
                    else:
                        self.assertTrue(all("FROM contra_cheques" not in sql for sql in self.sql))

    def test_tokens_expirados_adulterados_e_claims_invalidos(self):
        payload = {
            "sub": "00000000-0000-0000-0000-000000000001",
            "role": "admin",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }
        cases = [
            (jwt.encode({**payload, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}, self.secret, algorithm="HS256"), "TOKEN_EXPIRED"),
            (jwt.encode(payload, "outra-chave-de-teste-com-tamanho-suficiente", algorithm="HS256"), "TOKEN_INVALID"),
            ("", "TOKEN_INVALID"),
        ]
        for field in ("sub", "role", "exp"):
            invalid = {key: value for key, value in payload.items() if key != field}
            cases.append((jwt.encode(invalid, self.secret, algorithm="HS256"), "TOKEN_INVALID"))
        for field, value in (("sub", ""), ("role", ""), ("role", ["admin"])):
            cases.append((jwt.encode({**payload, field: value}, self.secret, algorithm="HS256"), "TOKEN_INVALID"))
        for path in ("contracheques", "contracheque", "listarccheques"):
            for number, (token, code) in enumerate(cases):
                with self.subTest(path=path, case=number):
                    self.sql.clear()
                    response = self.client.get(
                        f"/api/v1/rh/{path}", headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
                    self.assertIs(response.get_json()["success"], False)
                    self.assertEqual(response.get_json()["code"], code)
                    self.assertEqual(self.sql, [])

    def test_conta_id_disponivel_no_contexto_autenticado(self):
        from core.auth import require_auth

        @require_auth("admin")
        def identidade():
            return jsonify({"conta_id": g.user_id, "role": g.user_role})

        self.client.application.add_url_rule("/identidade-teste", view_func=identidade)
        response = self.client.get("/identidade-teste", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "conta_id": "00000000-0000-0000-0000-000000000001", "role": "admin",
        })

    def test_autorizacao_por_vinculo_e_perfil_atual_do_banco(self):
        for account, requested, status in (
            (2, 1, 200), (2, 2, 403), (3, 2, 200),
            (1, 2, 200), (4, 1, 403), (5, 1, 403),
            (6, 1, 403), (99, 1, 403),
        ):
            # role=admin não concede privilégio se o banco diz o contrário.
            token = jwt.encode({
                "sub": str(UUID(int=account)), "role": "admin",
                "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
            }, self.secret, algorithm="HS256")
            for path in ("contracheques", "contracheque", "listarccheques"):
                with self.subTest(account=account, requested=requested, path=path):
                    self.sql.clear()
                    response = self.client.get(
                        f"/api/v1/rh/{path}?colaborador_id={requested}",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(response.status_code, status)
                    if status == 403:
                        self.assertEqual(response.get_json(), {"success": False,
                            "code": "FORBIDDEN",
                            "error": "Usuário sem permissão para acessar este contracheque",
                        })
                        self.assertTrue(all("FROM contra_cheques" not in sql for sql in self.sql))
                    else:
                        self.assertTrue(all(row["colaborador_id"] == requested for row in response.get_json()["data"]))

    def test_sem_filtro_restringe_a_conta_ao_proprio_colaborador(self):
        for account, expected in ((2, {1}), (3, {2}), (1, {1, 2})):
            token = jwt.encode({
                "sub": str(UUID(int=account)), "role": "usuario",
                "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
            }, self.secret, algorithm="HS256")
            response = self.client.get(
                "/api/v1/rh/contracheques", headers={"Authorization": f"Bearer {token}"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual({row["colaborador_id"] for row in response.get_json()["data"]}, expected)

    def test_validacao_service_retorna_true_ou_permission_error(self):
        from modules.rh.service import validar_acesso_contracheque

        for account, collaborator in ((2, 1), (3, 2), (1, 2)):
            self.assertIs(validar_acesso_contracheque(str(UUID(int=account)), collaborator), True)
        for account, collaborator in ((2, 2), (4, 1), (5, 1), (6, 1), (99, 1)):
            with self.assertRaises(PermissionError):
                validar_acesso_contracheque(str(UUID(int=account)), collaborator)
        with self.assertRaises(PermissionError):
            validar_acesso_contracheque("identidade-invalida", 1)

    def test_handler_valida_identidade_do_token_antes_de_consultar_documentos(self):
        from modules.rh import repository, service

        conta_id = str(UUID(int=2))  # Vinculada apenas ao colaborador 1.
        token = jwt.encode({
            "sub": conta_id, "role": "usuario",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        for colaborador_id, status in ((1, 200), (2, 403)):
            with (
                self.subTest(colaborador_id=colaborador_id),
                patch.object(service, "validar_acesso_contracheque", wraps=service.validar_acesso_contracheque) as validar,
                patch.object(repository, "listar_contra_cheques", wraps=repository.listar_contra_cheques) as consultar,
            ):
                chamadas = Mock()
                chamadas.attach_mock(validar, "validar")
                chamadas.attach_mock(consultar, "consultar")
                response = self.client.get(
                    f"/api/v1/rh/contracheques?colaborador_id={colaborador_id}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(response.status_code, status)
                validar.assert_called_once_with(conta_id, colaborador_id)
                if status == 403:
                    consultar.assert_not_called()
                else:
                    self.assertEqual([call[0] for call in chamadas.mock_calls], ["validar", "consultar"])

    def test_vinculo_ausente_do_schema_falha_sem_liberar_dados(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE conta_colaborador")
        token = jwt.encode({
            "sub": str(UUID(int=2)), "role": "usuario",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        self.sql.clear()
        with self.assertLogs(level="ERROR"):
            response = self.client.get(
                "/api/v1/rh/contracheques", headers={"Authorization": f"Bearer {token}"},
            )
        self.assertEqual(response.status_code, 500)
        self.assertTrue(all("FROM contra_cheques" not in sql for sql in self.sql))

    def test_falha_do_banco_retorna_500_generico(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE contra_cheques")
        with self.assertLogs(level="ERROR"):
            response = self.client.get("/api/v1/rh/contracheques", headers=self.headers)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json(), {"success": False,
            "code": "INTERNAL_ERROR", "error": "Erro interno do servidor",
        })

    def test_contrato_json_completo_do_model(self):
        response = self.client.get(
            "/api/v1/rh/contracheques?colaborador_id=1&mes=2&ano=2026",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/json")
        self.assertEqual(json.loads(response.data), {
            "success": True,
            "data": [{
                "id": "00000000-0000-0000-0000-000000000001",
                "colaborador_id": 1,
                "competencia": "2026-02-01",
                "valor_bruto": None,
                "valor_liquido": None,
                "data_envio": None,
            }],
            "message": "Registros encontrados",
            "pagination": {"page": 1, "per_page": 50, "total": 1, "pages": 1, "limit": 50, "offset": 0, "next": None, "prev": None},
        })

    def test_contrato_json_vazio(self):
        response = self.client.get(
            "/api/v1/rh/contracheques?colaborador_id=99", headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/json")
        self.assertEqual(json.loads(response.data), {
            "success": True,
            "data": [],
            "message": "Nenhum contracheque encontrado",
            "pagination": {"page": 1, "per_page": 50, "total": 0, "pages": 0, "limit": 50, "offset": 0, "next": None, "prev": None},
        })

    def test_dto_com_decimais_e_data_serializado_na_resposta_http(self):
        # Campos opcionais sintéticos: sua origem no banco ainda não foi definida.
        dto = ContraChequeMetadadosDTO(
            id=UUID("00000000-0000-0000-0000-000000000001"),
            colaborador_id=1,
            competencia=date(2026, 2, 1),
            valor_bruto=Decimal("12345678901234567890.12"),
            valor_liquido=Decimal("0.00"),
            data_envio=date(2026, 3, 5),
        )
        with patch.object(ContraChequeMetadadosDTO, "from_model", return_value=dto):
            response = self.client.get(
                "/api/v1/rh/contracheques?colaborador_id=1&mes=2&ano=2026",
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 200)
        item = json.loads(response.data)["data"][0]
        self.assertEqual(item["valor_bruto"], "12345678901234567890.12")
        self.assertEqual(item["valor_liquido"], "0.00")
        self.assertEqual(item["data_envio"], "2026-03-05")
