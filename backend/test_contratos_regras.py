"""Testes das regras de contratos (modules/contratos/regras.py).

Não acessa banco: as funções são puras e recebem o contrato já montado. Usa os
models reais (sem sessão) de propósito, para que um nome de campo errado
apareça como erro de teste e não em produção.
"""

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

with patch("core.logger.configure_logging"):
    from core.models.clientes import Clientes
    from core.models.contratos import (
        ContatoContrato,
        Contratos,
        Funcao,
        ItemContrato,
        Jornada,
        Lei,
        NotaImportacaoContrato,
        Orgao,
        Repactuacao,
        Sindicato,
        TermoAditivo,
    )
    from modules.contratos import regras

# Dia fixo em todos os testes: nenhuma asserção depende da data real.
DIA = date(2026, 6, 15)

CNPJ_OK = "12.345.678/0001-90"


def contrato_limpo(**sobrescreve) -> Contratos:
    """Contrato sem nenhuma divergência; cada teste estraga um pedaço."""
    cliente = Clientes(nome_cliente="Município X", cnpj=CNPJ_OK)
    orgao = Orgao(nome="Secretaria de Saúde", esfera="MUNICIPAL", uf="PE", cidade="Recife")
    orgao.cliente = cliente

    contrato = Contratos(
        numero_contrato="077/2026",
        contrato_analit="SAUDE 077/2026",
        data_inicio=date(2026, 1, 1),
        # 2026-01-01 + 60 meses − 1 dia
        limite_vigencia=date(2030, 12, 31),
        situacao_manual=None,
        valor_global_mensal=None,
    )
    contrato.orgao = orgao
    contrato.lei = Lei(codigo="14.133/21", nome="Lei 14.133", prazo_meses=60, excepcional_meses=0)
    contrato.sindicato = Sindicato(nome="SEAC-PE", data_base=1)

    contrato.termos = [
        TermoAditivo(
            sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
            vigencia_inicio=date(2026, 1, 1), vigencia_fim=date(2027, 12, 31),
        )
    ]
    contrato.itens = [
        ItemContrato(
            tipo_cobranca="POSTO", ordem=1, postos=2, funcionarios=2,
            valor_unitario=Decimal("3000.00"), funcao=Funcao(nome="Vigilante"),
        )
    ]
    contrato.repactuacoes = [Repactuacao(ano_cct=DIA.year, status="CONCEDIDO")]
    contrato.contatos = [ContatoContrato(nome="Maria", papel="GESTOR", ativo=True)]

    for campo, valor in sobrescreve.items():
        setattr(contrato, campo, valor)
    return contrato


def textos(divs) -> list[str]:
    return [d.texto for d in divs]


def niveis(divs) -> dict:
    return {d.texto: d.nivel for d in divs}


class SomaMesesTest(unittest.TestCase):
    def test_soma_simples(self):
        self.assertEqual(regras.soma_meses(date(2026, 1, 15), 12), date(2027, 1, 15))
        self.assertEqual(regras.soma_meses(date(2026, 1, 15), 60), date(2031, 1, 15))

    def test_limita_o_dia_ao_ultimo_do_mes(self):
        self.assertEqual(regras.soma_meses(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(regras.soma_meses(date(2028, 1, 31), 1), date(2028, 2, 29))
        self.assertEqual(regras.soma_meses(date(2026, 3, 31), 1), date(2026, 4, 30))

    def test_atravessa_o_ano(self):
        self.assertEqual(regras.soma_meses(date(2026, 11, 10), 3), date(2027, 2, 10))

    def test_zero_meses(self):
        self.assertEqual(regras.soma_meses(date(2026, 5, 7), 0), date(2026, 5, 7))


class LimitesTest(unittest.TestCase):
    def test_limite_legal(self):
        c = contrato_limpo()
        self.assertEqual(regras.limite_legal(c), date(2030, 12, 31))

    def test_limite_legal_sem_lei_ou_sem_prazo(self):
        self.assertIsNone(regras.limite_legal(contrato_limpo(lei=None)))
        c = contrato_limpo()
        c.lei = Lei(codigo="PRIVADO", nome="Privado", prazo_meses=None, excepcional_meses=0)
        self.assertIsNone(regras.limite_legal(c))

    def test_limite_legal_sem_data_inicio(self):
        self.assertIsNone(regras.limite_legal(contrato_limpo(data_inicio=None)))

    def test_limite_maximo_soma_o_excepcional(self):
        c = contrato_limpo()
        c.lei = Lei(codigo="8.666/93", nome="Lei 8.666", prazo_meses=60, excepcional_meses=12)
        self.assertEqual(regras.limite_legal(c), date(2030, 12, 31))
        self.assertEqual(regras.limite_maximo(c), date(2031, 12, 31))

    def test_limite_maximo_sem_excepcional_e_o_legal(self):
        c = contrato_limpo()
        self.assertEqual(regras.limite_maximo(c), regras.limite_legal(c))

    def test_excepcional(self):
        self.assertFalse(regras.excepcional(contrato_limpo()))
        # 6 dias além do limite legal passa da tolerância de 5
        self.assertTrue(regras.excepcional(contrato_limpo(limite_vigencia=date(2031, 1, 6))))
        # 5 dias está dentro da tolerância
        self.assertFalse(regras.excepcional(contrato_limpo(limite_vigencia=date(2031, 1, 5))))


class PeriodoESituacaoTest(unittest.TestCase):
    def test_periodo_vem_do_termo(self):
        c = contrato_limpo()
        self.assertEqual(regras.periodo_atual(c), (date(2026, 1, 1), date(2027, 12, 31)))

    def test_periodo_sem_termos_usa_a_vigencia_original(self):
        c = contrato_limpo(termos=[], data_fim=date(2026, 12, 31))
        self.assertEqual(regras.periodo_atual(c), (date(2026, 1, 1), date(2026, 12, 31)))

    def test_periodo_usa_o_termo_de_maior_fim(self):
        c = contrato_limpo()
        c.termos = [
            TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
                         vigencia_inicio=date(2026, 1, 1), vigencia_fim=date(2026, 12, 31)),
            TermoAditivo(sequencia=2, tipo="ADITIVO", objeto="PRORROGACAO",
                         vigencia_inicio=date(2027, 1, 1), vigencia_fim=date(2028, 6, 30)),
        ]
        self.assertEqual(regras.periodo_atual(c)[1], date(2028, 6, 30))

    def test_empate_de_fim_usa_a_maior_sequencia(self):
        c = contrato_limpo()
        c.termos = [
            TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
                         vigencia_inicio=date(2026, 1, 1), vigencia_fim=date(2027, 12, 31)),
            TermoAditivo(sequencia=2, tipo="ADITIVO", objeto="PRORROGACAO",
                         vigencia_inicio=date(2026, 6, 1), vigencia_fim=date(2027, 12, 31)),
        ]
        self.assertEqual(regras.termo_vigente(c).sequencia, 2)

    def test_situacao_vigente(self):
        self.assertEqual(regras.situacao(contrato_limpo(), DIA), "VIGENTE")

    def test_situacao_encerrado_pela_data(self):
        c = contrato_limpo()
        c.termos = [TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
                                 vigencia_inicio=date(2025, 1, 1), vigencia_fim=date(2026, 1, 31))]
        self.assertEqual(regras.situacao(c, DIA), "ENCERRADO")

    def test_situacao_manual_encerrado_vence_a_data(self):
        """Rescisão: encerra antes do fim do período."""
        c = contrato_limpo(situacao_manual="ENCERRADO")
        self.assertEqual(regras.situacao(c, DIA), "ENCERRADO")

    def test_situacao_manual_de_renovacao_aparece(self):
        for marcacao in ("EM RENOVAÇÃO", "RENOVADO", "EM FINALIZAÇÃO"):
            with self.subTest(marcacao=marcacao):
                c = contrato_limpo(situacao_manual=marcacao)
                self.assertEqual(regras.situacao(c, DIA), marcacao)

    def test_dias_a_vencer(self):
        self.assertEqual(
            regras.dias_a_vencer(contrato_limpo(), DIA),
            (date(2027, 12, 31) - DIA).days,
        )

    def test_dias_a_vencer_sem_periodo(self):
        self.assertIsNone(regras.dias_a_vencer(contrato_limpo(termos=[], data_fim=None), DIA))


class ValoresTest(unittest.TestCase):
    def test_soma_itens(self):
        self.assertEqual(regras.soma_itens(contrato_limpo()), Decimal("6000.00"))

    def test_soma_itens_mistura_posto_e_hora(self):
        c = contrato_limpo()
        c.itens = [
            ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=2,
                         valor_unitario=Decimal("3000.00"), funcao=Funcao(nome="Vigilante")),
            ItemContrato(tipo_cobranca="HORA", horas_mes=Decimal("160"),
                         valor_unitario=Decimal("12.50"), funcao=Funcao(nome="Técnico")),
        ]
        self.assertEqual(regras.soma_itens(c), Decimal("8000.00"))

    def test_item_sem_valor_unitario_conta_zero(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=2,
                                valor_unitario=None, funcao=Funcao(nome="Vigilante"))]
        self.assertEqual(regras.soma_itens(c), Decimal(0))

    def test_sem_itens_soma_zero(self):
        self.assertEqual(regras.soma_itens(contrato_limpo(itens=[])), Decimal(0))

    def test_valor_global_tem_precedencia_sobre_a_soma(self):
        c = contrato_limpo(valor_global_mensal=Decimal("9999.00"))
        self.assertEqual(regras.soma_itens(c), Decimal("6000.00"))
        self.assertEqual(regras.mensal(c), Decimal("9999.00"))

    def test_sem_valor_global_o_mensal_e_a_soma(self):
        self.assertEqual(regras.mensal(contrato_limpo()), Decimal("6000.00"))

    def test_valor_global_zero_nao_cai_para_a_soma(self):
        """Zero é valor informado, não ausência."""
        c = contrato_limpo(valor_global_mensal=Decimal("0.00"))
        self.assertEqual(regras.mensal(c), Decimal("0.00"))

    def test_anual_e_doze_vezes_o_mensal(self):
        self.assertEqual(regras.anual(contrato_limpo()), Decimal("72000.00"))

    def test_totais_somam_so_itens_de_posto(self):
        c = contrato_limpo()
        c.itens = [
            ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=4, funcao=Funcao(nome="A"),
                         valor_unitario=Decimal("1")),
            ItemContrato(tipo_cobranca="POSTO", postos=3, funcionarios=3, funcao=Funcao(nome="B"),
                         valor_unitario=Decimal("1")),
            ItemContrato(tipo_cobranca="HORA", horas_mes=Decimal("100"), funcao=Funcao(nome="C"),
                         valor_unitario=Decimal("1")),
        ]
        self.assertEqual(regras.totais(c), (5, 7))

    def test_resumo(self):
        r = regras.resumo(contrato_limpo(), DIA)
        self.assertEqual(r["situacao"], "VIGENTE")
        self.assertEqual(r["mensal"], Decimal("6000.00"))
        self.assertEqual(r["anual"], Decimal("72000.00"))
        self.assertEqual((r["postos"], r["funcionarios"]), (2, 2))
        self.assertIs(r["excepcional"], False)
        self.assertEqual(r["limite_legal"], date(2030, 12, 31))
        self.assertEqual(r["periodo_fim"], date(2027, 12, 31))


class ContratoLimpoTest(unittest.TestCase):
    def test_nenhuma_divergencia(self):
        divs = regras.calcular(contrato_limpo(), DIA)
        self.assertEqual(divs, [], f"divergências inesperadas: {textos(divs)}")

    def test_contagem(self):
        self.assertEqual(
            regras.contagem(regras.calcular(contrato_limpo(), DIA)),
            {"total": 0, "erros": 0, "avisos": 0},
        )


class DivergenciasContratanteTest(unittest.TestCase):
    def _um(self, c, trecho):
        divs = regras.calcular(c, DIA)
        achados = [d for d in divs if trecho in d.texto]
        self.assertEqual(len(achados), 1, f"esperava 1 com {trecho!r}, veio {textos(divs)}")
        return achados[0]

    def test_contratante_sem_uf_e_cidade(self):
        c = contrato_limpo()
        c.orgao.uf = None
        c.orgao.cidade = None
        d = self._um(c, "Contratante sem")
        self.assertEqual(d.nivel, "AVISO")
        self.assertIn("UF", d.texto)
        self.assertIn("cidade", d.texto)

    def test_sem_orgao_e_erro(self):
        c = contrato_limpo(orgao=None)
        d = self._um(c, "Contratante não informado")
        self.assertEqual(d.nivel, "ERRO")

    def test_cnpj_ausente(self):
        c = contrato_limpo()
        c.orgao.cliente.cnpj = None
        self.assertEqual(self._um(c, "CNPJ não informado").nivel, "AVISO")

    def test_cnpj_fora_do_formato(self):
        c = contrato_limpo()
        c.orgao.cliente.cnpj = "12345678000190"
        d = self._um(c, "CNPJ fora do formato")
        self.assertEqual(d.nivel, "AVISO")
        self.assertIn("12345678000190", d.texto)

    def test_nome_de_referencia_vazio(self):
        for valor in (None, ""):
            with self.subTest(valor=valor):
                c = contrato_limpo(contrato_analit=valor)
                self.assertEqual(self._um(c, "Nome de referência").nivel, "AVISO")


class DivergenciasPrazosTest(unittest.TestCase):
    def _buscar(self, c, trecho):
        return [d for d in regras.calcular(c, DIA) if trecho in d.texto]

    def test_sem_lei(self):
        d = self._buscar(contrato_limpo(lei=None), "Lei não informada")
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0].nivel, "ERRO")

    def test_sem_limite_de_vigencia(self):
        d = self._buscar(contrato_limpo(limite_vigencia=None), "Limite de vigência não informado")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_sem_periodo(self):
        c = contrato_limpo(termos=[], data_fim=None)
        d = self._buscar(c, "término da vigência atual não informado")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_limite_passa_do_maximo_da_lei(self):
        c = contrato_limpo(limite_vigencia=date(2032, 6, 1))
        d = self._buscar(c, "passa do máximo da lei")
        self.assertEqual(d[0].nivel, "ERRO")
        self.assertIn("14.133/21", d[0].texto)

    def test_prorrogacao_excepcional_sem_termo_registrado(self):
        c = contrato_limpo(limite_vigencia=date(2031, 6, 1))
        c.lei = Lei(codigo="8.666/93", nome="Lei 8.666", prazo_meses=60, excepcional_meses=12)
        d = self._buscar(c, "prorrogação excepcional")
        self.assertEqual(len(d), 1)
        self.assertEqual(d[0].nivel, "AVISO")

    def test_termo_excepcional_registrado_remove_o_aviso(self):
        c = contrato_limpo(limite_vigencia=date(2031, 6, 1))
        c.lei = Lei(codigo="8.666/93", nome="Lei 8.666", prazo_meses=60, excepcional_meses=12)
        c.termos = [
            TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO_EXCEPCIONAL",
                         vigencia_inicio=date(2026, 1, 1), vigencia_fim=date(2027, 12, 31)),
        ]
        self.assertEqual(self._buscar(c, "prorrogação excepcional"), [])

    def test_limite_menor_que_o_permitido(self):
        c = contrato_limpo(limite_vigencia=date(2029, 1, 1))
        d = self._buscar(c, "é menor que o prazo que a lei permite")
        self.assertEqual(d[0].nivel, "AVISO")

    def test_tolerancia_de_cinco_dias_nos_dois_sentidos(self):
        for limite in (date(2031, 1, 5), date(2030, 12, 26)):
            with self.subTest(limite=limite):
                c = contrato_limpo(limite_vigencia=limite)
                self.assertEqual(self._buscar(c, "maior que o prazo da lei"), [])
                self.assertEqual(self._buscar(c, "menor que o prazo"), [])

    def test_inicio_depois_do_termino(self):
        c = contrato_limpo()
        c.termos = [TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
                                 vigencia_inicio=date(2027, 1, 1), vigencia_fim=date(2026, 1, 1))]
        d = self._buscar(c, "é depois do término")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_termino_depois_do_limite_de_vigencia(self):
        c = contrato_limpo(limite_vigencia=date(2027, 1, 1))
        d = self._buscar(c, "é depois do limite de")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_vigencia_vencida(self):
        c = contrato_limpo()
        c.termos = [TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
                                 vigencia_inicio=date(2025, 1, 1), vigencia_fim=date(2026, 1, 31))]
        d = self._buscar(c, "Vigência venceu em")
        self.assertEqual(d[0].nivel, "AVISO")

    def test_vigencia_vencida_nao_avisa_se_encerrado(self):
        c = contrato_limpo(situacao_manual="ENCERRADO")
        c.termos = [TermoAditivo(sequencia=1, tipo="ADITIVO", objeto="PRORROGACAO",
                                 vigencia_inicio=date(2025, 1, 1), vigencia_fim=date(2026, 1, 31))]
        self.assertEqual(self._buscar(c, "Vigência venceu em"), [])


class DivergenciasItensTest(unittest.TestCase):
    def _buscar(self, c, trecho):
        return [d for d in regras.calcular(c, DIA) if trecho in d.texto]

    def test_contrato_sem_funcoes(self):
        d = self._buscar(contrato_limpo(itens=[]), "Contrato sem funções")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_funcao_sem_nome(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=1, funcionarios=1,
                                valor_unitario=Decimal("10"), funcao=None)]
        d = self._buscar(c, "função não informada")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_posto_sem_quantidade(self):
        for postos in (None, 0):
            with self.subTest(postos=postos):
                c = contrato_limpo()
                c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=postos, funcionarios=1,
                                        valor_unitario=Decimal("10"),
                                        funcao=Funcao(nome="Vigilante"))]
                d = self._buscar(c, "qtd postos vazia ou zero")
                self.assertEqual(d[0].nivel, "ERRO")

    def test_hora_sem_quantidade(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="HORA", horas_mes=None,
                                valor_unitario=Decimal("10"), funcao=Funcao(nome="Técnico"))]
        d = self._buscar(c, "quantidade de horas/mês vazia")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_menos_funcionarios_que_postos(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=4, funcionarios=2,
                                valor_unitario=Decimal("10"), funcao=Funcao(nome="Vigilante"))]
        d = self._buscar(c, "menos funcionários")
        self.assertEqual(d[0].nivel, "AVISO")

    def test_revezamento_com_um_funcionario_por_posto(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=2,
                                valor_unitario=Decimal("10"), funcao=Funcao(nome="Vigilante"),
                                jornada=Jornada(nome="12x36", revezamento=True))]
        d = self._buscar(c, "12x36 com 1 funcionário por posto")
        self.assertEqual(d[0].nivel, "AVISO")

    def test_revezamento_com_dois_por_posto_nao_avisa(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=4,
                                valor_unitario=Decimal("10"), funcao=Funcao(nome="Vigilante"),
                                jornada=Jornada(nome="12x36", revezamento=True))]
        self.assertEqual(self._buscar(c, "12x36 com 1 funcionário"), [])

    def test_item_sem_valor_unitario(self):
        c = contrato_limpo()
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=2,
                                valor_unitario=None, funcao=Funcao(nome="Vigilante"))]
        d = self._buscar(c, "sem valor unitário")
        self.assertEqual(d[0].nivel, "ERRO")

    def test_item_sem_valor_unitario_e_aviso_quando_ha_valor_global(self):
        c = contrato_limpo(valor_global_mensal=Decimal("5000.00"))
        c.itens = [ItemContrato(tipo_cobranca="POSTO", postos=2, funcionarios=2,
                                valor_unitario=None, funcao=Funcao(nome="Vigilante"))]
        self.assertEqual(self._buscar(c, ": sem valor unitário"), [])
        d = self._buscar(c, "Funções sem valor unitário")
        self.assertEqual(d[0].nivel, "AVISO")
        self.assertIn("R$ 5.000,00", d[0].texto)

    def test_soma_diferente_do_valor_global(self):
        c = contrato_limpo(valor_global_mensal=Decimal("7000.00"))
        d = self._buscar(c, "diferente do valor global")
        self.assertEqual(d[0].nivel, "ERRO")
        self.assertIn("R$ 6.000,00", d[0].texto)
        self.assertIn("R$ 1.000,00", d[0].texto)

    def test_tolerancia_de_cinco_centavos(self):
        c = contrato_limpo(valor_global_mensal=Decimal("6000.05"))
        self.assertEqual(self._buscar(c, "diferente do valor global"), [])
        c = contrato_limpo(valor_global_mensal=Decimal("6000.06"))
        self.assertEqual(len(self._buscar(c, "diferente do valor global")), 1)

    def test_valor_global_igual_a_soma_nao_divergencia(self):
        c = contrato_limpo(valor_global_mensal=Decimal("6000.00"))
        self.assertEqual(regras.calcular(c, DIA), [])


class DivergenciasCctTest(unittest.TestCase):
    def _buscar(self, c, trecho):
        return [d for d in regras.calcular(c, DIA) if trecho in d.texto]

    def test_sem_sindicato(self):
        c = contrato_limpo(sindicato=None)
        d = self._buscar(c, "Sindicato não informado")
        self.assertEqual(d[0].nivel, "AVISO")

    def test_sem_sindicato_nao_avisa_quando_nao_ha_cct(self):
        for status in ("SEM CCT", "NÃO REAJUSTA"):
            with self.subTest(status=status):
                c = contrato_limpo(sindicato=None)
                c.repactuacoes = [Repactuacao(ano_cct=DIA.year, status=status)]
                self.assertEqual(self._buscar(c, "Sindicato não informado"), [])

    def test_uma_repactuacao_com_cct_volta_a_cobrar_sindicato(self):
        c = contrato_limpo(sindicato=None)
        c.repactuacoes = [
            Repactuacao(ano_cct=DIA.year, status="SEM CCT"),
            Repactuacao(ano_cct=DIA.year - 1, status="CONCEDIDO"),
        ]
        self.assertEqual(len(self._buscar(c, "Sindicato não informado")), 1)

    def test_sindicato_sem_data_base(self):
        c = contrato_limpo(sindicato=Sindicato(nome="SEAC-PE", data_base=None))
        d = self._buscar(c, "sem data base")
        self.assertEqual(d[0].nivel, "AVISO")
        self.assertEqual(d[0].aba, "referencias")

    def test_sem_repactuacao_do_ano(self):
        c = contrato_limpo(repactuacoes=[Repactuacao(ano_cct=2020, status="CONCEDIDO")])
        d = self._buscar(c, f"repactuação da CCT {DIA.year}")
        self.assertEqual(d[0].nivel, "AVISO")
        self.assertEqual(d[0].aba, "repac")

    def test_sem_nenhuma_repactuacao(self):
        c = contrato_limpo(repactuacoes=[])
        self.assertEqual(len(self._buscar(c, "repactuação da CCT")), 1)
        # sem repactuações, o sindicato continua sendo cobrado se faltar
        c2 = contrato_limpo(repactuacoes=[], sindicato=None)
        self.assertEqual(len(self._buscar(c2, "Sindicato não informado")), 1)


class DivergenciasResponsavelTest(unittest.TestCase):
    def _buscar(self, c):
        return [d for d in regras.calcular(c, DIA) if "gestor/fiscal" in d.texto]

    def test_sem_contatos(self):
        c = contrato_limpo(contatos=[])
        self.assertEqual(self._buscar(c)[0].nivel, "AVISO")

    def test_contato_inativo_nao_conta(self):
        c = contrato_limpo(contatos=[ContatoContrato(nome="Maria", papel="GESTOR", ativo=False)])
        self.assertEqual(len(self._buscar(c)), 1)

    def test_papel_outro_nao_conta(self):
        c = contrato_limpo(contatos=[ContatoContrato(nome="Maria", papel="OUTRO", ativo=True)])
        self.assertEqual(len(self._buscar(c)), 1)

    def test_fiscal_conta(self):
        c = contrato_limpo(contatos=[ContatoContrato(nome="João", papel="FISCAL", ativo=True)])
        self.assertEqual(self._buscar(c), [])


class ConferidosENotasTest(unittest.TestCase):
    def test_aviso_conferido_desaparece(self):
        c = contrato_limpo(contatos=[])
        divs = regras.calcular(c, DIA)
        texto = next(d.texto for d in divs if "gestor/fiscal" in d.texto)
        restantes = regras.divergencias(c, DIA, conferidos={texto})
        self.assertNotIn(texto, textos(restantes))

    def test_erro_nao_pode_ser_conferido(self):
        c = contrato_limpo(itens=[])
        texto = next(d.texto for d in regras.calcular(c, DIA) if d.nivel == "ERRO")
        restantes = regras.divergencias(c, DIA, conferidos={texto})
        self.assertIn(texto, textos(restantes))

    def test_conferido_volta_quando_o_dado_muda(self):
        """O 'conferido' guarda o texto: outro valor gera outro texto."""
        c = contrato_limpo(valor_global_mensal=Decimal("7000.00"))
        texto_antigo = next(
            d.texto for d in regras.calcular(c, DIA) if "diferente do valor global" in d.texto
        )
        c.valor_global_mensal = Decimal("8000.00")
        restantes = regras.divergencias(c, DIA, conferidos={texto_antigo})
        self.assertTrue(any("diferente do valor global" in t for t in textos(restantes)))

    def test_avisos_ainda_validos(self):
        c = contrato_limpo(contatos=[])
        texto = next(d.texto for d in regras.calcular(c, DIA) if "gestor/fiscal" in d.texto)
        self.assertEqual(
            regras.avisos_ainda_validos(c, {texto, "um aviso que não existe mais"}, DIA),
            {texto},
        )

    def test_notas_da_carga_entram_como_aviso(self):
        c = contrato_limpo()
        c.notas = [
            NotaImportacaoContrato(nota_id=7, aba="geral", texto="Lei veio escrita como X",
                                   conferida=False),
            NotaImportacaoContrato(nota_id=8, aba="geral", texto="já conferida", conferida=True),
        ]
        divs = regras.divergencias(c, DIA)
        self.assertEqual(len(divs), 1)
        self.assertEqual(divs[0].nivel, "AVISO")
        self.assertEqual(divs[0].nota_id, 7)
        self.assertIn("Na carga inicial:", divs[0].texto)

    def test_nota_nao_e_filtrada_por_conferidos(self):
        """Nota tem id próprio; o 'conferido' por texto é só para AVISO calculado."""
        c = contrato_limpo()
        c.notas = [NotaImportacaoContrato(nota_id=7, aba="geral", texto="x", conferida=False)]
        divs = regras.divergencias(c, DIA, conferidos={"Na carga inicial: x"})
        self.assertEqual(len(divs), 1)


class DivergenciaFormatoTest(unittest.TestCase):
    def test_to_dict_traz_o_nome_da_aba(self):
        d = regras.Divergencia("ERRO", "texto", "itens")
        self.assertEqual(
            d.to_dict(),
            {"nivel": "ERRO", "texto": "texto", "aba": "itens",
             "aba_nome": "Funções", "nota_id": None},
        )

    def test_todas_as_abas_usadas_tem_nome(self):
        c = contrato_limpo(
            orgao=None, lei=None, limite_vigencia=None, itens=[], sindicato=None,
            repactuacoes=[], contatos=[], termos=[], data_fim=None,
        )
        for d in regras.calcular(c, DIA):
            with self.subTest(aba=d.aba):
                self.assertIn(d.aba, regras.ABAS)

    def test_contagem_separa_erro_e_aviso(self):
        c = contrato_limpo(itens=[], contatos=[])
        contagem = regras.contagem(regras.calcular(c, DIA))
        self.assertEqual(contagem["total"], contagem["erros"] + contagem["avisos"])
        self.assertGreater(contagem["erros"], 0)
        self.assertGreater(contagem["avisos"], 0)


if __name__ == "__main__":
    unittest.main()
