"""Testes HTTP do blueprint de prestadores de serviço com SQLite isolado."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
from flask import Flask
from sqlalchemy import create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.prestador_servico import PrestadorServico
    from modules.prestadores import repository, service
    from modules.prestadores.exceptions import DadosInvalidos, ParametroInvalido
    from modules.prestadores.routes import bp

BASE = "/api/v1/prestadores-servico"

CPF_ANA = "52998224725"
CPF_BRUNO = "11144477735"
CPF_NOVO = "12345678909"
CPF_NOVO_MASCARADO = "123.456.789-09"

ID_ANA = UUID("11111111-1111-1111-1111-111111111111")
ID_BRUNO = UUID("22222222-2222-2222-2222-222222222222")
ID_CARLA = UUID("33333333-3333-3333-3333-333333333333")
ID_INEXISTENTE = UUID("99999999-9999-9999-9999-999999999999")


class PrestadoresTestBase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        PrestadorServico.__table__.create(self.engine)
        Session = sessionmaker(bind=self.engine)
        with Session() as db:
            db.add_all([
                PrestadorServico(
                    prestador_id=ID_ANA, nome_prestador="Ana Prestadora",
                    cpf=CPF_ANA, telefone="(81) 98888-0001",
                    endereco="Rua A, 10", chave_pix="ana@pix.com",
                    nome_banco="Banco do Brasil", conta_bancaria="12345-6",
                    ativo=True, criado_em=datetime(2026, 1, 10, 8, 30),
                ),
                PrestadorServico(
                    prestador_id=ID_BRUNO, nome_prestador="Bruno Servicos",
                    cpf=CPF_BRUNO, telefone="81988880002", ativo=False,
                    criado_em=datetime(2026, 2, 1, 9, 0),
                ),
                # Sem CPF e sem telefone: a tabela permite ambos nulos.
                PrestadorServico(
                    prestador_id=ID_CARLA, nome_prestador="Carla Manutencao",
                    ativo=True, criado_em=datetime(2026, 3, 5, 10, 15),
                ),
            ])
            db.commit()
        self.Session = Session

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
        app.register_blueprint(bp, url_prefix=BASE)
        self.client = app.test_client()

    def headers(self, role="admin"):
        token = jwt.encode({
            "sub": "00000000-0000-0000-0000-000000000001", "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.secret, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def ler(self, prestador_id):
        with self.Session() as db:
            return db.get(PrestadorServico, prestador_id)


class CriacaoTest(PrestadoresTestBase):
    def test_cria_prestador_completo(self):
        corpo = {
            "nome_prestador": "Daniel Reformas",
            "cpf": CPF_NOVO,
            "telefone": "(81) 97777-1234",
            "endereco": "Av. Boa Viagem, 100",
            "chave_pix": "daniel@pix.com",
            "nome_banco": "Caixa",
            "conta_bancaria": "98765-4",
            "ativo": True,
        }
        response = self.client.post(BASE, json=corpo, headers=self.headers())
        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        self.assertIs(payload["success"], True)
        data = payload["data"]
        self.assertEqual(data["nome_prestador"], "Daniel Reformas")
        self.assertEqual(data["cpf"], CPF_NOVO)
        self.assertEqual(data["chave_pix"], "daniel@pix.com")
        self.assertIs(data["ativo"], True)
        # O id é gerado pela aplicação/banco, nunca recebido do cliente.
        UUID(data["prestador_id"])
        self.assertIsNotNone(data["criado_em"])
        self.assertIsNotNone(self.ler(UUID(data["prestador_id"])))

    def test_cria_apenas_com_nome(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "Eva Jardinagem"}, headers=self.headers())
        self.assertEqual(response.status_code, 201)
        data = response.get_json()["data"]
        self.assertIsNone(data["cpf"])
        self.assertIsNone(data["telefone"])
        self.assertIsNone(data["conta_bancaria"])
        self.assertIs(data["ativo"], True)

    def test_cpf_mascarado_e_gravado_sem_mascara(self):
        response = self.client.post(
            BASE,
            json={"nome_prestador": "Fabio Pintura", "cpf": CPF_NOVO_MASCARADO},
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["data"]["cpf"], CPF_NOVO)

    def test_espacos_nas_bordas_sao_removidos(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "  Gil Eletrica  ", "nome_banco": "   "},
            headers=self.headers())
        self.assertEqual(response.status_code, 201)
        data = response.get_json()["data"]
        self.assertEqual(data["nome_prestador"], "Gil Eletrica")
        self.assertIsNone(data["nome_banco"])

    def test_ativo_false_e_respeitado(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "Hugo Frete", "ativo": False},
            headers=self.headers())
        self.assertEqual(response.status_code, 201)
        self.assertIs(response.get_json()["data"]["ativo"], False)

    def test_nome_obrigatorio(self):
        for corpo in ({}, {"nome_prestador": ""}, {"nome_prestador": "   "},
                      {"nome_prestador": None}, {"telefone": "81988880003"}):
            with self.subTest(corpo=corpo):
                response = self.client.post(BASE, json=corpo, headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_nome_acima_do_limite_da_coluna(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "x" * 101}, headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertIn("100", response.get_json()["error"]["message"])

    def test_campos_textuais_acima_do_limite(self):
        limites = {"telefone": 30, "endereco": 255, "chave_pix": 100,
                   "nome_banco": 50, "conta_bancaria": 30}
        for campo, limite in limites.items():
            with self.subTest(campo=campo):
                response = self.client.post(
                    BASE,
                    json={"nome_prestador": "Teste", campo: "1" * (limite + 1)},
                    headers=self.headers(),
                )
                self.assertEqual(response.status_code, 400)

    def test_cpf_invalido(self):
        for cpf in ("123", "0000000000", "11111111111", "52998224726",
                    "abcdefghijk", "529.982.247-2X", 52998224725):
            with self.subTest(cpf=cpf):
                response = self.client.post(
                    BASE, json={"nome_prestador": "Teste", "cpf": cpf},
                    headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_cpf_duplicado(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "Outro", "cpf": CPF_ANA},
            headers=self.headers())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"]["code"], "CONFLICT")

    def test_cpf_duplicado_detectado_pelo_banco(self):
        """Corrida entre a verificação e o INSERT ainda responde 409."""
        with patch.object(repository, "cpf_em_uso", return_value=False):
            response = self.client.post(
                BASE, json={"nome_prestador": "Outro", "cpf": CPF_ANA},
                headers=self.headers())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"]["code"], "CONFLICT")

    def test_telefone_invalido(self):
        for telefone in ("123", "81 9888 8000 0000 000", "telefone", "(81) 9999-000a"):
            with self.subTest(telefone=telefone):
                response = self.client.post(
                    BASE, json={"nome_prestador": "Teste", "telefone": telefone},
                    headers=self.headers())
                self.assertEqual(response.status_code, 400)

    def test_ativo_nao_booleano(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "Teste", "ativo": "talvez"},
            headers=self.headers())
        self.assertEqual(response.status_code, 400)

    def test_campo_desconhecido_e_rejeitado(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "Teste", "salario": 1000},
            headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertIn("salario", response.get_json()["error"]["message"])

    def test_prestador_id_enviado_no_corpo_e_ignorado(self):
        escolhido = uuid4()
        response = self.client.post(
            BASE,
            json={"nome_prestador": "Ivo Vidros", "prestador_id": str(escolhido),
                  "criado_em": "1999-01-01T00:00:00"},
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 201)
        self.assertNotEqual(response.get_json()["data"]["prestador_id"], str(escolhido))

    def test_corpo_json_ausente_ou_invalido(self):
        for kwargs in ({}, {"data": "nao e json", "content_type": "application/json"},
                       {"json": []}, {"json": "texto"}):
            with self.subTest(kwargs=kwargs):
                response = self.client.post(BASE, headers=self.headers(), **kwargs)
                self.assertEqual(response.status_code, 400)

    def test_sem_token_e_sem_permissao(self):
        corpo = {"nome_prestador": "Teste"}
        self.assertEqual(self.client.post(BASE, json=corpo).status_code, 401)
        response = self.client.post(BASE, json=corpo, headers=self.headers("usuario"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.get_json()["error"]["code"], "FORBIDDEN")

    def test_gerencia_pode_criar(self):
        response = self.client.post(
            BASE, json={"nome_prestador": "Joana Limpeza"},
            headers=self.headers("gerencia"))
        self.assertEqual(response.status_code, 201)

    def test_falha_do_banco_responde_500_sem_detalhe(self):
        with patch.object(repository, "criar", side_effect=OperationalError("x", {}, Exception("timeout"))):
            response = self.client.post(
                BASE, json={"nome_prestador": "Teste"}, headers=self.headers())
        self.assertEqual(response.status_code, 500)
        payload = response.get_json()
        self.assertEqual(payload["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("timeout", payload["error"]["message"])


class ListagemTest(PrestadoresTestBase):
    def test_lista_ordenada_e_paginada(self):
        response = self.client.get(BASE, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIs(payload["success"], True)
        self.assertEqual(
            [p["nome_prestador"] for p in payload["data"]],
            ["Ana Prestadora", "Bruno Servicos", "Carla Manutencao"],
        )
        self.assertEqual(payload["pagination"],
                         {"page": 1, "per_page": 20, "total": 3, "pages": 1})

    def test_listagem_nao_expoe_dados_de_pagamento(self):
        response = self.client.get(BASE, headers=self.headers())
        item = response.get_json()["data"][0]
        self.assertEqual(
            set(item),
            {"prestador_id", "nome_prestador", "cpf", "telefone", "ativo", "criado_em"},
        )
        # Nem chegam a ser lidos do banco.
        selects = " ".join(s for s in self.sql if s.lstrip().upper().startswith("SELECT"))
        for coluna in ("chave_pix", "conta_bancaria", "nome_banco", "endereco"):
            self.assertNotIn(coluna, selects)

    def test_paginacao(self):
        response = self.client.get(f"{BASE}?page=2&per_page=2", headers=self.headers())
        payload = response.get_json()
        self.assertEqual([p["nome_prestador"] for p in payload["data"]],
                         ["Carla Manutencao"])
        self.assertEqual(payload["pagination"],
                         {"page": 2, "per_page": 2, "total": 3, "pages": 2})

    def test_pagina_sem_registros(self):
        response = self.client.get(f"{BASE}?page=9", headers=self.headers())
        payload = response.get_json()
        self.assertEqual(payload["data"], [])
        self.assertEqual(payload["pagination"]["total"], 3)
        self.assertEqual(payload["message"], "Nenhum prestador encontrado")

    def test_tabela_vazia(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM prestador_servico")
        payload = self.client.get(BASE, headers=self.headers()).get_json()
        self.assertEqual(payload["data"], [])
        self.assertEqual(payload["pagination"]["total"], 0)
        self.assertEqual(payload["pagination"]["pages"], 0)

    def test_filtro_por_nome_parcial_e_sem_acento_de_caixa(self):
        for termo in ("bruno", "BRUNO", "serv"):
            with self.subTest(termo=termo):
                payload = self.client.get(
                    f"{BASE}?nome={termo}", headers=self.headers()).get_json()
                self.assertEqual([p["nome_prestador"] for p in payload["data"]],
                                 ["Bruno Servicos"])
                self.assertEqual(payload["pagination"]["total"], 1)

    def test_filtro_por_cpf_com_e_sem_mascara(self):
        for cpf in (CPF_ANA, "529.982.247-25"):
            with self.subTest(cpf=cpf):
                payload = self.client.get(
                    f"{BASE}?cpf={cpf}", headers=self.headers()).get_json()
                self.assertEqual(len(payload["data"]), 1)
                self.assertEqual(payload["data"][0]["prestador_id"], str(ID_ANA))

    def test_filtro_por_ativo(self):
        ativos = self.client.get(f"{BASE}?ativo=true", headers=self.headers()).get_json()
        self.assertEqual([p["nome_prestador"] for p in ativos["data"]],
                         ["Ana Prestadora", "Carla Manutencao"])
        inativos = self.client.get(f"{BASE}?ativo=false", headers=self.headers()).get_json()
        self.assertEqual([p["nome_prestador"] for p in inativos["data"]],
                         ["Bruno Servicos"])

    def test_filtros_combinados(self):
        payload = self.client.get(
            f"{BASE}?nome=a&ativo=true&per_page=1", headers=self.headers()).get_json()
        self.assertEqual(len(payload["data"]), 1)
        self.assertEqual(payload["pagination"]["total"], 2)

    def test_parametros_invalidos(self):
        for query in ("page=0", "page=-1", "page=abc", "per_page=0", "per_page=101",
                      "ativo=talvez", "cpf=123", "desconhecido=1",
                      "page=1&page=2", f"nome={'x' * 101}"):
            with self.subTest(query=query):
                response = self.client.get(f"{BASE}?{query}", headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_QUERY")

    def test_sem_token_e_sem_permissao(self):
        self.assertEqual(self.client.get(BASE).status_code, 401)
        self.assertEqual(
            self.client.get(BASE, headers=self.headers("usuario")).status_code, 403)

    def test_token_expirado(self):
        token = jwt.encode({
            "sub": "1", "role": "admin",
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        }, self.secret, algorithm="HS256")
        response = self.client.get(BASE, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json()["error"]["code"], "TOKEN_EXPIRED")


class DetalheTest(PrestadoresTestBase):
    def test_detalhe_traz_todas_as_colunas(self):
        response = self.client.get(f"{BASE}/{ID_ANA}", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data["prestador_id"], str(ID_ANA))
        self.assertEqual(data["nome_prestador"], "Ana Prestadora")
        self.assertEqual(data["cpf"], CPF_ANA)
        self.assertEqual(data["endereco"], "Rua A, 10")
        self.assertEqual(data["chave_pix"], "ana@pix.com")
        self.assertEqual(data["nome_banco"], "Banco do Brasil")
        self.assertEqual(data["conta_bancaria"], "12345-6")
        self.assertIs(data["ativo"], True)
        self.assertEqual(data["criado_em"], "2026-01-10T08:30:00")

    def test_nao_encontrado(self):
        response = self.client.get(f"{BASE}/{ID_INEXISTENTE}", headers=self.headers())
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"]["code"], "RESOURCE_NOT_FOUND")

    def test_id_fora_do_formato_uuid(self):
        for identificador in ("123", "nao-e-uuid", "11111111-1111-1111-1111-11111111111"):
            with self.subTest(identificador=identificador):
                response = self.client.get(f"{BASE}/{identificador}", headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_QUERY")

    def test_sem_token_e_sem_permissao(self):
        self.assertEqual(self.client.get(f"{BASE}/{ID_ANA}").status_code, 401)
        self.assertEqual(
            self.client.get(f"{BASE}/{ID_ANA}", headers=self.headers("usuario")).status_code,
            403)


class EdicaoParcialTest(PrestadoresTestBase):
    def test_altera_apenas_o_campo_enviado(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"telefone": "(81) 90000-1111"},
            headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data["telefone"], "(81) 90000-1111")
        self.assertEqual(data["nome_prestador"], "Ana Prestadora")
        self.assertEqual(data["chave_pix"], "ana@pix.com")
        gravado = self.ler(ID_ANA)
        self.assertEqual(gravado.telefone, "(81) 90000-1111")
        self.assertEqual(gravado.chave_pix, "ana@pix.com")

    def test_inativa_prestador(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"ativo": False}, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertIs(response.get_json()["data"]["ativo"], False)
        self.assertIs(self.ler(ID_ANA).ativo, False)

    def test_altera_dados_bancarios(self):
        corpo = {"nome_banco": "Itau", "conta_bancaria": "11111-1",
                 "chave_pix": "novo@pix.com"}
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json=corpo, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        gravado = self.ler(ID_ANA)
        self.assertEqual(gravado.nome_banco, "Itau")
        self.assertEqual(gravado.conta_bancaria, "11111-1")
        self.assertEqual(gravado.chave_pix, "novo@pix.com")

    def test_limpa_campo_opcional_com_null(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"chave_pix": None}, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.get_json()["data"]["chave_pix"])
        self.assertIsNone(self.ler(ID_ANA).chave_pix)

    def test_remove_cpf(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"cpf": None}, headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.ler(ID_ANA).cpf)

    def test_reenviar_o_proprio_cpf_nao_e_conflito(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"cpf": "529.982.247-25", "nome_prestador": "Ana P."},
            headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.ler(ID_ANA).cpf, CPF_ANA)

    def test_cpf_de_outro_prestador_gera_conflito(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"cpf": CPF_BRUNO}, headers=self.headers())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"]["code"], "CONFLICT")
        self.assertEqual(self.ler(ID_ANA).cpf, CPF_ANA)

    def test_corpo_sem_nenhum_campo_editavel(self):
        for corpo in ({}, {"prestador_id": str(ID_ANA)}, {"criado_em": "2026-01-01T00:00:00"}):
            with self.subTest(corpo=corpo):
                response = self.client.patch(
                    f"{BASE}/{ID_ANA}", json=corpo, headers=self.headers())
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_nome_nao_pode_ser_apagado(self):
        for valor in (None, "", "   "):
            with self.subTest(valor=valor):
                response = self.client.patch(
                    f"{BASE}/{ID_ANA}", json={"nome_prestador": valor},
                    headers=self.headers())
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.ler(ID_ANA).nome_prestador, "Ana Prestadora")

    def test_campo_desconhecido_e_rejeitado(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"ativoo": True}, headers=self.headers())
        self.assertEqual(response.status_code, 400)

    def test_ativo_nulo_e_rejeitado(self):
        """`ativo` é NOT NULL: num PATCH, null não vale como 'volte ao padrão'."""
        response = self.client.patch(
            f"{BASE}/{ID_BRUNO}", json={"ativo": None}, headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertIs(self.ler(ID_BRUNO).ativo, False)

    def test_valor_invalido_nao_grava_nada(self):
        response = self.client.patch(
            f"{BASE}/{ID_ANA}", json={"nome_banco": "Itau", "cpf": "123"},
            headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.ler(ID_ANA).nome_banco, "Banco do Brasil")

    def test_nao_encontrado(self):
        response = self.client.patch(
            f"{BASE}/{ID_INEXISTENTE}", json={"ativo": False}, headers=self.headers())
        self.assertEqual(response.status_code, 404)

    def test_id_fora_do_formato_uuid(self):
        response = self.client.patch(
            f"{BASE}/abc", json={"ativo": False}, headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"]["code"], "INVALID_QUERY")

    def test_sem_token_e_sem_permissao(self):
        self.assertEqual(
            self.client.patch(f"{BASE}/{ID_ANA}", json={"ativo": False}).status_code, 401)
        self.assertEqual(
            self.client.patch(f"{BASE}/{ID_ANA}", json={"ativo": False},
                              headers=self.headers("usuario")).status_code, 403)

    def test_falha_do_banco_responde_500(self):
        with patch.object(repository, "atualizar",
                          side_effect=OperationalError("x", {}, Exception("timeout"))):
            response = self.client.patch(
                f"{BASE}/{ID_ANA}", json={"ativo": False}, headers=self.headers())
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("timeout", response.get_json()["error"]["message"])


class SubstituicaoCompletaTest(PrestadoresTestBase):
    def test_put_substitui_todos_os_campos_editaveis(self):
        response = self.client.put(
            f"{BASE}/{ID_ANA}", json={"nome_prestador": "Ana Nova"},
            headers=self.headers())
        self.assertEqual(response.status_code, 200)
        data = response.get_json()["data"]
        self.assertEqual(data["nome_prestador"], "Ana Nova")
        for campo in ("cpf", "telefone", "endereco", "chave_pix", "nome_banco",
                      "conta_bancaria"):
            with self.subTest(campo=campo):
                self.assertIsNone(data[campo])
        self.assertIs(data["ativo"], True)
        # prestador_id e criado_em são imutáveis.
        self.assertEqual(data["prestador_id"], str(ID_ANA))
        self.assertEqual(data["criado_em"], "2026-01-10T08:30:00")

    def test_put_exige_nome(self):
        response = self.client.put(
            f"{BASE}/{ID_ANA}", json={"telefone": "81988880009"}, headers=self.headers())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.ler(ID_ANA).nome_prestador, "Ana Prestadora")

    def test_put_reativa_prestador_inativo_quando_ativo_omitido(self):
        response = self.client.put(
            f"{BASE}/{ID_BRUNO}", json={"nome_prestador": "Bruno S."},
            headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertIs(response.get_json()["data"]["ativo"], True)

    def test_put_nao_encontrado(self):
        response = self.client.put(
            f"{BASE}/{ID_INEXISTENTE}", json={"nome_prestador": "X"},
            headers=self.headers())
        self.assertEqual(response.status_code, 404)

    def test_put_cpf_de_outro_prestador(self):
        response = self.client.put(
            f"{BASE}/{ID_ANA}", json={"nome_prestador": "Ana", "cpf": CPF_BRUNO},
            headers=self.headers())
        self.assertEqual(response.status_code, 409)


class ServiceTest(unittest.TestCase):
    """Validações do service que não dependem de banco."""

    def test_normalizar_cpf_aceita_mascara(self):
        self.assertEqual(service.normalizar_cpf("529.982.247-25"), CPF_ANA)
        self.assertEqual(service.normalizar_cpf(f"  {CPF_ANA} "), CPF_ANA)

    def test_normalizar_cpf_rejeita_invalido(self):
        for cpf in (None, "", "123", "11111111111", "52998224724", 123):
            with self.subTest(cpf=cpf):
                with self.assertRaises(DadosInvalidos):
                    service.normalizar_cpf(cpf)

    def test_normalizar_id(self):
        identificador = uuid4()
        self.assertEqual(service.normalizar_id(str(identificador)), identificador)
        self.assertEqual(service.normalizar_id(identificador), identificador)
        with self.assertRaises(ParametroInvalido):
            service.normalizar_id("nao-e-uuid")

    def test_campos_editaveis_nao_incluem_colunas_do_banco(self):
        colunas = {c.name for c in PrestadorServico.__table__.columns}
        self.assertEqual(set(service.CAMPOS_EDITAVEIS) | service.CAMPOS_IGNORADOS, colunas)

    def test_limites_de_texto_espelham_as_colunas(self):
        for campo, limite in service.LIMITES_TEXTO.items():
            with self.subTest(campo=campo):
                self.assertEqual(
                    PrestadorServico.__table__.columns[campo].type.length, limite)


if __name__ == "__main__":
    unittest.main()
