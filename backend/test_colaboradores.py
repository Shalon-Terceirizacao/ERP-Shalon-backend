"""Testes HTTP do blueprint de colaboradores com SQLite isolado."""

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import jwt
from flask import Flask
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.colaboradores import Colaborador
    from modules.colaboradores import repository
    from modules.colaboradores.routes import bp
    from modules.colaboradores.service import _esta_ativo, normalizar_cpf
    from modules.colaboradores.exceptions import ParametroInvalido

CPF_MASCARADO = "529.982.247-25"
CPF_DIGITOS = "11144477735"


class ColaboradoresTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        Colaborador.__table__.create(self.engine)
        Session = sessionmaker(bind=self.engine)
        self.Session = Session
        with Session() as db:
            db.add_all([
                Colaborador(colaborador_id=1, nome="Ana", cpf=CPF_MASCARADO,
                            data_nascimento=date(1990, 6, 15), centro_de_custo="Operações",
                            departamento="ALEPE 077/2023", codigo_departamento="12",
                            tipo_contrato="CLT", cargo="Analista",
                            data_admissao=date(2024, 1, 10), situacao="Ativo", salario_base=Decimal("3500.50"),
                            criado_em=datetime(2024, 1, 10, 8, 30)),
                Colaborador(colaborador_id=2, nome="Bruno", cpf=CPF_DIGITOS,
                            data_nascimento=date(2000, 1, 1), cargo="Auxiliar",
                            departamento="SEDUC CARUARU", codigo_departamento="96",
                            data_admissao=date(2023, 5, 2), situacao="Desligado",
                            data_demissao=date(2025, 3, 31)),
                # sem CPF, sem data_nascimento e sem departamento
                Colaborador(colaborador_id=3, nome="Carla", cpf=None),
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

    def headers(self, role="admin"):
        token = jwt.encode({
            "sub": "00000000-0000-0000-0000-000000000001", "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    # --- total ---
    def test_total(self):
        for role in ("admin", "gerencia", "usuario"):
            with self.subTest(role=role):
                response = self.client.get("/api/v1/colaboradores/total", headers=self.headers(role))
                self.assertEqual(response.status_code, 200)
                payload = response.get_json()
                self.assertIs(payload["success"], True)
                self.assertEqual(payload["data"], {"total": 3})

    def test_total_tabela_vazia(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM colaboradores")
        response = self.client.get("/api/v1/colaboradores/total", headers=self.headers())
        self.assertEqual(response.get_json()["data"], {"total": 0})

    def test_total_sem_token(self):
        response = self.client.get("/api/v1/colaboradores/total")
        self.assertEqual(response.status_code, 401)

    def test_total_token_invalido(self):
        response = self.client.get("/api/v1/colaboradores/total",
                                   headers={"Authorization": "Bearer abc"})
        self.assertEqual(response.status_code, 401)

    # --- CPF ---
    def test_busca_cpf_aceita_formatos_independente_do_armazenamento(self):
        for cpf, esperado in (
            (CPF_MASCARADO, 1), ("52998224725", 1),
            (CPF_DIGITOS, 2), ("111.444.777-35", 2),
        ):
            with self.subTest(cpf=cpf):
                response = self.client.get(f"/api/v1/colaboradores?cpf={cpf}", headers=self.headers())
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json()["data"]["colaborador_id"], esperado)

    def test_busca_cpf_serializa_campos(self):
        response = self.client.get(f"/api/v1/colaboradores/?cpf={CPF_MASCARADO}",
                                   headers=self.headers("gerencia"))
        data = response.get_json()["data"]
        self.assertEqual(data["nome"], "Ana")
        self.assertEqual(data["data_admissao"], "2024-01-10")
        self.assertEqual(data["salario_base"], "3500.50")
        self.assertEqual(data["criado_em"], "2024-01-10T08:30:00")
        self.assertEqual(set(data), {c.name for c in Colaborador.__table__.columns})

    def test_busca_cpf_inexistente(self):
        response = self.client.get("/api/v1/colaboradores?cpf=39053344705", headers=self.headers())
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"]["code"], "RESOURCE_NOT_FOUND")

    def test_busca_cpf_invalido(self):
        for query in ("cpf=", "cpf=123", "cpf=11111111111", "cpf=52998224724",
                      "cpf=5299822472a", "cpf=1&cpf=2", f"cpf={CPF_DIGITOS}&nome=x"):
            with self.subTest(query=query):
                self.sql.clear()
                response = self.client.get(f"/api/v1/colaboradores?{query}", headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_QUERY")
                self.assertEqual(self.sql, [])  # nada chega ao banco

    def test_busca_cpf_sem_permissao(self):
        for role in ("usuario", "guest"):
            with self.subTest(role=role):
                response = self.client.get(f"/api/v1/colaboradores?cpf={CPF_DIGITOS}",
                                           headers=self.headers(role))
                self.assertEqual(response.status_code, 403)

    def test_busca_cpf_sem_token(self):
        response = self.client.get(f"/api/v1/colaboradores?cpf={CPF_DIGITOS}")
        self.assertEqual(response.status_code, 401)

    def test_erro_de_banco_retorna_500_generico(self):
        with patch.object(repository, "SessionLocal",
                          side_effect=OperationalError("SELECT", {}, Exception("conexão"))):
            response = self.client.get("/api/v1/colaboradores/total", headers=self.headers())
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.get_json()["error"],
                         {"code": "INTERNAL_ERROR", "message": "Erro interno do servidor"})

    def test_normalizar_cpf(self):
        self.assertEqual(normalizar_cpf(f" {CPF_MASCARADO} "), "52998224725")
        with self.assertRaises(ParametroInvalido):
            normalizar_cpf(None)

    # --- listagem ---
    @staticmethod
    def _idade_esperada(nascimento):
        hoje = date.today()
        return hoje.year - nascimento.year - ((hoje.month, hoje.day) < (nascimento.month, nascimento.day))

    def test_lista_retorna_campos_e_idade(self):
        response = self.client.get("/api/v1/colaboradores", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["success"])
        self.assertEqual(payload["pagination"], {"page": 1, "per_page": 20, "total": 3, "pages": 1})
        ana = next(c for c in payload["data"] if c["nome"] == "Ana")
        self.assertEqual(set(ana), {"colaborador_id", "nome", "cpf", "telefone", "idade",
                                    "departamento",
                                    "centro_de_custo", "tipo_contrato", "cargo",
                                    "data_admissao", "data_demissao", "situacao", "ativo"})
        self.assertEqual(ana["idade"], self._idade_esperada(date(1990, 6, 15)))
        self.assertEqual(ana["centro_de_custo"], "Operações")
        self.assertEqual(ana["tipo_contrato"], "CLT")
        self.assertEqual(ana["cpf"], CPF_MASCARADO)
        carla = next(c for c in payload["data"] if c["nome"] == "Carla")
        self.assertIsNone(carla["idade"])                  # sem data_nascimento
        # ordenada por nome
        self.assertEqual([c["nome"] for c in payload["data"]], ["Ana", "Bruno", "Carla"])

    def test_lista_paginacao(self):
        r1 = self.client.get("/api/v1/colaboradores?page=1&per_page=2", headers=self.headers())
        self.assertEqual(r1.get_json()["pagination"], {"page": 1, "per_page": 2, "total": 3, "pages": 2})
        self.assertEqual([c["nome"] for c in r1.get_json()["data"]], ["Ana", "Bruno"])
        r2 = self.client.get("/api/v1/colaboradores?page=2&per_page=2", headers=self.headers())
        self.assertEqual([c["nome"] for c in r2.get_json()["data"]], ["Carla"])

    def test_lista_filtro_nome(self):
        response = self.client.get("/api/v1/colaboradores?nome=an", headers=self.headers())
        nomes = [c["nome"] for c in response.get_json()["data"]]
        self.assertEqual(nomes, ["Ana"])  # ilike %an%

    def test_lista_parametros_invalidos(self):
        for query in ("page=0", "per_page=101", "page=abc", "foo=1", "page=1&page=2"):
            with self.subTest(query=query):
                response = self.client.get(f"/api/v1/colaboradores?{query}", headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_QUERY")

    def test_lista_exige_permissao_e_token(self):
        self.assertEqual(self.client.get("/api/v1/colaboradores").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/colaboradores",
                                         headers=self.headers("usuario")).status_code, 403)

    def test_lista_admissao_e_ativo(self):
        payload = self.client.get("/api/v1/colaboradores", headers=self.headers()).get_json()
        por_nome = {c["nome"]: c for c in payload["data"]}

        ana = por_nome["Ana"]
        self.assertEqual(ana["data_admissao"], "2024-01-10")  # ISO, pronto para a tela
        self.assertIsNone(ana["data_demissao"])
        self.assertEqual(ana["situacao"], "Ativo")
        self.assertIs(ana["ativo"], True)

        bruno = por_nome["Bruno"]
        self.assertEqual(bruno["data_admissao"], "2023-05-02")
        self.assertEqual(bruno["data_demissao"], "2025-03-31")
        self.assertIs(bruno["ativo"], False)  # tem data de demissão

        carla = por_nome["Carla"]
        self.assertIsNone(carla["data_admissao"])  # coluna vazia não quebra a listagem
        self.assertIsNone(carla["situacao"])
        self.assertIs(carla["ativo"], True)  # sem demissão e sem situação de desligamento

    def test_esta_ativo_regras(self):
        self.assertIs(_esta_ativo("Ativo", None), True)
        self.assertIs(_esta_ativo(None, None), True)
        self.assertIs(_esta_ativo("Férias", None), True)        # afastamento não é desligamento
        self.assertIs(_esta_ativo("  DESLIGADO ", None), False)  # case/espaços ignorados
        self.assertIs(_esta_ativo("Inativo", None), False)
        self.assertIs(_esta_ativo("Ativo", date(2025, 1, 1)), False)  # demissão prevalece

    # --- detalhe / ver mais ---
    def test_detalhe_por_id(self):
        response = self.client.get("/api/v1/colaboradores/1", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data["nome"], "Ana")
        self.assertEqual(set(data), {c.name for c in Colaborador.__table__.columns})

    def test_detalhe_inexistente(self):
        response = self.client.get("/api/v1/colaboradores/999", headers=self.headers())
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"]["code"], "RESOURCE_NOT_FOUND")

    def test_detalhe_permissao_e_token(self):
        self.assertEqual(self.client.get("/api/v1/colaboradores/1").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/colaboradores/1",
                                         headers=self.headers("guest")).status_code, 403)


if __name__ == "__main__":
    unittest.main()


class DepartamentoTest(unittest.TestCase):
    """Busca de colaboradores por departamento (lotação).

    Reaproveita o cenário de ColaboradoresTest sem herdar a classe: herdar
    reexecutaria todos os testes do pai nesta classe também.
    """

    setUp = ColaboradoresTest.setUp
    headers = ColaboradoresTest.headers

    def listar(self, query=""):
        response = self.client.get(f"/api/v1/colaboradores{query}", headers=self.headers())
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()

    # --- listagem ----------------------------------------------------------
    def test_departamento_aparece_na_listagem(self):
        por_nome = {c["nome"]: c for c in self.listar()["data"]}
        self.assertEqual(por_nome["Ana"]["departamento"], "ALEPE 077/2023")
        self.assertEqual(por_nome["Bruno"]["departamento"], "SEDUC CARUARU")
        self.assertIsNone(por_nome["Carla"]["departamento"])

    def test_filtro_exato(self):
        payload = self.listar("?departamento=SEDUC CARUARU")
        self.assertEqual([c["nome"] for c in payload["data"]], ["Bruno"])
        self.assertEqual(payload["pagination"]["total"], 1)

    def test_filtro_parcial_encontra_pelo_numero_do_contrato(self):
        """Muitos departamentos embutem o contrato: a busca tem de ser parcial."""
        for termo in ("ALEPE", "077/2023", "077", "alepe"):
            with self.subTest(termo=termo):
                payload = self.listar(f"?departamento={termo}")
                self.assertEqual([c["nome"] for c in payload["data"]], ["Ana"])

    def test_filtro_ignora_caixa(self):
        for termo in ("seduc caruaru", "SEDUC CARUARU", "Seduc Caruaru"):
            with self.subTest(termo=termo):
                self.assertEqual(self.listar(f"?departamento={termo}")["pagination"]["total"], 1)

    def test_filtro_parcial_pega_mais_de_um(self):
        with self.Session() as db:
            db.add(Colaborador(colaborador_id=4, nome="Davi", departamento="SEDUC IPOJUCA"))
            db.commit()
        payload = self.listar("?departamento=SEDUC")
        self.assertEqual(sorted(c["nome"] for c in payload["data"]), ["Bruno", "Davi"])
        self.assertEqual(payload["pagination"]["total"], 2)

    def test_departamento_sem_ninguem(self):
        payload = self.listar("?departamento=INEXISTENTE")
        self.assertEqual(payload["data"], [])
        self.assertEqual(payload["pagination"]["total"], 0)
        self.assertEqual(payload["message"], "Nenhum colaborador encontrado")

    def test_colaborador_sem_departamento_nao_entra_em_nenhum_filtro(self):
        self.assertNotIn(
            "Carla", [c["nome"] for c in self.listar("?departamento=A")["data"]]
        )

    def test_combina_com_nome(self):
        payload = self.listar("?departamento=SEDUC&nome=Bruno")
        self.assertEqual([c["nome"] for c in payload["data"]], ["Bruno"])

    def test_combina_com_paginacao(self):
        with self.Session() as db:
            db.add_all([
                Colaborador(colaborador_id=5, nome="Elias", departamento="SEDUC X"),
                Colaborador(colaborador_id=6, nome="Fabio", departamento="SEDUC Y"),
            ])
            db.commit()
        payload = self.listar("?departamento=SEDUC&per_page=2&page=2")
        self.assertEqual(payload["pagination"], {"page": 2, "per_page": 2, "total": 3, "pages": 2})
        self.assertEqual(len(payload["data"]), 1)

    def test_valor_vazio_nao_filtra(self):
        for query in ("?departamento=", "?departamento=   "):
            with self.subTest(query=query):
                self.assertEqual(self.listar(query)["pagination"]["total"], 3)

    # --- validação ---------------------------------------------------------
    def test_departamento_acima_do_limite(self):
        response = self.client.get(
            "/api/v1/colaboradores?departamento=" + "x" * 101, headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"]["code"], "INVALID_QUERY")

    def test_departamento_repetido(self):
        response = self.client.get(
            "/api/v1/colaboradores?departamento=A&departamento=B", headers=self.headers())
        self.assertEqual(response.status_code, 400)

    def test_nao_combina_com_cpf(self):
        response = self.client.get(
            f"/api/v1/colaboradores?cpf={CPF_MASCARADO}&departamento=ALEPE",
            headers=self.headers())
        self.assertEqual(response.status_code, 400)

    def test_parametro_desconhecido_continua_recusado(self):
        response = self.client.get(
            "/api/v1/colaboradores?setor=ALEPE", headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertIn("departamento", response.get_json()["error"]["message"])

    # --- lista de departamentos -------------------------------------------
    def test_lista_departamentos_ordenada_por_quantidade(self):
        with self.Session() as db:
            db.add_all([
                Colaborador(colaborador_id=7, nome="Gil", departamento="SEDUC CARUARU"),
                Colaborador(colaborador_id=8, nome="Hugo", departamento=""),
            ])
            db.commit()
        response = self.client.get(
            "/api/v1/colaboradores/departamentos", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data[0], {"departamento": "SEDUC CARUARU", "total": 2})
        self.assertIn({"departamento": "ALEPE 077/2023", "total": 1}, data)
        # nulo e vazio não entram na lista
        self.assertEqual(len(data), 2)

    def test_lista_departamentos_vazia(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("UPDATE colaboradores SET departamento = NULL")
        payload = self.client.get(
            "/api/v1/colaboradores/departamentos", headers=self.headers()).get_json()
        self.assertEqual(payload["data"], [])
        self.assertEqual(payload["message"], "Nenhum departamento encontrado")

    def test_lista_departamentos_nao_aceita_parametros(self):
        response = self.client.get(
            "/api/v1/colaboradores/departamentos?page=1", headers=self.headers())
        self.assertEqual(response.status_code, 400)

    def test_lista_departamentos_exige_perfil(self):
        self.assertEqual(
            self.client.get("/api/v1/colaboradores/departamentos").status_code, 401)
        self.assertEqual(
            self.client.get("/api/v1/colaboradores/departamentos",
                            headers=self.headers("usuario")).status_code, 403)

    def test_rota_departamentos_nao_colide_com_a_de_id(self):
        self.assertEqual(
            self.client.get("/api/v1/colaboradores/1", headers=self.headers()).status_code, 200)

    # --- dados sensíveis ---------------------------------------------------
    def test_filtro_nao_carrega_colunas_de_fora_da_listagem(self):
        self.sql.clear()
        self.listar("?departamento=SEDUC")
        selects = " ".join(s for s in self.sql if s.lstrip().upper().startswith("SELECT"))
        for coluna in ("salario_base", "pix_chave", "nome_mae", "observacoes"):
            with self.subTest(coluna=coluna):
                self.assertNotIn(coluna, selects)
