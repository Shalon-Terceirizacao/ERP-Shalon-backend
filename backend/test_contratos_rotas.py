"""Testes das rotas de leitura de contratos e dos invariantes do cálculo.

Três grupos, com propósitos diferentes:

1. `RotasLeituraTest` — HTTP: autenticação, perfil, status e envelope. O
   service é substituído; aqui não se testa regra de negócio.
2. `FiltrosTest` — validação dos query params no service, com o repository
   substituído. Não toca banco.
3. `InvariantesTest` — **o mais importante**: prova que as DUAS
   implementações do mesmo cálculo concordam. `vw_contratos_valores` (SQL) e
   `regras.mensal()` (Python) calculam o valor do contrato; `situacao_sql()`
   (SQL) e `regras.situacao_de()` (Python) calculam a situação. A duplicação
   é deliberada — paginar por valor e filtrar por situação exigem que o banco
   saiba a regra — e estes testes são o que impede as duas de divergirem.
   Exigem PostgreSQL com a carga aplicada; são pulados se o banco não
   responder, para a suíte seguir rodando offline.
"""

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
from flask import Flask

with patch("core.logger.configure_logging"):
    from core.config import Config
    from modules.contratos import regras, repository, service
    from modules.contratos.exceptions import (
        ContratoNaoEncontrado,
        ParametroInvalido,
    )
    from modules.contratos.routes import bp

from test_contratos_regras import contrato_limpo

BASE = "/api/v1/contratos"
CONTRATO_ID = UUID("11111111-2222-3333-4444-555555555555")
SEGREDO = "chave-exclusiva-dos-testes-nao-usar-em-producao"

# Todas as rotas de leitura, para as asserções de autenticação valerem para
# cada uma sem precisar repetir o teste.
ROTAS_LEITURA = (
    BASE,
    f"{BASE}/divergencias",
    f"{BASE}/faturamento",
    f"{BASE}/{CONTRATO_ID}",
    f"{BASE}/{CONTRATO_ID}/divergencias",
    f"{BASE}/{CONTRATO_ID}/colaboradores",
)

RESPOSTA_LISTA = {
    "data": [], "pagination": {"page": 1, "per_page": 20, "total": 0, "pages": 0},
    "message": "Nenhum contrato encontrado",
}


def _app() -> Flask:
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(bp, url_prefix=BASE)
    return app


class RotasLeituraTest(unittest.TestCase):
    """Autenticação, perfil, status HTTP e envelope."""

    def setUp(self):
        config = patch.object(Config, "JWT_SECRET_KEY", SEGREDO)
        config.start()
        self.addCleanup(config.stop)
        self.client = _app().test_client()

    def headers(self, role="admin", expira_em=timedelta(minutes=5)):
        token = jwt.encode({
            "sub": str(uuid4()), "role": role,
            "exp": datetime.now(timezone.utc) + expira_em,
        }, SEGREDO, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    # --- autenticação -----------------------------------------------------
    def test_sem_token_todas_as_leituras_dao_401(self):
        for rota in ROTAS_LEITURA:
            with self.subTest(rota=rota):
                resposta = self.client.get(rota)
                self.assertEqual(resposta.status_code, 401)
                self.assertEqual(
                    resposta.get_json()["error"]["code"], "TOKEN_MISSING"
                )

    def test_token_adulterado_da_401(self):
        for rota in ROTAS_LEITURA:
            with self.subTest(rota=rota):
                resposta = self.client.get(
                    rota, headers={"Authorization": "Bearer nao.e.um.jwt"}
                )
                self.assertEqual(resposta.status_code, 401)

    def test_token_expirado_da_401(self):
        resposta = self.client.get(
            BASE, headers=self.headers(expira_em=timedelta(minutes=-1))
        )
        self.assertEqual(resposta.status_code, 401)
        self.assertEqual(resposta.get_json()["error"]["code"], "TOKEN_EXPIRED")

    def test_perfil_colaborador_nao_ve_contratos(self):
        """Contrato expõe faturamento e composição de postos: só admin e
        gerência. Um colaborador autenticado não passa."""
        for rota in ROTAS_LEITURA:
            with self.subTest(rota=rota):
                resposta = self.client.get(rota, headers=self.headers("colaborador"))
                self.assertEqual(resposta.status_code, 403)
                self.assertEqual(resposta.get_json()["error"]["code"], "FORBIDDEN")

    def test_perfil_usuario_tambem_nao_ve(self):
        resposta = self.client.get(BASE, headers=self.headers("usuario"))
        self.assertEqual(resposta.status_code, 403)

    def test_admin_e_gerencia_passam(self):
        for role in ("admin", "gerencia"):
            with self.subTest(role=role):
                with patch.object(
                    service, "listar_contratos", return_value=RESPOSTA_LISTA
                ):
                    resposta = self.client.get(BASE, headers=self.headers(role))
                self.assertEqual(resposta.status_code, 200)

    # --- envelope e delegação ---------------------------------------------
    def test_listagem_devolve_data_pagination_message(self):
        with patch.object(service, "listar_contratos", return_value=RESPOSTA_LISTA):
            resposta = self.client.get(BASE, headers=self.headers())
        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.get_json()
        self.assertEqual(set(corpo), {"data", "pagination", "message"})

    def test_barra_final_e_sem_barra_sao_a_mesma_rota(self):
        for rota in (BASE, f"{BASE}/"):
            with self.subTest(rota=rota):
                with patch.object(
                    service, "listar_contratos", return_value=RESPOSTA_LISTA
                ):
                    resposta = self.client.get(rota, headers=self.headers())
                self.assertEqual(resposta.status_code, 200)

    def test_query_string_chega_ao_service(self):
        with patch.object(
            service, "listar_contratos", return_value=RESPOSTA_LISTA
        ) as espiao:
            self.client.get(f"{BASE}?uf=PE&ordenar=valor", headers=self.headers())
        args = espiao.call_args.args[0]
        self.assertEqual(args.get("uf"), "PE")
        self.assertEqual(args.get("ordenar"), "valor")

    def test_detalhe_404_quando_nao_existe(self):
        with patch.object(
            service, "obter_contrato", side_effect=ContratoNaoEncontrado()
        ):
            resposta = self.client.get(f"{BASE}/{CONTRATO_ID}", headers=self.headers())
        self.assertEqual(resposta.status_code, 404)
        self.assertEqual(
            resposta.get_json()["error"]["code"], "RESOURCE_NOT_FOUND"
        )

    def test_id_invalido_da_400(self):
        resposta = self.client.get(f"{BASE}/nao-e-uuid", headers=self.headers())
        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_parametro_invalido_da_400(self):
        with patch.object(
            service, "listar_contratos", side_effect=ParametroInvalido("ruim")
        ):
            resposta = self.client.get(BASE, headers=self.headers())
        self.assertEqual(resposta.status_code, 400)

    def test_erro_inesperado_nao_vaza_detalhe(self):
        with patch.object(
            service, "listar_contratos", side_effect=RuntimeError("DATABASE_URL=segredo")
        ):
            resposta = self.client.get(BASE, headers=self.headers())
        self.assertEqual(resposta.status_code, 500)
        self.assertEqual(
            resposta.get_json()["error"]["message"], "Erro interno do servidor"
        )
        self.assertNotIn("segredo", resposta.get_data(as_text=True))

    def test_divergencias_nao_e_confundida_com_um_id(self):
        """`/divergencias` é recurso, não identificador: a rota estática tem de
        ganhar da variável `/<contrato_id>`."""
        with patch.object(
            service, "painel_divergencias", return_value=RESPOSTA_LISTA
        ) as painel, patch.object(service, "obter_contrato") as detalhe:
            resposta = self.client.get(f"{BASE}/divergencias", headers=self.headers())
        self.assertEqual(resposta.status_code, 200)
        painel.assert_called_once()
        detalhe.assert_not_called()

    def test_faturamento_nao_e_confundido_com_um_id(self):
        with patch.object(
            service, "faturamento", return_value={"data": {}, "message": "ok"}
        ) as fat, patch.object(service, "obter_contrato") as detalhe:
            resposta = self.client.get(f"{BASE}/faturamento", headers=self.headers())
        self.assertEqual(resposta.status_code, 200)
        fat.assert_called_once()
        detalhe.assert_not_called()

    def test_metodo_nao_permitido(self):
        resposta = self.client.delete(f"{BASE}/{CONTRATO_ID}", headers=self.headers())
        self.assertEqual(resposta.status_code, 405)


class FiltrosTest(unittest.TestCase):
    """Validação dos query params. O repository é substituído."""

    def setUp(self):
        self.listar = patch.object(
            repository, "listar", return_value=([], 0)
        )
        self.espiao = self.listar.start()
        self.addCleanup(self.listar.stop)

    def _listar(self, args):
        return service.listar_contratos(args)

    # --- recusas ----------------------------------------------------------
    def test_parametro_desconhecido_e_recusado(self):
        """Ignorar um filtro com nome errado devolveria a lista inteira como
        se o filtro tivesse sido aplicado."""
        with self.assertRaises(ParametroInvalido) as ctx:
            self._listar({"departamento": "X"})
        self.assertIn("departamento", str(ctx.exception))
        self.espiao.assert_not_called()

    def test_situacao_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._listar({"situacao": "QUASE VIGENTE"})

    def test_uf_com_tamanho_errado(self):
        for valor in ("P", "PER", "P3"):
            with self.subTest(uf=valor), self.assertRaises(ParametroInvalido):
                self._listar({"uf": valor})

    def test_esfera_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._listar({"esfera": "DISTRITAL"})

    def test_ordenacao_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._listar({"ordenar": "mais_caro"})

    def test_paginacao_fora_do_limite(self):
        for args in ({"page": "0"}, {"per_page": "0"}, {"per_page": "101"},
                     {"page": "abc"}, {"per_page": "-1"}):
            with self.subTest(args=args), self.assertRaises(ParametroInvalido):
                self._listar(args)

    def test_vencendo_em_fora_do_limite(self):
        for valor in ("-1", "4000", "x"):
            with self.subTest(valor=valor), self.assertRaises(ParametroInvalido):
                self._listar({"vencendo_em": valor})

    def test_orgao_id_nao_numerico(self):
        with self.assertRaises(ParametroInvalido):
            self._listar({"orgao_id": "doze"})

    # --- aceitações e normalização ---------------------------------------
    def test_sem_filtro_nenhum(self):
        self._listar({})
        filtros = self.espiao.call_args.args[0]
        self.assertTrue(all(v is None for v in filtros.values()))

    def test_uf_vira_maiuscula(self):
        self._listar({"uf": "pe"})
        self.assertEqual(self.espiao.call_args.args[0]["uf"], "PE")

    def test_filtros_chegam_ao_repository(self):
        self._listar({
            "situacao": "VIGENTE", "status": "ATIVO", "esfera": "ESTADUAL",
            "uf": "PE", "lei": "14.133/21", "orgao_id": "7",
            "numero": "077", "vencendo_em": "90",
        })
        filtros = self.espiao.call_args.args[0]
        self.assertEqual(filtros["situacao"], "VIGENTE")
        self.assertEqual(filtros["orgao_id"], 7)
        self.assertEqual(filtros["vencendo_em"], 90)
        self.assertEqual(filtros["numero"], "077")

    def test_vencendo_em_zero_e_filtro_valido(self):
        """Zero significa 'vence hoje', não 'sem filtro'."""
        self._listar({"vencendo_em": "0"})
        self.assertEqual(self.espiao.call_args.args[0]["vencendo_em"], 0)

    def test_valores_vazios_nao_filtram(self):
        self._listar({"uf": "", "numero": "", "situacao": "", "vencendo_em": ""})
        filtros = self.espiao.call_args.args[0]
        self.assertIsNone(filtros["uf"])
        self.assertIsNone(filtros["numero"])
        self.assertIsNone(filtros["situacao"])
        self.assertIsNone(filtros["vencendo_em"])

    def test_paginacao_padrao_e_offset(self):
        self._listar({})
        self.assertEqual(self.espiao.call_args.kwargs["limite"], 20)
        self.assertEqual(self.espiao.call_args.kwargs["offset"], 0)
        self._listar({"page": "3", "per_page": "10"})
        self.assertEqual(self.espiao.call_args.kwargs["offset"], 20)

    def test_paginacao_calcula_paginas(self):
        self.espiao.return_value = ([], 93)
        resultado = self._listar({"per_page": "20"})
        self.assertEqual(resultado["pagination"]["pages"], 5)
        self.assertEqual(resultado["pagination"]["total"], 93)

    def test_lista_vazia_tem_mensagem_propria(self):
        resultado = self._listar({})
        self.assertEqual(resultado["message"], "Nenhum contrato encontrado")

    def test_ordenacao_padrao_e_vencimento(self):
        self._listar({})
        self.assertEqual(self.espiao.call_args.kwargs["ordenar"], "vencimento")

    # --- id ---------------------------------------------------------------
    def test_id_invalido_no_detalhe(self):
        with self.assertRaises(ParametroInvalido):
            service.obter_contrato("nao-e-uuid")

    def test_detalhe_inexistente_levanta_404(self):
        with patch.object(repository, "obter_para_regras", return_value=None):
            with self.assertRaises(ContratoNaoEncontrado):
                service.obter_contrato(CONTRATO_ID)

    def test_divergencias_de_contrato_inexistente(self):
        with patch.object(repository, "obter_para_regras", return_value=None):
            with self.assertRaises(ContratoNaoEncontrado):
                service.divergencias_do_contrato(CONTRATO_ID)

    # --- painel -----------------------------------------------------------
    def test_painel_recusa_parametro_de_outra_rota(self):
        with self.assertRaises(ParametroInvalido):
            service.painel_divergencias({"ordenar": "valor"})

    def test_painel_recusa_nivel_invalido(self):
        with self.assertRaises(ParametroInvalido):
            service.painel_divergencias({"nivel": "GRAVE"})

    def test_painel_omite_contrato_sem_divergencia(self):
        limpo = contrato_limpo()
        limpo.contrato_id = CONTRATO_ID
        with patch.object(repository, "listar_para_regras", return_value=[limpo]), \
             patch.object(repository, "avisos_conferidos_em_lote", return_value={}):
            resultado = service.painel_divergencias({}, dia=date(2026, 6, 15))
        self.assertEqual(resultado["data"], [])
        self.assertEqual(resultado["resumo"]["contratos_avaliados"], 1)
        self.assertEqual(resultado["resumo"]["contratos_com_divergencia"], 0)

    def test_painel_ordena_por_erros_e_depois_avisos(self):
        com_erro = contrato_limpo(itens=[])          # "Contrato sem funções"
        com_erro.contrato_id = uuid4()
        com_erro.numero_contrato = "002/2026"
        com_aviso = contrato_limpo(contrato_analit=None)  # só AVISO
        com_aviso.contrato_id = uuid4()
        com_aviso.numero_contrato = "001/2026"

        with patch.object(
            repository, "listar_para_regras", return_value=[com_aviso, com_erro]
        ), patch.object(repository, "avisos_conferidos_em_lote", return_value={}):
            resultado = service.painel_divergencias({}, dia=date(2026, 6, 15))

        self.assertEqual(
            [linha["numero_contrato"] for linha in resultado["data"]],
            ["002/2026", "001/2026"],
        )
        self.assertGreaterEqual(resultado["data"][0]["contagem"]["erros"], 1)

    def test_painel_filtra_por_nivel(self):
        com_erro = contrato_limpo(itens=[])
        com_erro.contrato_id = uuid4()
        with patch.object(repository, "listar_para_regras", return_value=[com_erro]), \
             patch.object(repository, "avisos_conferidos_em_lote", return_value={}):
            resultado = service.painel_divergencias(
                {"nivel": "ERRO"}, dia=date(2026, 6, 15)
            )
        niveis = {
            d["nivel"] for linha in resultado["data"] for d in linha["divergencias"]
        }
        self.assertEqual(niveis, {"ERRO"})

    def test_painel_busca_conferidos_em_uma_consulta(self):
        """Uma consulta para todos os contratos, não uma por contrato."""
        contratos = []
        for numero in range(3):
            c = contrato_limpo(itens=[])
            c.contrato_id = uuid4()
            c.numero_contrato = f"00{numero}/2026"
            contratos.append(c)
        with patch.object(repository, "listar_para_regras", return_value=contratos), \
             patch.object(
                 repository, "avisos_conferidos_em_lote", return_value={}
             ) as lote:
            service.painel_divergencias({}, dia=date(2026, 6, 15))
        lote.assert_called_once()

    def test_aviso_conferido_sai_da_lista(self):
        """O conferido guarda o TEXTO: é o que faz o aviso voltar se o dado
        mudar."""
        sem_nome = contrato_limpo(contrato_analit=None)
        sem_nome.contrato_id = CONTRATO_ID
        texto = "Nome de referência não preenchido."

        with patch.object(repository, "obter_para_regras", return_value=sem_nome), \
             patch.object(repository, "avisos_conferidos", return_value=frozenset()):
            antes = service.divergencias_do_contrato(
                CONTRATO_ID, dia=date(2026, 6, 15)
            )["data"]
        self.assertIn(texto, [d["texto"] for d in antes["divergencias"]])

        with patch.object(repository, "obter_para_regras", return_value=sem_nome), \
             patch.object(
                 repository, "avisos_conferidos", return_value=frozenset({texto})
             ):
            depois = service.divergencias_do_contrato(
                CONTRATO_ID, dia=date(2026, 6, 15)
            )["data"]
        self.assertNotIn(texto, [d["texto"] for d in depois["divergencias"]])

    # --- serialização -----------------------------------------------------
    def test_dinheiro_sai_com_dois_decimais(self):
        """Itens do tipo HORA geram escala 4; a saída normaliza em centavos."""
        self.assertEqual(service._dinheiro(Decimal("147649.9200")), "147649.92")
        self.assertEqual(service._dinheiro(Decimal("10")), "10.00")
        self.assertEqual(service._dinheiro(Decimal("0.125")), "0.13")
        self.assertIsNone(service._dinheiro(None))

    def test_detalhe_serializa_sem_decimal_nem_date(self):
        """A resposta tem de ser JSON puro: Decimal e date viram texto."""
        import json

        limpo = contrato_limpo()
        limpo.contrato_id = CONTRATO_ID
        with patch.object(repository, "obter_para_regras", return_value=limpo), \
             patch.object(repository, "avisos_conferidos", return_value=frozenset()):
            resultado = service.obter_contrato(CONTRATO_ID, dia=date(2026, 6, 15))
        json.dumps(resultado)  # levanta TypeError se sobrou Decimal ou date
        self.assertEqual(resultado["data"]["resumo"]["mensal"], "6000.00")

    def test_detalhe_traz_resumo_itens_e_divergencias_juntos(self):
        limpo = contrato_limpo()
        limpo.contrato_id = CONTRATO_ID
        with patch.object(repository, "obter_para_regras", return_value=limpo), \
             patch.object(repository, "avisos_conferidos", return_value=frozenset()):
            data = service.obter_contrato(CONTRATO_ID, dia=date(2026, 6, 15))["data"]
        for chave in ("resumo", "itens", "termos", "repactuacoes", "contatos",
                      "divergencias", "contagem_divergencias"):
            self.assertIn(chave, data)
        self.assertEqual(len(data["itens"]), 1)
        self.assertEqual(data["orgao"]["cnpj"], "12.345.678/0001-90")


CONTRATO_RESUMIDO = {
    "contrato_id": CONTRATO_ID,
    "numero_contrato": "077/2023",
    "contrato_analit": "ALEPE 077/2023",
    "orgao_nome": "ASSEMBLÉIA LEGISLATIVA DO ESTADO DE PERNAMBUCO",
    "uf": "PE",
}

COBERTURA = {
    "colaboradores_com_departamento": 6964,
    "colaboradores_mapeados": 2480,
    "colaboradores_em_mapeamento_confirmado": 0,
    "percentual_mapeado": 35.6,
}


class _Colaborador:
    """Dublê do registro que o repository devolve com load_only."""

    def __init__(self, identidade, nome, demitido=False):
        self.colaborador_id = identidade
        self.nome = nome
        self.cargo = "VIGILANTE"
        self.departamento = "ALEPE 077/2023"
        self.data_admissao = date(2025, 4, 1)
        self.data_demissao = date(2026, 1, 31) if demitido else None
        self.situacao = "Ativo"


class EfetivoDoContratoTest(unittest.TestCase):
    """GET /contratos/{id}/colaboradores — o de-para servido pela API."""

    def setUp(self):
        self.resumido = patch.object(
            repository, "obter_contrato_resumido", return_value=CONTRATO_RESUMIDO
        )
        self.resumido.start()
        self.addCleanup(self.resumido.stop)
        self.cobertura = patch.object(
            repository, "cobertura_do_depara", return_value=COBERTURA
        )
        self.cobertura.start()
        self.addCleanup(self.cobertura.stop)

    def _chamar(self, args=None, departamentos=None, efetivo=None, total=None):
        deps = [{
            "departamento": "ALEPE 077/2023", "confirmado": False,
            "origem": "número no texto", "conferido_por": None,
        }] if departamentos is None else departamentos
        pessoas = [_Colaborador(1, "Ana")] if efetivo is None else efetivo
        with patch.object(
            repository, "departamentos_do_contrato", return_value=deps
        ), patch.object(
            repository, "listar_colaboradores_do_contrato",
            return_value=(pessoas, len(pessoas) if total is None else total),
        ):
            return service.colaboradores_do_contrato(CONTRATO_ID, args or {})

    # --- honestidade do resultado -----------------------------------------
    def test_resposta_traz_mapeamento_e_cobertura(self):
        """Sem esses dois blocos, 36% de mapeamento viraria efetivo completo."""
        resultado = self._chamar()
        self.assertIn("mapeamento", resultado)
        self.assertIn("cobertura", resultado)
        self.assertEqual(resultado["cobertura"]["percentual_mapeado"], 35.6)
        self.assertEqual(resultado["mapeamento"]["via"], "departamento_contrato")

    def test_mapeamento_nao_confirmado_tem_aviso(self):
        resultado = self._chamar()
        self.assertFalse(resultado["mapeamento"]["confirmado"])
        self.assertIn("não", resultado["mapeamento"]["aviso"].lower())

    def test_mapeamento_todo_confirmado_nao_tem_aviso(self):
        resultado = self._chamar(departamentos=[{
            "departamento": "ALEPE 077/2023", "confirmado": True,
            "origem": "número no texto", "conferido_por": "pessoa@shalon",
        }])
        self.assertTrue(resultado["mapeamento"]["confirmado"])
        self.assertIsNone(resultado["mapeamento"]["aviso"])

    def test_um_departamento_nao_confirmado_derruba_o_conjunto(self):
        """Confirmado só se TODOS forem: um contrato com 4 departamentos e 3
        conferidos ainda pode estar perdendo gente."""
        resultado = self._chamar(departamentos=[
            {"departamento": "A", "confirmado": True, "origem": None,
             "conferido_por": "p@shalon"},
            {"departamento": "B", "confirmado": False, "origem": None,
             "conferido_por": None},
        ])
        self.assertFalse(resultado["mapeamento"]["confirmado"])
        self.assertIsNotNone(resultado["mapeamento"]["aviso"])

    def test_sem_departamento_mapeado_avisa_e_nao_mente(self):
        resultado = self._chamar(departamentos=[], efetivo=[], total=0)
        self.assertEqual(resultado["data"], [])
        self.assertFalse(resultado["mapeamento"]["confirmado"])
        self.assertIn("Nenhum departamento mapeado", resultado["mapeamento"]["aviso"])
        self.assertEqual(
            resultado["message"], "Nenhum colaborador para este contrato"
        )

    # --- dados devolvidos --------------------------------------------------
    def test_nao_devolve_campo_sensivel(self):
        """Lista de efetivo não precisa de CPF, salário nem dado bancário."""
        resultado = self._chamar()
        for chave in ("cpf", "salario_base", "beneficios", "banco", "agencia",
                      "conta", "tipo_conta", "pix_chave", "observacoes"):
            self.assertNotIn(chave, resultado["data"][0])

    def test_campos_devolvidos_sao_exatamente_os_previstos(self):
        resultado = self._chamar()
        self.assertEqual(
            set(resultado["data"][0]),
            {"colaborador_id", "nome", "cargo", "departamento",
             "data_admissao", "situacao", "ativo"},
        )

    def test_ativo_vem_de_data_demissao(self):
        resultado = self._chamar(efetivo=[
            _Colaborador(1, "Ana"), _Colaborador(2, "Bruno", demitido=True),
        ])
        self.assertEqual(
            [c["ativo"] for c in resultado["data"]], [True, False]
        )

    def test_data_sai_serializada(self):
        import json

        json.dumps(self._chamar())

    # --- parâmetros --------------------------------------------------------
    def test_ativos_por_padrao(self):
        with patch.object(
            repository, "departamentos_do_contrato", return_value=[]
        ), patch.object(
            repository, "listar_colaboradores_do_contrato", return_value=([], 0)
        ) as espiao:
            service.colaboradores_do_contrato(CONTRATO_ID, {})
        self.assertTrue(espiao.call_args.kwargs["apenas_ativos"])

    def test_ativos_false_inclui_demitidos(self):
        with patch.object(
            repository, "departamentos_do_contrato", return_value=[]
        ), patch.object(
            repository, "listar_colaboradores_do_contrato", return_value=([], 0)
        ) as espiao:
            service.colaboradores_do_contrato(CONTRATO_ID, {"ativos": "false"})
        self.assertFalse(espiao.call_args.kwargs["apenas_ativos"])

    def test_ativos_invalido_da_400(self):
        with self.assertRaises(ParametroInvalido):
            self._chamar({"ativos": "talvez"})

    def test_parametro_desconhecido_recusado(self):
        with self.assertRaises(ParametroInvalido):
            self._chamar({"uf": "PE"})

    def test_paginacao_aplicada(self):
        with patch.object(
            repository, "departamentos_do_contrato", return_value=[]
        ), patch.object(
            repository, "listar_colaboradores_do_contrato", return_value=([], 209)
        ) as espiao:
            resultado = service.colaboradores_do_contrato(
                CONTRATO_ID, {"page": "3", "per_page": "50"}
            )
        self.assertEqual(espiao.call_args.kwargs["offset"], 100)
        self.assertEqual(resultado["pagination"]["pages"], 5)

    def test_contrato_inexistente_da_404(self):
        with patch.object(
            repository, "obter_contrato_resumido", return_value=None
        ):
            with self.assertRaises(ContratoNaoEncontrado):
                service.colaboradores_do_contrato(CONTRATO_ID, {})

    def test_id_invalido(self):
        with self.assertRaises(ParametroInvalido):
            service.colaboradores_do_contrato("nao-e-uuid", {})


def _banco_disponivel() -> bool:
    """O PostgreSQL responde e a carga de contratos está aplicada?"""
    try:
        from sqlalchemy import text

        from core.db import SessionLocal

        with SessionLocal() as sessao:
            return bool(
                sessao.execute(text("SELECT count(*) FROM public.contratos")).scalar()
            )
    except Exception:
        return False


@unittest.skipUnless(
    _banco_disponivel(),
    "PostgreSQL indisponível ou sem contratos carregados",
)
class InvariantesTest(unittest.TestCase):
    """As duas implementações do mesmo cálculo têm de concordar.

    Ver o cabeçalho do módulo. Sem estes testes, uma mudança em `regras.py`
    ou nas views passaria sem ninguém perceber, e a listagem mostraria um
    valor diferente do detalhe do mesmo contrato.
    """

    DIA = date(2026, 6, 15)

    @classmethod
    def setUpClass(cls):
        cls.contratos = repository.listar_para_regras({})
        cls.linhas, cls.total = repository.listar(
            {}, limite=1000, offset=0, ordenar="numero", dia=cls.DIA
        )
        cls.por_id = {linha["contrato_id"]: linha for linha in cls.linhas}

    def test_a_listagem_cobre_todos_os_contratos(self):
        self.assertEqual(len(self.linhas), self.total)
        self.assertEqual(len(self.por_id), len(self.contratos))

    def test_valor_da_view_bate_com_regras_mensal(self):
        """`vw_contratos_valores.valor_mensal` == `regras.mensal()`."""
        divergentes = []
        for contrato in self.contratos:
            linha = self.por_id[contrato.contrato_id]
            sql = Decimal(str(linha["valor_mensal"]))
            python = regras.mensal(contrato)
            if sql != python:
                divergentes.append(
                    f"{contrato.numero_contrato}: view={sql} regras={python}"
                )
        self.assertEqual(divergentes, [], "view e regras.mensal() divergiram")

    def test_postos_e_funcionarios_da_view_batem_com_regras(self):
        divergentes = []
        for contrato in self.contratos:
            linha = self.por_id[contrato.contrato_id]
            if (linha["postos"], linha["funcionarios"]) != regras.totais(contrato):
                divergentes.append(contrato.numero_contrato)
        self.assertEqual(divergentes, [])

    def test_situacao_do_sql_bate_com_regras(self):
        """`situacao_sql()` == `regras.situacao_de()`, contrato por contrato."""
        divergentes = []
        for contrato in self.contratos:
            linha = self.por_id[contrato.contrato_id]
            python = regras.situacao(contrato, self.DIA)
            if linha["situacao"] != python:
                divergentes.append(
                    f"{contrato.numero_contrato}: sql={linha['situacao']} "
                    f"regras={python}"
                )
        self.assertEqual(divergentes, [], "SQL e regras.situacao divergiram")

    def test_vigencia_da_view_bate_com_periodo_atual(self):
        """A view e `regras.periodo_atual()` escolhem o mesmo termo."""
        divergentes = []
        for contrato in self.contratos:
            linha = self.por_id[contrato.contrato_id]
            inicio, fim = regras.periodo_atual(contrato)
            if (linha["vigencia_inicio"], linha["vigencia_fim"]) != (inicio, fim):
                divergentes.append(contrato.numero_contrato)
        self.assertEqual(divergentes, [])

    def test_valor_anual_e_doze_vezes_o_mensal(self):
        for linha in self.linhas:
            with self.subTest(numero=linha["numero_contrato"]):
                self.assertEqual(
                    Decimal(str(linha["valor_anual"])),
                    Decimal(str(linha["valor_mensal"])) * 12,
                )

    def test_faturamento_total_bate_com_a_soma_das_quebras(self):
        dados = service.faturamento({}, dia=self.DIA)["data"]
        total = Decimal(dados["total"]["valor_mensal"])
        for chave in ("por_uf", "por_lei", "por_esfera"):
            with self.subTest(quebra=chave):
                somado = sum(
                    (Decimal(linha["valor_mensal"]) for linha in dados[chave]),
                    Decimal(0),
                )
                # A quebra arredonda cada grupo em centavos; a diferença com o
                # total arredondado fica abaixo de um centavo por grupo.
                self.assertLess(
                    abs(total - somado), Decimal("0.01") * len(dados[chave]) + Decimal("0.01")
                )
                self.assertEqual(
                    sum(linha["contratos"] for linha in dados[chave]),
                    dados["total"]["contratos"],
                )

    def test_filtro_de_situacao_devolve_apenas_aquela_situacao(self):
        for situacao in ("VIGENTE", "ENCERRADO", "RENOVADO"):
            with self.subTest(situacao=situacao):
                linhas, _ = repository.listar(
                    {"situacao": situacao}, limite=200, offset=0,
                    ordenar="numero", dia=self.DIA,
                )
                self.assertEqual(
                    {linha["situacao"] for linha in linhas} - {situacao}, set()
                )

    def test_filtro_de_vencimento_respeita_a_janela(self):
        linhas, _ = repository.listar(
            {"vencendo_em": 90}, limite=200, offset=0, ordenar="numero", dia=self.DIA
        )
        for linha in linhas:
            with self.subTest(numero=linha["numero_contrato"]):
                self.assertIsNotNone(linha["dias_para_vencer"])
                self.assertGreaterEqual(linha["dias_para_vencer"], 0)
                self.assertLessEqual(linha["dias_para_vencer"], 90)

    def test_dias_para_vencer_bate_com_regras(self):
        """`dias_para_vencer` do SQL == `regras.dias_a_vencer()`.

        Só é verificável porque a expressão usa o `dia` recebido. Enquanto
        vinha de `vw_contratos_vigencia`, era o CURRENT_DATE do PostgreSQL —
        num banco em UTC e aplicação em UTC-3, outra data por 3 horas ao dia.
        """
        divergentes = []
        for contrato in self.contratos:
            linha = self.por_id[contrato.contrato_id]
            esperado = regras.dias_a_vencer(contrato, self.DIA)
            if linha["dias_para_vencer"] != esperado:
                divergentes.append(
                    f"{contrato.numero_contrato}: sql={linha['dias_para_vencer']} "
                    f"regras={esperado}"
                )
        self.assertEqual(divergentes, [], "SQL e regras.dias_a_vencer divergiram")

    def test_a_data_recebida_e_realmente_usada(self):
        """Mudar o `dia` tem de mudar os dias e a janela de vencimento.

        Blinda contra a volta da coluna da view, que ignorava este parâmetro.
        """
        um = repository.listar(
            {}, limite=5, offset=0, ordenar="numero", dia=self.DIA
        )[0]
        outro = repository.listar(
            {}, limite=5, offset=0, ordenar="numero",
            dia=self.DIA + timedelta(days=10),
        )[0]
        for antes, depois in zip(um, outro):
            with self.subTest(numero=antes["numero_contrato"]):
                self.assertEqual(
                    antes["dias_para_vencer"] - 10, depois["dias_para_vencer"]
                )

    def test_janela_de_vencimento_muda_com_a_data(self):
        de_hoje = repository.listar(
            {"vencendo_em": 30}, limite=200, offset=0, ordenar="numero",
            dia=self.DIA,
        )[1]
        de_um_ano = repository.listar(
            {"vencendo_em": 30}, limite=200, offset=0, ordenar="numero",
            dia=self.DIA.replace(year=self.DIA.year + 1),
        )[1]
        # Não se afirma qual é maior — só que a data move a janela.
        self.assertNotEqual(de_hoje, de_um_ano)

    def test_ordenacao_por_vencimento_usa_a_mesma_data(self):
        """Ordenar por uma data e exibir outra deixaria a lista fora de ordem."""
        linhas, _ = repository.listar(
            {}, limite=200, offset=0, ordenar="vencimento", dia=self.DIA
        )
        dias = [
            linha["dias_para_vencer"] for linha in linhas
            if linha["dias_para_vencer"] is not None
        ]
        self.assertEqual(dias, sorted(dias))

    def test_busca_por_numero_nao_interpreta_curinga(self):
        """'%' digitado é texto, não curinga: senão a busca devolveria tudo."""
        _, total = repository.listar(
            {"numero": "%"}, limite=1, offset=0, ordenar="numero", dia=self.DIA
        )
        self.assertEqual(total, 0)

    def test_paginacao_nao_repete_nem_perde_contrato(self):
        vistos = []
        for pagina in range(1, 6):
            linhas, _ = repository.listar(
                {}, limite=20, offset=(pagina - 1) * 20, ordenar="valor",
                dia=self.DIA,
            )
            vistos.extend(linha["contrato_id"] for linha in linhas)
        self.assertEqual(len(vistos), len(set(vistos)))
        self.assertEqual(len(vistos), self.total)

    def test_efetivo_dos_contratos_soma_a_cobertura_informada(self):
        """A soma do efetivo de todos os contratos == colaboradores mapeados.

        Se divergir, o de-para aponta para contrato inexistente, ou um
        departamento casa com mais de um contrato — e o número que a API
        informa como cobertura deixa de descrever o que ela devolve.

        A contagem por contrato sai em UMA consulta, não uma por contrato: o
        banco é remoto e 93 idas custavam mais de um minuto de suíte.
        """
        from sqlalchemy import text as sql

        from core.db import SessionLocal

        with SessionLocal() as sessao:
            por_contrato = sessao.execute(sql("""
                SELECT d.contrato_id, count(*) AS quantos
                  FROM public.departamento_contrato d
                  JOIN public.colaboradores c
                    ON c.departamento = d.departamento
                 GROUP BY d.contrato_id
            """)).all()

        cobertura = repository.cobertura_do_depara()
        self.assertEqual(
            sum(quantos for _, quantos in por_contrato),
            cobertura["colaboradores_mapeados"],
        )

        # E a função do repository concorda com o SQL, em alguns contratos.
        for contrato_id, esperado in sorted(
            por_contrato, key=lambda linha: -linha[1]
        )[:5]:
            with self.subTest(contrato=str(contrato_id)):
                _, total = repository.listar_colaboradores_do_contrato(
                    contrato_id, limite=1, offset=0, apenas_ativos=False
                )
                self.assertEqual(total, esperado)

    def test_cobertura_nao_passa_do_total(self):
        cobertura = repository.cobertura_do_depara()
        self.assertLessEqual(
            cobertura["colaboradores_mapeados"],
            cobertura["colaboradores_com_departamento"],
        )
        self.assertLessEqual(
            cobertura["colaboradores_em_mapeamento_confirmado"],
            cobertura["colaboradores_mapeados"],
        )

    def test_cada_departamento_aponta_para_um_contrato_so(self):
        """A PK da tabela garante, mas o efetivo depende disso: um
        departamento em dois contratos contaria a mesma pessoa duas vezes."""
        from sqlalchemy import text as sql

        from core.db import SessionLocal

        with SessionLocal() as sessao:
            repetidos = sessao.execute(sql("""
                SELECT departamento, count(*) FROM public.departamento_contrato
                 GROUP BY departamento HAVING count(*) > 1
            """)).all()
        self.assertEqual(repetidos, [])

    def test_efetivo_nao_carrega_coluna_sensivel(self):
        """`raiseload=True` tem de bloquear o que não está na lista."""
        from sqlalchemy.exc import SQLAlchemyError

        for contrato in self.contratos:
            registros, total = repository.listar_colaboradores_do_contrato(
                contrato.contrato_id, limite=1, offset=0, apenas_ativos=False
            )
            if registros:
                break
        else:
            self.skipTest("nenhum contrato com efetivo mapeado")
        for campo in ("salario_base", "pix_chave", "conta", "beneficios"):
            with self.subTest(campo=campo):
                with self.assertRaises((SQLAlchemyError, AttributeError)):
                    getattr(registros[0], campo)

    def test_termo_sem_periodo_nao_rouba_a_vigencia(self):
        """Um aditivo de repactuação não pode virar o período do contrato.

        `ORDER BY vigencia_fim DESC` no PostgreSQL coloca NULL PRIMEIRO. Antes
        da 009, um termo sem período seria escolhido pela
        `vw_contratos_vigencia` como a vigência atual, e o contrato apareceria
        sem vigência. A view passou a filtrar `vigencia_fim IS NOT NULL`, e
        `regras.periodo_atual` já filtrava — este teste prova que as duas
        continuam de acordo com um termo assim na base.

        Grava numa transação e desfaz: não deixa rastro no banco.
        """
        from sqlalchemy import text as sql

        from core.db import SessionLocal

        contrato = self.contratos[0]
        sessao = SessionLocal()
        try:
            sessao.execute(sql("""
                INSERT INTO public.termos_aditivos
                    (contrato_id, sequencia, tipo, objeto)
                VALUES (:c, 9999, 'ADITIVO', 'REPACTUACAO')
            """), {"c": contrato.contrato_id})

            linha = sessao.execute(sql("""
                SELECT vigencia_inicio, vigencia_fim, origem_vigencia
                  FROM public.vw_contratos_vigencia WHERE contrato_id = :c
            """), {"c": contrato.contrato_id}).one()

            # A vigência continua a do termo de prorrogação, não nula.
            self.assertIsNotNone(linha.vigencia_fim)
            inicio, fim = regras.periodo_atual(contrato)
            self.assertEqual((linha.vigencia_inicio, linha.vigencia_fim),
                             (inicio, fim))

            sem_vigencia = sessao.execute(sql("""
                SELECT count(*) FROM public.vw_contratos_vigencia
                 WHERE vigencia_fim IS NULL
            """)).scalar()
            self.assertEqual(sem_vigencia, 0)
        finally:
            sessao.rollback()
            sessao.close()

    def test_eager_loading_cobre_tudo_que_as_regras_tocam(self):
        """As regras percorrem o contrato fora da sessão. Se faltasse um
        relacionamento em OPCOES_REGRAS, aqui daria DetachedInstanceError."""
        for contrato in self.contratos:
            with self.subTest(numero=contrato.numero_contrato):
                regras.resumo(contrato, self.DIA)
                regras.divergencias(contrato, self.DIA)


if __name__ == "__main__":
    unittest.main()
