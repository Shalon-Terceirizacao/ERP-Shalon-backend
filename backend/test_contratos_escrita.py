"""Testes das rotas de escrita de contratos.

Não acessa banco: o repository é substituído. O que se testa aqui é a
validação (tradução dos `Form.clean()` do sistema de origem), os dois efeitos
colaterais da edição do contrato, as regras do aviso conferido, e o contrato
HTTP (autenticação, perfil, status, envelope).

O que depende de banco — a gravação em si e o isolamento entre contratos — foi
exercido contra o PostgreSQL real e está descrito no README.
"""

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import jwt
from flask import Flask

with patch("core.logger.configure_logging"):
    from core.config import Config
    from core.models.contratos import NotaImportacaoContrato
    from modules.contratos import regras, repository, service
    from modules.contratos.exceptions import (
        AvisoNaoCalculado,
        ContratoDuplicado,
        ContratoNaoEncontrado,
        ErroNaoEhAviso,
        ParametroInvalido,
        PeriodoSobreposto,
        ReferenciaDuplicada,
        RegistroNaoEncontrado,
        RepactuacaoDuplicada,
        SequenciaDuplicada,
    )
    from modules.contratos.routes import bp

from test_contratos_regras import contrato_limpo

BASE = "/api/v1/contratos"
CID = UUID("11111111-2222-3333-4444-555555555555")
SEGREDO = "chave-exclusiva-dos-testes-nao-usar-em-producao"
DIA = date(2026, 6, 15)

# (método, rota, corpo) de toda rota de escrita, para as asserções de
# autenticação valerem para todas sem repetir o teste.
ROTAS_ESCRITA = (
    ("patch", f"{BASE}/{CID}", {"observacoes": "x"}),
    ("post", f"{BASE}/{CID}/itens", {"funcao": "VIGILANTE", "postos": 1}),
    ("patch", f"{BASE}/{CID}/itens/1", {"postos": 2}),
    ("delete", f"{BASE}/{CID}/itens/1", None),
    ("post", f"{BASE}/{CID}/contatos", {"nome": "Ana"}),
    ("patch", f"{BASE}/{CID}/contatos/1", {"ativo": False}),
    ("post", f"{BASE}/{CID}/repactuacoes", {"ano_cct": 2026, "status": "PENDENTE"}),
    ("patch", f"{BASE}/{CID}/repactuacoes/1", {"status": "CONCEDIDO"}),
    ("post", f"{BASE}/{CID}/termos",
     {"tipo": "ADITIVO", "objeto": "REPACTUACAO"}),
    ("patch", f"{BASE}/{CID}/termos/1", {"observacao": "x"}),
    ("post", f"{BASE}/{CID}/eventos", {"tipo": "CONTATO", "descricao": "x"}),
    ("post", f"{BASE}/{CID}/avisos-conferidos", {"texto": "x"}),
    ("delete", f"{BASE}/{CID}/avisos-conferidos/1", None),
    ("patch", f"{BASE}/{CID}/notas/1", {"conferida": True}),
    ("post", f"{BASE}/referencias/funcoes", {"nome": "X"}),
    ("patch", f"{BASE}/referencias/funcoes/1", {"nome": "Y"}),
)

REFERENCIAS_FALSAS = {
    "funcoes": [{"funcao_id": 7, "nome": "VIGILANTE", "ativo": True}],
    "complementos": [{"complemento_id": 3, "nome": "NOTURNO", "ativo": True}],
    "jornadas": [{"jornada_id": 5, "nome": "12X36", "ativo": True,
                  "revezamento": True}],
    "leis": [{"lei_id": 2, "codigo": "14.133/21", "nome": "Lei 14.133",
              "prazo_meses": 60, "excepcional_meses": 0}],
    "sindicatos": [{"sindicato_id": 1, "nome": "SEAC-PE", "data_base": 1}],
}


def _app() -> Flask:
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.register_blueprint(bp, url_prefix=BASE)
    return app


def _token(role="admin", expira_em=timedelta(minutes=5)) -> dict:
    token = jwt.encode({
        "sub": "00000000-0000-0000-0000-0000000000aa", "role": role,
        "exp": datetime.now(timezone.utc) + expira_em,
    }, SEGREDO, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


class _Base(unittest.TestCase):
    """Substitui as leituras que todo caminho de escrita usa."""

    def setUp(self):
        self.referencias = patch.object(
            repository, "listar_referencias", return_value=REFERENCIAS_FALSAS
        )
        self.referencias.start()
        self.addCleanup(self.referencias.stop)
        self.existe = patch.object(repository, "contrato_existe", return_value=True)
        self.existe.start()
        self.addCleanup(self.existe.stop)
        self.evento = patch.object(repository, "criar_evento", return_value={})
        self.espiao_evento = self.evento.start()
        self.addCleanup(self.evento.stop)


class AutenticacaoEscritaTest(unittest.TestCase):
    """Nenhuma rota de escrita grava sem token e sem perfil."""

    def setUp(self):
        config = patch.object(Config, "JWT_SECRET_KEY", SEGREDO)
        config.start()
        self.addCleanup(config.stop)
        self.client = _app().test_client()

    def test_sem_token_401_e_service_nao_chamado(self):
        for metodo, rota, corpo in ROTAS_ESCRITA:
            with self.subTest(rota=f"{metodo} {rota}"):
                with patch.object(service, "atualizar_contrato") as alvo:
                    resposta = getattr(self.client, metodo)(rota, json=corpo)
                self.assertEqual(resposta.status_code, 401)
                alvo.assert_not_called()

    def test_colaborador_403(self):
        for metodo, rota, corpo in ROTAS_ESCRITA:
            with self.subTest(rota=f"{metodo} {rota}"):
                resposta = getattr(self.client, metodo)(
                    rota, json=corpo, headers=_token("colaborador")
                )
                self.assertEqual(resposta.status_code, 403)

    def test_usuario_comum_403(self):
        for metodo, rota, corpo in ROTAS_ESCRITA:
            with self.subTest(rota=f"{metodo} {rota}"):
                resposta = getattr(self.client, metodo)(
                    rota, json=corpo, headers=_token("usuario")
                )
                self.assertEqual(resposta.status_code, 403)

    def test_corpo_json_ausente_da_400(self):
        resposta = self.client.patch(f"{BASE}/{CID}", headers=_token())
        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_corpo_json_malformado_da_400(self):
        resposta = self.client.post(
            f"{BASE}/{CID}/itens", data="{isso não é json",
            content_type="application/json", headers=_token(),
        )
        self.assertEqual(resposta.status_code, 400)


class StatusHttpTest(unittest.TestCase):
    """201 cria, 200 altera, 204 exclui (AGENTS.md §7)."""

    def setUp(self):
        config = patch.object(Config, "JWT_SECRET_KEY", SEGREDO)
        config.start()
        self.addCleanup(config.stop)
        self.client = _app().test_client()

    def _chamar(self, metodo, rota, corpo, nome_service, retorno):
        with patch.object(service, nome_service, return_value=retorno):
            return getattr(self.client, metodo)(
                rota, json=corpo, headers=_token()
            )

    def test_criacoes_devolvem_201(self):
        casos = [
            ("post", f"{BASE}/{CID}/itens", {"funcao": "V", "postos": 1}, "criar_item"),
            ("post", f"{BASE}/{CID}/contatos", {"nome": "Ana"}, "criar_contato"),
            ("post", f"{BASE}/{CID}/repactuacoes",
             {"ano_cct": 2026, "status": "PENDENTE"}, "criar_repactuacao"),
            ("post", f"{BASE}/{CID}/termos",
             {"tipo": "ADITIVO", "objeto": "REPACTUACAO"}, "criar_termo"),
            ("post", f"{BASE}/{CID}/eventos",
             {"tipo": "CONTATO", "descricao": "x"}, "criar_evento"),
            ("post", f"{BASE}/{CID}/avisos-conferidos", {"texto": "x"},
             "conferir_aviso"),
            ("post", f"{BASE}/referencias/funcoes", {"nome": "X"},
             "criar_referencia"),
        ]
        for metodo, rota, corpo, nome in casos:
            with self.subTest(rota=rota):
                resposta = self._chamar(
                    metodo, rota, corpo, nome, {"data": {}, "message": "ok"}
                )
                self.assertEqual(resposta.status_code, 201)
                self.assertEqual(set(resposta.get_json()), {"data", "message"})

    def test_alteracoes_devolvem_200(self):
        casos = [
            ("patch", f"{BASE}/{CID}", {"observacoes": "x"}, "atualizar_contrato"),
            ("patch", f"{BASE}/{CID}/itens/1", {"postos": 2}, "atualizar_item"),
            ("patch", f"{BASE}/{CID}/contatos/1", {"ativo": True},
             "atualizar_contato"),
            ("patch", f"{BASE}/{CID}/repactuacoes/1", {"status": "CONCEDIDO"},
             "atualizar_repactuacao"),
            ("patch", f"{BASE}/{CID}/termos/1", {"observacao": "x"},
             "atualizar_termo"),
            ("patch", f"{BASE}/{CID}/notas/1", {"conferida": True}, "conferir_nota"),
            ("patch", f"{BASE}/referencias/funcoes/1", {"nome": "Y"},
             "atualizar_referencia"),
        ]
        for metodo, rota, corpo, nome in casos:
            with self.subTest(rota=rota):
                resposta = self._chamar(
                    metodo, rota, corpo, nome, {"data": {}, "message": "ok"}
                )
                self.assertEqual(resposta.status_code, 200)

    def test_exclusoes_devolvem_204_sem_corpo(self):
        for rota, nome in (
            (f"{BASE}/{CID}/itens/1", "excluir_item"),
            (f"{BASE}/{CID}/avisos-conferidos/1", "desconferir_aviso"),
        ):
            with self.subTest(rota=rota):
                with patch.object(service, nome, return_value=None):
                    resposta = self.client.delete(rota, headers=_token())
                self.assertEqual(resposta.status_code, 204)
                self.assertEqual(resposta.get_data(), b"")

    def test_usuario_do_token_chega_ao_service(self):
        """A identidade de quem grava vem do token, nunca do corpo."""
        with patch.object(
            service, "criar_evento", return_value={"data": {}, "message": "ok"}
        ) as espiao:
            self.client.post(
                f"{BASE}/{CID}/eventos",
                json={"tipo": "CONTATO", "descricao": "x", "usuario": "forjado"},
                headers=_token(),
            )
        self.assertEqual(
            espiao.call_args.kwargs["usuario"],
            "00000000-0000-0000-0000-0000000000aa",
        )

    def test_erro_de_dominio_preserva_status(self):
        for erro, status in (
            (ContratoNaoEncontrado(), 404),
            (RegistroNaoEncontrado(), 404),
            (ContratoDuplicado(), 409),
            (RepactuacaoDuplicada(), 409),
            (ReferenciaDuplicada(), 409),
            (AvisoNaoCalculado(), 422),
            (ErroNaoEhAviso(), 422),
            (ParametroInvalido("ruim"), 400),
        ):
            with self.subTest(erro=type(erro).__name__):
                with patch.object(
                    service, "atualizar_contrato", side_effect=erro
                ):
                    resposta = self.client.patch(
                        f"{BASE}/{CID}", json={"observacoes": "x"},
                        headers=_token(),
                    )
                self.assertEqual(resposta.status_code, status)

    def test_erro_inesperado_na_escrita_nao_vaza(self):
        with patch.object(
            service, "criar_item", side_effect=RuntimeError("senha=abc")
        ):
            resposta = self.client.post(
                f"{BASE}/{CID}/itens", json={"funcao": "V", "postos": 1},
                headers=_token(),
            )
        self.assertEqual(resposta.status_code, 500)
        self.assertNotIn("abc", resposta.get_data(as_text=True))


class PatchContratoTest(_Base):
    """Validação e os dois efeitos colaterais da edição."""

    def setUp(self):
        super().setUp()
        self.contrato = contrato_limpo()
        self.contrato.contrato_id = CID
        self.contrato.orgao_id = 9
        self.obter = patch.object(
            repository, "obter_para_regras", return_value=self.contrato
        )
        self.obter.start()
        self.addCleanup(self.obter.stop)
        self.gravar = patch.object(
            repository, "atualizar_contrato",
            side_effect=lambda cid, campos, eventos: {
                "contrato_id": cid, **campos
            },
        )
        self.espiao = self.gravar.start()
        self.addCleanup(self.gravar.stop)
        self.duplicado = patch.object(
            repository, "numero_usado_por_outro", return_value=False
        )
        self.duplicado.start()
        self.addCleanup(self.duplicado.stop)
        self.lei = patch.object(
            repository, "obter_lei_por_codigo",
            return_value=SimpleNamespace(**REFERENCIAS_FALSAS["leis"][0]),
        )
        self.lei.start()
        self.addCleanup(self.lei.stop)

    def _patch(self, data):
        return service.atualizar_contrato(CID, data, usuario="u", dia=DIA)

    def _campos(self):
        return self.espiao.call_args.args[1]

    def _eventos(self):
        return self.espiao.call_args.args[2]

    # --- efeito 1: limite calculado pela lei ------------------------------
    def test_limite_nulo_e_calculado_pela_lei(self):
        """O formulário de origem diz: deixe em branco para o sistema calcular."""
        self._patch({"limite_vigencia": None})
        # contrato_limpo: início 2026-01-01, lei de 60 meses -> 2030-12-31
        self.assertEqual(self._campos()["limite_vigencia"], date(2030, 12, 31))

    def test_limite_informado_e_respeitado(self):
        self._patch({"limite_vigencia": "2029-06-30"})
        self.assertEqual(self._campos()["limite_vigencia"], date(2029, 6, 30))

    def test_limite_calculado_com_a_data_de_inicio_nova(self):
        """Mudar o início e limpar o limite na mesma chamada usa o início novo."""
        self._patch({"data_inicio": "2027-01-01", "limite_vigencia": None})
        self.assertEqual(self._campos()["limite_vigencia"], date(2031, 12, 31))

    def test_limite_calculado_com_o_prazo_da_lei_nova(self):
        lei_nova = {"lei_id": 3, "codigo": "8.666/93", "nome": "Lei 8.666",
                    "prazo_meses": 24, "excepcional_meses": 0}
        with patch.object(
            repository, "listar_referencias",
            return_value={**REFERENCIAS_FALSAS, "leis": [lei_nova]},
        ), patch.object(
            repository, "obter_lei_por_codigo",
            return_value=SimpleNamespace(**lei_nova),
        ):
            self._patch({"lei": "8.666/93", "limite_vigencia": None})
        # 2026-01-01 + 24 meses − 1 dia
        self.assertEqual(self._campos()["limite_vigencia"], date(2027, 12, 31))

    def test_sem_lei_com_prazo_o_limite_fica_nulo(self):
        self.contrato.lei = SimpleNamespace(codigo="X", prazo_meses=None,
                                            excepcional_meses=0)
        self._patch({"limite_vigencia": None})
        self.assertIsNone(self._campos()["limite_vigencia"])

    # --- efeito 2: eventos do que mudou -----------------------------------
    def test_alteracao_de_prazo_gera_evento(self):
        self._patch({"limite_vigencia": "2029-06-30"})
        eventos = self._eventos()
        self.assertEqual(len(eventos), 1)
        self.assertIn("Limite de vigência alterado", eventos[0]["descricao"])
        self.assertIn("30/06/2029", eventos[0]["descricao"])
        self.assertTrue(eventos[0]["automatico"])
        self.assertEqual(eventos[0]["registrado_por"], "u")

    def test_alteracao_de_situacao_gera_evento(self):
        self._patch({"situacao_manual": "RENOVADO"})
        self.assertIn("Status de renovação", self._eventos()[0]["descricao"])

    def test_campo_sem_mudanca_nao_gera_evento(self):
        self._patch({"situacao_manual": None})  # já era None
        self.assertEqual(self._eventos(), [])

    def test_campo_fora_da_lista_nao_gera_evento(self):
        self._patch({"observacoes": "qualquer nota"})
        self.assertEqual(self._eventos(), [])

    def test_valor_nulo_aparece_como_automatico_no_evento(self):
        self.contrato.limite_vigencia = None
        self._patch({"limite_vigencia": "2029-06-30"})
        self.assertIn("automático →", self._eventos()[0]["descricao"])

    # --- validação ---------------------------------------------------------
    def test_orgao_nao_e_editavel(self):
        """Trocar o órgão muda a chave natural e o cliente faturado."""
        with self.assertRaises(ParametroInvalido) as ctx:
            self._patch({"orgao_id": 1})
        self.assertIn("orgao_id", str(ctx.exception))

    def test_cliente_nao_e_editavel(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"cliente_id": str(uuid4())})

    def test_corpo_vazio_e_recusado(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({})

    def test_campo_desconhecido_e_recusado(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"departamento": "X"})

    def test_data_fim_antes_do_inicio(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"data_fim": "2025-01-01"})

    def test_limite_antes_do_inicio(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"limite_vigencia": "2025-01-01"})

    def test_data_inicio_nao_pode_ficar_vazia(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"data_inicio": None})

    def test_coerencia_usa_o_valor_atual_do_que_nao_muda(self):
        """Enviar só data_fim compara com o início que já está gravado."""
        self._patch({"data_fim": "2026-12-31"})
        self.assertEqual(self._campos()["data_fim"], date(2026, 12, 31))

    def test_situacao_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"situacao_manual": "QUASE"})

    def test_encerrado_e_situacao_valida(self):
        self._patch({"situacao_manual": "ENCERRADO"})
        self.assertEqual(self._campos()["situacao_manual"], "ENCERRADO")

    def test_status_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"status_contrato": "VIGENTE"})

    def test_lei_inexistente(self):
        with patch.object(repository, "obter_lei_por_codigo", return_value=None):
            with self.assertRaises(ParametroInvalido):
                self._patch({"lei": "99.999/99"})

    def test_sindicato_inexistente(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"sindicato": "NAO EXISTE"})

    def test_sindicato_nulo_desvincula(self):
        self._patch({"sindicato": None})
        self.assertIsNone(self._campos()["sindicato_id"])

    def test_numero_duplicado_no_orgao(self):
        with patch.object(
            repository, "numero_usado_por_outro", return_value=True
        ):
            with self.assertRaises(ContratoDuplicado):
                self._patch({"numero_contrato": "001/2020"})

    def test_numero_vazio_e_recusado(self):
        with self.assertRaises(ParametroInvalido):
            self._patch({"numero_contrato": "   "})

    def test_contrato_inexistente(self):
        with patch.object(repository, "obter_para_regras", return_value=None):
            with self.assertRaises(ContratoNaoEncontrado):
                self._patch({"observacoes": "x"})


class ItemTest(_Base):
    """A tradução de `ItemForm.clean()`: POSTO e HORA são exclusivos."""

    def setUp(self):
        super().setUp()
        self.criar = patch.object(
            repository, "criar_item", side_effect=lambda cid, campos: {
                "item_id": 1, **campos
            },
        )
        self.espiao = self.criar.start()
        self.addCleanup(self.criar.stop)

    def _criar(self, data):
        service.criar_item(CID, data, usuario="u", dia=DIA)
        return self.espiao.call_args.args[1]

    def test_posto_assume_funcionarios_igual_a_postos(self):
        """O integrado preenche funcionários com postos quando não informado."""
        campos = self._criar({"funcao": "VIGILANTE", "postos": 3})
        self.assertEqual(campos["funcionarios"], 3)

    def test_funcionarios_informado_e_respeitado(self):
        campos = self._criar({"funcao": "VIGILANTE", "postos": 3,
                              "funcionarios": 6})
        self.assertEqual(campos["funcionarios"], 6)

    def test_posto_zera_horas(self):
        """O CHECK do banco recusa POSTO com horas_mes."""
        campos = self._criar({"funcao": "VIGILANTE", "postos": 1,
                              "horas_mes": 100})
        self.assertIsNone(campos["horas_mes"])

    def test_hora_zera_postos_e_funcionarios(self):
        campos = self._criar({"funcao": "VIGILANTE", "tipo_cobranca": "HORA",
                              "horas_mes": 160, "postos": 5, "funcionarios": 5})
        self.assertIsNone(campos["postos"])
        self.assertIsNone(campos["funcionarios"])
        self.assertEqual(campos["horas_mes"], Decimal("160"))

    def test_posto_exige_postos(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE"})

    def test_posto_com_zero_postos_e_recusado(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "postos": 0})

    def test_hora_exige_horas(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "tipo_cobranca": "HORA"})

    def test_funcao_obrigatoria(self):
        with self.assertRaises(ParametroInvalido) as ctx:
            self._criar({"postos": 1})
        self.assertIn("funcao", str(ctx.exception))

    def test_funcao_inexistente_orienta_a_cadastrar(self):
        with self.assertRaises(ParametroInvalido) as ctx:
            self._criar({"funcao": "NAO EXISTE", "postos": 1})
        self.assertIn("referencias/funcoes", str(ctx.exception))

    def test_funcao_resolvida_por_nome_sem_caixa(self):
        campos = self._criar({"funcao": "vigilante", "postos": 1})
        self.assertEqual(campos["funcao_id"], 7)

    def test_jornada_e_complemento_opcionais(self):
        campos = self._criar({"funcao": "VIGILANTE", "postos": 1,
                              "jornada": "12X36", "complemento": "NOTURNO"})
        self.assertEqual(campos["jornada_id"], 5)
        self.assertEqual(campos["complemento_id"], 3)

    def test_tipo_de_cobranca_invalido(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "tipo_cobranca": "MENSAL",
                         "postos": 1})

    def test_turno_invalido(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "postos": 1, "turno": "MADRUGADA"})

    def test_postos_negativo(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "postos": -1})

    def test_postos_nao_inteiro(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "postos": "dois"})

    def test_campo_desconhecido(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"funcao": "VIGILANTE", "postos": 1, "xpto": 1})

    def test_inclusao_gera_evento(self):
        self._criar({"funcao": "VIGILANTE", "postos": 2})
        self.assertIn("Função incluída", self.espiao_evento.call_args.args[1]["descricao"])

    def test_edicao_mantem_o_tipo_atual(self):
        """PATCH que só muda postos não precisa reenviar tipo nem função."""
        atual = {"item_id": 1, "tipo_cobranca": "POSTO", "funcao_id": 7,
                 "postos": 2, "funcionarios": 2, "horas_mes": None}
        with patch.object(repository, "obter_item", return_value=atual), \
             patch.object(
                 repository, "atualizar_item",
                 side_effect=lambda c, i, campos: {"item_id": i, **campos},
             ) as gravar:
            service.atualizar_item(CID, 1, {"postos": 5}, usuario="u", dia=DIA)
        campos = gravar.call_args.args[2]
        self.assertEqual(campos["tipo_cobranca"], "POSTO")
        self.assertEqual(campos["postos"], 5)

    def test_edicao_de_item_inexistente(self):
        with patch.object(repository, "obter_item", return_value=None):
            with self.assertRaises(RegistroNaoEncontrado):
                service.atualizar_item(CID, 1, {"postos": 1})

    def test_exclusao_de_item_inexistente(self):
        with patch.object(repository, "excluir_item", return_value=None):
            with self.assertRaises(RegistroNaoEncontrado):
                service.excluir_item(CID, 1)

    def test_exclusao_gera_evento_com_o_que_saiu(self):
        with patch.object(
            repository, "excluir_item",
            return_value={"item_id": 1, "tipo_cobranca": "POSTO",
                          "funcao_id": 7, "postos": 4},
        ):
            service.excluir_item(CID, 1, usuario="u", dia=DIA)
        descricao = self.espiao_evento.call_args.args[1]["descricao"]
        self.assertIn("Função excluída", descricao)
        self.assertIn("VIGILANTE", descricao)


class ContatoTest(_Base):
    def test_nome_obrigatorio(self):
        with self.assertRaises(ParametroInvalido):
            service.criar_contato(CID, {"papel": "GESTOR"})

    def test_papel_padrao_e_gestor(self):
        with patch.object(
            repository, "criar_contato",
            side_effect=lambda c, campos: {"contato_id": 1, **campos},
        ) as gravar:
            service.criar_contato(CID, {"nome": "Ana"}, usuario="u", dia=DIA)
        self.assertEqual(gravar.call_args.args[1]["papel"], "GESTOR")

    def test_papel_invalido(self):
        with self.assertRaises(ParametroInvalido):
            service.criar_contato(CID, {"nome": "Ana", "papel": "DIRETOR"})

    def test_cadastro_gera_evento(self):
        with patch.object(
            repository, "criar_contato",
            return_value={"contato_id": 1, "papel": "FISCAL", "nome": "Ana"},
        ):
            service.criar_contato(
                CID, {"nome": "Ana", "papel": "FISCAL"}, usuario="u", dia=DIA
            )
        self.assertIn("Fiscal cadastrado", self.espiao_evento.call_args.args[1]["descricao"])

    def test_edicao_sem_campos(self):
        with self.assertRaises(ParametroInvalido):
            service.atualizar_contato(CID, 1, {})

    def test_contato_de_outro_contrato(self):
        with patch.object(repository, "atualizar_contato", return_value=None):
            with self.assertRaises(RegistroNaoEncontrado):
                service.atualizar_contato(CID, 1, {"ativo": False})


class RepactuacaoTest(_Base):
    def setUp(self):
        super().setUp()
        self.usado = patch.object(
            repository, "ano_de_cct_usado", return_value=False
        )
        self.usado.start()
        self.addCleanup(self.usado.stop)

    def test_ano_repetido_da_409(self):
        with patch.object(repository, "ano_de_cct_usado", return_value=True):
            with self.assertRaises(RepactuacaoDuplicada):
                service.criar_repactuacao(
                    CID, {"ano_cct": 2026, "status": "PENDENTE"}
                )

    def test_status_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            service.criar_repactuacao(CID, {"ano_cct": 2026, "status": "OK"})

    def test_ano_absurdo(self):
        for ano in (1800, 2500, "dois mil"):
            with self.subTest(ano=ano), self.assertRaises(ParametroInvalido):
                service.criar_repactuacao(
                    CID, {"ano_cct": ano, "status": "PENDENTE"}
                )

    def test_criacao_gera_evento(self):
        with patch.object(
            repository, "criar_repactuacao",
            return_value={"repactuacao_id": 1, "ano_cct": 2026,
                          "status": "PENDENTE"},
        ):
            service.criar_repactuacao(
                CID, {"ano_cct": 2026, "status": "PENDENTE"}, usuario="u", dia=DIA
            )
        self.assertIn("Repactuação 2026", self.espiao_evento.call_args.args[1]["descricao"])

    def test_unique_do_banco_tambem_vira_409(self):
        """Duas requisições no mesmo ano passam a checagem; o UNIQUE resolve."""
        from sqlalchemy.exc import IntegrityError

        with patch.object(
            repository, "criar_repactuacao",
            side_effect=IntegrityError("x", {}, Exception("dup")),
        ):
            with self.assertRaises(RepactuacaoDuplicada):
                service.criar_repactuacao(
                    CID, {"ano_cct": 2026, "status": "PENDENTE"}
                )


class TermoTest(_Base):
    """Os efeitos da prorrogação, e as duas dimensões do termo."""

    def setUp(self):
        super().setUp()
        self.contrato = contrato_limpo()
        self.contrato.contrato_id = CID
        self.obter = patch.object(
            repository, "obter_para_regras", return_value=self.contrato
        )
        self.obter.start()
        self.addCleanup(self.obter.stop)
        self.proxima = patch.object(
            repository, "proxima_sequencia", return_value=2
        )
        self.proxima.start()
        self.addCleanup(self.proxima.stop)
        self.usada = patch.object(
            repository, "sequencia_usada", return_value=False
        )
        self.usada.start()
        self.addCleanup(self.usada.stop)
        self.gravar = patch.object(
            repository, "gravar_termo",
            side_effect=lambda c, campos, tid, limite, eventos: {
                "termo_id": tid or 1, **campos
            },
        )
        self.espiao = self.gravar.start()
        self.addCleanup(self.gravar.stop)

    def _criar(self, data):
        service.criar_termo(CID, data, usuario="u", dia=DIA)
        return self.espiao.call_args.args

    def _campos(self):
        return self.espiao.call_args.args[1]

    def _limite(self):
        return self.espiao.call_args.args[3]

    def _eventos(self):
        return self.espiao.call_args.args[4]

    # --- vocabulários -----------------------------------------------------
    def test_tipo_e_objeto_separados(self):
        self._criar({"tipo": "APOSTILAMENTO", "objeto": "REPACTUACAO"})
        campos = self._campos()
        self.assertEqual(campos["tipo"], "APOSTILAMENTO")
        self.assertEqual(campos["objeto"], "REPACTUACAO")

    def test_tipo_fora_do_vocabulario(self):
        """PRORROGACAO é objeto, não tipo — era o campo fundido antes da 008."""
        with self.assertRaises(ParametroInvalido):
            self._criar({"tipo": "PRORROGACAO", "objeto": "PRORROGACAO"})

    def test_objeto_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"tipo": "ADITIVO", "objeto": "ADITIVO"})

    def test_tipo_e_objeto_obrigatorios_na_criacao(self):
        for corpo in ({"objeto": "REPACTUACAO"}, {"tipo": "ADITIVO"}):
            with self.subTest(corpo=corpo), self.assertRaises(ParametroInvalido):
                self._criar(corpo)

    # --- período opcional --------------------------------------------------
    def test_termo_sem_periodo_e_aceito(self):
        """Repactuação não mexe na vigência: vai sem período."""
        self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO"})
        self.assertNotIn("vigencia_fim", self._campos())
        self.assertIsNone(self._limite())

    def test_prorrogacao_exige_periodo(self):
        for objeto in ("PRORROGACAO", "PRORROGACAO_EXCEPCIONAL"):
            with self.subTest(objeto=objeto), self.assertRaises(ParametroInvalido) as ctx:
                self._criar({"tipo": "ADITIVO", "objeto": objeto})
            self.assertIn("Prorrogação exige", str(ctx.exception))

    def test_meio_periodo_e_recusado(self):
        with self.assertRaises(ParametroInvalido) as ctx:
            self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO",
                         "vigencia_inicio": "2028-01-01"})
        self.assertIn("juntos", str(ctx.exception))

    def test_fim_antes_do_inicio(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO",
                         "vigencia_inicio": "2028-01-01",
                         "vigencia_fim": "2027-01-01"})

    # --- efeito: a vigência se move sozinha -------------------------------
    def test_prorrogacao_nao_escreve_no_contrato(self):
        """A vigência atual é DERIVADA do termo: não há o que copiar."""
        self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO",
                     "vigencia_inicio": "2028-01-01",
                     "vigencia_fim": "2029-12-31"})
        self.assertIsNone(self._limite())
        self.assertIn("Vigência passa a", self._eventos()[0]["descricao"])

    def test_evento_do_termo_tem_tipo_proprio(self):
        self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO"})
        evento = self._eventos()[0]
        self.assertEqual(evento["tipo"], "TERMO")
        self.assertTrue(evento["automatico"])
        self.assertEqual(evento["registrado_por"], "u")

    # --- efeito: limite de vigência do excepcional ------------------------
    def test_excepcional_alarga_o_limite(self):
        # contrato_limpo: limite 2030-12-31
        self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO_EXCEPCIONAL",
                     "vigencia_inicio": "2031-01-01",
                     "vigencia_fim": "2032-12-31"})
        self.assertEqual(self._limite(), date(2032, 12, 31))
        self.assertIn("Limite de vigência passa a", self._eventos()[0]["descricao"])

    def test_excepcional_nao_encurta_o_limite(self):
        """Só alarga: um termo com fim antes do teto não baixa o teto."""
        self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO_EXCEPCIONAL",
                     "vigencia_inicio": "2028-01-01",
                     "vigencia_fim": "2029-12-31"})
        self.assertIsNone(self._limite())

    def test_excepcional_preenche_limite_vazio(self):
        self.contrato.limite_vigencia = None
        self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO_EXCEPCIONAL",
                     "vigencia_inicio": "2028-01-01",
                     "vigencia_fim": "2029-12-31"})
        self.assertEqual(self._limite(), date(2029, 12, 31))

    def test_prorrogacao_comum_nao_mexe_no_limite(self):
        """Só a excepcional autoriza passar do teto da lei."""
        self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO",
                     "vigencia_inicio": "2031-01-01",
                     "vigencia_fim": "2032-12-31"})
        self.assertIsNone(self._limite())

    def test_excepcional_resolve_o_aviso_de_limite(self):
        """O aviso procura um termo com objeto PRORROGACAO_EXCEPCIONAL.

        O aviso só existe na FAIXA excepcional: acima do prazo comum da lei e
        dentro do que ela permite de excepcional. Passar do máximo é ERRO, e o
        termo não o resolve — é dado errado, não falta de registro.
        """
        from core.models.contratos import TermoAditivo

        # Prazo comum até 31/12/2030; com 12 meses excepcionais, até 31/12/2031.
        contrato = contrato_limpo(limite_vigencia=date(2031, 6, 30))
        contrato.lei.excepcional_meses = 12

        def avisos_de_limite(c):
            return [
                d.texto for d in regras.calcular(c, DIA)
                if d.nivel == "AVISO" and "prorrogação excepcional" in d.texto
            ]

        self.assertEqual(len(avisos_de_limite(contrato)), 1)
        contrato.termos.append(TermoAditivo(
            sequencia=2, tipo="ADITIVO", objeto="PRORROGACAO_EXCEPCIONAL",
            vigencia_inicio=date(2028, 1, 1), vigencia_fim=date(2031, 6, 30),
        ))
        self.assertEqual(avisos_de_limite(contrato), [])

    def test_passar_do_maximo_da_lei_continua_erro_mesmo_com_termo(self):
        """O termo autoriza a faixa excepcional, não ultrapassar o máximo."""
        from core.models.contratos import TermoAditivo

        contrato = contrato_limpo(limite_vigencia=date(2033, 12, 31))
        contrato.lei.excepcional_meses = 12
        contrato.termos.append(TermoAditivo(
            sequencia=2, tipo="ADITIVO", objeto="PRORROGACAO_EXCEPCIONAL",
            vigencia_inicio=date(2028, 1, 1), vigencia_fim=date(2033, 12, 31),
        ))
        erros = [
            d.texto for d in regras.calcular(contrato, DIA) if d.nivel == "ERRO"
        ]
        self.assertTrue(any("passa do máximo da lei" in e for e in erros))

    # --- sequência e conflitos -------------------------------------------
    def test_sequencia_assumida_automaticamente(self):
        self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO"})
        self.assertEqual(self._campos()["sequencia"], 2)

    def test_sequencia_informada_e_respeitada(self):
        self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO",
                     "sequencia": 7})
        self.assertEqual(self._campos()["sequencia"], 7)

    def test_sequencia_repetida_da_409(self):
        with patch.object(repository, "sequencia_usada", return_value=True):
            with self.assertRaises(SequenciaDuplicada):
                self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO",
                             "sequencia": 1})

    def test_periodo_sobreposto_do_banco_vira_409(self):
        """O EXCLUDE do banco é o que garante; o erro é traduzido."""
        from sqlalchemy.exc import IntegrityError

        erro = IntegrityError(
            "x", {},
            Exception('conflicting key value violates exclusion constraint '
                      '"excl_termo_periodo"'),
        )
        with patch.object(repository, "gravar_termo", side_effect=erro):
            with self.assertRaises(PeriodoSobreposto):
                self._criar({"tipo": "ADITIVO", "objeto": "PRORROGACAO",
                             "vigencia_inicio": "2026-06-01",
                             "vigencia_fim": "2027-06-01"})

    def test_unique_de_sequencia_do_banco_vira_409(self):
        from sqlalchemy.exc import IntegrityError

        erro = IntegrityError(
            "x", {},
            Exception('duplicate key value violates unique constraint '
                      '"uq_termo_contrato_sequencia"'),
        )
        with patch.object(repository, "gravar_termo", side_effect=erro):
            with self.assertRaises(SequenciaDuplicada):
                self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO"})

    def test_outro_integrity_error_nao_e_engolido(self):
        from sqlalchemy.exc import IntegrityError

        erro = IntegrityError("x", {}, Exception("violates foreign key"))
        with patch.object(repository, "gravar_termo", side_effect=erro):
            with self.assertRaises(IntegrityError):
                self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO"})

    # --- edição ------------------------------------------------------------
    def test_edicao_olha_o_termo_como_vai_ficar(self):
        """Mudar só o fim de uma prorrogação excepcional já gravada."""
        atual = {"termo_id": 3, "tipo": "ADITIVO",
                 "objeto": "PRORROGACAO_EXCEPCIONAL",
                 "vigencia_inicio": date(2031, 1, 1),
                 "vigencia_fim": date(2031, 12, 31), "sequencia": 2}
        with patch.object(repository, "obter_termo", return_value=atual):
            service.atualizar_termo(
                CID, 3, {"vigencia_fim": "2033-12-31"}, usuario="u", dia=DIA
            )
        self.assertEqual(self._limite(), date(2033, 12, 31))

    def test_edicao_de_termo_de_outro_contrato(self):
        with patch.object(repository, "obter_termo", return_value=None):
            with self.assertRaises(RegistroNaoEncontrado):
                service.atualizar_termo(CID, 1, {"observacao": "x"})

    def test_edicao_sem_campos(self):
        with patch.object(
            repository, "obter_termo",
            return_value={"termo_id": 1, "tipo": "ADITIVO",
                          "objeto": "REPACTUACAO", "vigencia_fim": None},
        ):
            with self.assertRaises(ParametroInvalido):
                service.atualizar_termo(CID, 1, {})

    def test_campo_desconhecido(self):
        with self.assertRaises(ParametroInvalido):
            self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO", "xpto": 1})

    def test_contrato_inexistente(self):
        with patch.object(repository, "obter_para_regras", return_value=None):
            with self.assertRaises(ContratoNaoEncontrado):
                self._criar({"tipo": "ADITIVO", "objeto": "REPACTUACAO"})


class EventoTest(_Base):
    def setUp(self):
        super().setUp()
        self.gravar = patch.object(
            repository, "criar_evento",
            side_effect=lambda c, campos: {"evento_id": 1, **campos},
        )
        self.espiao = self.gravar.start()
        self.addCleanup(self.gravar.stop)

    def test_tipo_e_descricao_obrigatorios(self):
        for corpo in ({"descricao": "x"}, {"tipo": "CONTATO"},
                      {"tipo": "CONTATO", "descricao": "   "}):
            with self.subTest(corpo=corpo), self.assertRaises(ParametroInvalido):
                service.criar_evento(CID, corpo)

    def test_tipo_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            service.criar_evento(CID, {"tipo": "SISTEMA", "descricao": "x"})

    def test_data_omitida_assume_hoje(self):
        service.criar_evento(CID, {"tipo": "CONTATO", "descricao": "x"}, dia=DIA)
        self.assertEqual(self.espiao.call_args.args[1]["data"], DIA)

    def test_evento_de_pessoa_nao_e_automatico(self):
        """Só o que o sistema registra sozinho é automático."""
        service.criar_evento(CID, {"tipo": "CONTATO", "descricao": "x"}, dia=DIA)
        self.assertFalse(self.espiao.call_args.args[1]["automatico"])


class AvisoConferidoTest(_Base):
    def setUp(self):
        super().setUp()
        self.contrato = contrato_limpo(contrato_analit=None)
        self.contrato.contrato_id = CID
        self.obter = patch.object(
            repository, "obter_para_regras", return_value=self.contrato
        )
        self.obter.start()
        self.addCleanup(self.obter.stop)
        self.gravar = patch.object(
            repository, "conferir_aviso",
            side_effect=lambda c, texto, por: {
                "aviso_id": 1, "texto": texto, "conferido_por": por
            },
        )
        self.espiao = self.gravar.start()
        self.addCleanup(self.gravar.stop)

    def _aviso_atual(self) -> str:
        return next(
            d.texto for d in regras.calcular(self.contrato, DIA)
            if d.nivel == "AVISO"
        )

    def test_aviso_atual_pode_ser_conferido(self):
        texto = self._aviso_atual()
        resultado = service.conferir_aviso(
            CID, {"texto": texto}, usuario="u", dia=DIA
        )
        self.assertEqual(resultado["data"]["texto"], texto)
        self.assertEqual(self.espiao.call_args.args[2], "u")

    def test_texto_que_as_regras_nao_produzem_da_422(self):
        """Aceitar qualquer texto deixaria lixo e o aviso real na tela."""
        with self.assertRaises(AvisoNaoCalculado):
            service.conferir_aviso(CID, {"texto": "inventado"}, dia=DIA)

    def test_erro_nao_pode_ser_conferido(self):
        com_erro = contrato_limpo(itens=[])  # "Contrato sem funções." é ERRO
        com_erro.contrato_id = CID
        texto = next(
            d.texto for d in regras.calcular(com_erro, DIA) if d.nivel == "ERRO"
        )
        with patch.object(repository, "obter_para_regras", return_value=com_erro):
            with self.assertRaises(ErroNaoEhAviso):
                service.conferir_aviso(CID, {"texto": texto}, dia=DIA)

    def test_texto_obrigatorio(self):
        for corpo in ({}, {"texto": ""}, {"texto": "   "}, {"texto": 7}):
            with self.subTest(corpo=corpo), self.assertRaises(ParametroInvalido):
                service.conferir_aviso(CID, corpo, dia=DIA)

    def test_campo_desconhecido(self):
        with self.assertRaises(ParametroInvalido):
            service.conferir_aviso(
                CID, {"texto": self._aviso_atual(), "nivel": "AVISO"}, dia=DIA
            )

    def test_contrato_inexistente(self):
        with patch.object(repository, "obter_para_regras", return_value=None):
            with self.assertRaises(ContratoNaoEncontrado):
                service.conferir_aviso(CID, {"texto": "x"}, dia=DIA)

    def test_desfazer_aviso_inexistente(self):
        with patch.object(repository, "desconferir_aviso", return_value=False):
            with self.assertRaises(RegistroNaoEncontrado):
                service.desconferir_aviso(CID, 1)


class NotaTest(_Base):
    def test_conferida_obrigatoria(self):
        with self.assertRaises(ParametroInvalido):
            service.conferir_nota(CID, 1, {})

    def test_conferida_precisa_ser_booleano(self):
        with self.assertRaises(ParametroInvalido):
            service.conferir_nota(CID, 1, {"conferida": "sim"})

    def test_nota_de_outro_contrato(self):
        with patch.object(repository, "conferir_nota", return_value=None):
            with self.assertRaises(RegistroNaoEncontrado):
                service.conferir_nota(CID, 1, {"conferida": True})

    def test_desfazer_limpa_quem_conferiu(self):
        with patch.object(
            repository, "conferir_nota",
            side_effect=lambda c, n, conferida, por: {
                "nota_id": n, "conferida": conferida, "conferida_por": por
            },
        ) as gravar:
            service.conferir_nota(CID, 1, {"conferida": False}, usuario="u")
        self.assertIs(gravar.call_args.args[2], False)
        # O autor é apagado junto: autoria só vale enquanto a conferência vale.
        self.assertIsNone(gravar.call_args.args[3])


class ReferenciaTest(_Base):
    def setUp(self):
        super().setUp()
        self.dup = patch.object(
            repository, "referencia_duplicada", return_value=False
        )
        self.dup.start()
        self.addCleanup(self.dup.stop)
        self.criar = patch.object(
            repository, "criar_referencia",
            side_effect=lambda tipo, campos: {"funcao_id": 1, **campos},
        )
        self.espiao = self.criar.start()
        self.addCleanup(self.criar.stop)

    def test_nome_vai_para_maiusculas(self):
        """Senão a mesma função entra duas vezes com grafias diferentes."""
        service.criar_referencia("funcoes", {"nome": "porteiro diurno"})
        self.assertEqual(self.espiao.call_args.args[1]["nome"], "PORTEIRO DIURNO")

    def test_tipo_inexistente_da_404(self):
        with self.assertRaises(RegistroNaoEncontrado):
            service.criar_referencia("departamentos", {"nome": "X"})

    def test_nome_duplicado_da_409(self):
        with patch.object(repository, "referencia_duplicada", return_value=True):
            with self.assertRaises(ReferenciaDuplicada):
                service.criar_referencia("funcoes", {"nome": "VIGILANTE"})

    def test_nome_obrigatorio(self):
        with self.assertRaises(ParametroInvalido):
            service.criar_referencia("funcoes", {})

    def test_campo_de_outra_lista_e_recusado(self):
        """`revezamento` é de jornadas; em funcoes não existe."""
        with self.assertRaises(ParametroInvalido):
            service.criar_referencia("funcoes", {"nome": "X", "revezamento": True})

    def test_jornada_aceita_revezamento(self):
        service.criar_referencia("jornadas", {"nome": "12X36",
                                              "revezamento": True})
        self.assertTrue(self.espiao.call_args.args[1]["revezamento"])

    def test_lei_exige_codigo_e_nome(self):
        with self.assertRaises(ParametroInvalido):
            service.criar_referencia("leis", {"nome": "Lei nova"})

    def test_lei_com_prazo(self):
        service.criar_referencia("leis", {
            "codigo": "15.000/26", "nome": "Lei nova", "prazo_meses": 48,
            "excepcional_meses": 12,
        })
        campos = self.espiao.call_args.args[1]
        self.assertEqual(campos["prazo_meses"], 48)
        self.assertEqual(campos["excepcional_meses"], 12)

    def test_data_base_fora_do_ano(self):
        for mes in (0, 13):
            with self.subTest(mes=mes), self.assertRaises(ParametroInvalido):
                service.criar_referencia(
                    "sindicatos", {"nome": "X", "data_base": mes}
                )

    def test_data_base_nula_e_aceita(self):
        service.criar_referencia("sindicatos", {"nome": "X", "data_base": None})
        self.assertIsNone(self.espiao.call_args.args[1]["data_base"])

    def test_edicao_sem_campos(self):
        with self.assertRaises(ParametroInvalido):
            service.atualizar_referencia("funcoes", 1, {})

    def test_edicao_de_inexistente(self):
        with patch.object(repository, "atualizar_referencia", return_value=None):
            with self.assertRaises(RegistroNaoEncontrado):
                service.atualizar_referencia("funcoes", 1, {"nome": "X"})


class NotaSemReferenciaAPlanilhaTest(unittest.TestCase):
    """A nota da carga não cita a planilha na tela.

    Decisão do sistema de origem: a planilha foi só a montagem. O texto
    inteiro continua gravado no banco; isto é apresentação.
    """

    def test_prefixo_de_linha_e_removido(self):
        for entrada, esperado in (
            ("Linha 256: contrato por hora.", "Contrato por hora."),
            ("Linhas 219-220: duas linhas.", "Duas linhas."),
            ("Linhas 219–220: travessão.", "Travessão."),
        ):
            with self.subTest(entrada=entrada):
                self.assertEqual(
                    regras.sem_referencia_a_planilha(entrada), esperado
                )

    def test_texto_sem_prefixo_fica_igual(self):
        texto = "Valor mensal não é a soma das funções."
        self.assertEqual(regras.sem_referencia_a_planilha(texto), texto)

    def test_divergencia_da_nota_sai_limpa(self):
        contrato = contrato_limpo()
        contrato.notas = [NotaImportacaoContrato(
            nota_id=1, texto="Linha 9: algo estranho.", aba="itens",
            conferida=False,
        )]
        textos = [d.texto for d in regras.divergencias(contrato, DIA)]
        self.assertIn("Na carga inicial: Algo estranho.", textos)

    def test_nota_conferida_nao_aparece(self):
        contrato = contrato_limpo()
        contrato.notas = [NotaImportacaoContrato(
            nota_id=1, texto="Linha 9: algo.", aba="itens", conferida=True,
        )]
        self.assertEqual(
            [d for d in regras.divergencias(contrato, DIA) if d.nota_id], []
        )


if __name__ == "__main__":
    unittest.main()
