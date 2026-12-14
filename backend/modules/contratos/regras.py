"""Regras de negócio de contratos: situação, limites, valores e divergências.

Tradução das regras do sistema GESTÃO INTEGRADA
(`temp_files/gestao-integrada-v1/contratos/regras.py`) para os models desta API.

Duas características essenciais, preservadas da origem:

1. **Nada aqui é gravado.** Situação, valor mensal, totais e divergências são
   calculados a cada leitura, a partir dos dados atuais. Quando a equipe
   corrige o contrato, a divergência desaparece sozinha — não há flag para
   limpar nem job para rodar.
2. **Funções puras.** Nenhuma função abre sessão de banco. Elas recebem o
   contrato já carregado (com `itens`, `termos`, `repactuacoes`, `contatos`,
   `orgao`, `lei`, `sindicato`) e devolvem valores. É o que as torna
   testáveis sem banco.

Diferença estrutural em relação à origem: lá o contrato guarda
`periodo_inicio`/`periodo_fim` (o período do aditivo vigente) como colunas.
Aqui essas colunas não existem — a vigência atual vem do último termo aditivo.
`periodo_atual()` aplica a mesma regra da view `vw_contratos_vigencia`.
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

# A planilha de origem alterna "início + N meses" e "início + N meses − 1 dia".
# Toda comparação de prazo usa esta folga, senão metade dos contratos acusaria
# divergência por um dia de diferença.
TOLERANCIA_DIAS = 5

# Diferença de centavos entre o valor global e a soma dos itens que não é erro.
TOLERANCIA_VALOR = Decimal("0.05")

CNPJ_RE = re.compile(r"^\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}$")

# Status de repactuação em que não se espera CCT. Se TODAS as repactuações do
# contrato estão num destes, não se cobra o sindicato.
STATUS_SEM_CCT = ("SEM CCT", "NÃO REAJUSTA")

# Papéis de contato que satisfazem a exigência de responsável pelo contrato.
PAPEIS_RESPONSAVEL = ("GESTOR", "FISCAL")

# Abas do cadastro, para a divergência dizer onde corrigir.
ABAS = {
    "geral": "Geral",
    "vigencia": "Vigência",
    "itens": "Funções",
    "repac": "Repactuações",
    "referencias": "Tabelas de referência",
}


def hoje() -> date:
    return date.today()


def soma_meses(d: date, meses: int) -> date:
    """Soma meses limitando o dia ao último do mês de destino.

    31/01 + 1 mês = 28/02 (ou 29/02 em ano bissexto), não data inválida.
    """
    total = d.month - 1 + meses
    ano, mes = d.year + total // 12, total % 12 + 1
    return date(ano, mes, min(d.day, calendar.monthrange(ano, mes)[1]))


# --- vigência ---------------------------------------------------------------

def _termos(c) -> list:
    return list(c.termos or [])


def termo_vigente(c):
    """O termo que define a vigência atual, ou None se o contrato não tem termos.

    Mesma ordenação da view `vw_contratos_vigencia`: maior `vigencia_fim` e,
    em empate, maior `sequencia`.
    """
    termos = [t for t in _termos(c) if t.vigencia_fim is not None]
    if not termos:
        return None
    return max(termos, key=lambda t: (t.vigencia_fim, t.sequencia or 0))


def periodo_atual(c) -> tuple[date | None, date | None]:
    """(início, fim) da vigência atual: do último termo, ou a original."""
    termo = termo_vigente(c)
    if termo is not None:
        return termo.vigencia_inicio, termo.vigencia_fim
    return c.data_inicio, c.data_fim


def limite_legal_de(data_inicio: date | None, prazo_meses: int | None) -> date | None:
    """A fórmula do teto legal: início + prazo − 1 dia.

    Separada de `limite_legal()` para quem já tem os dois valores em mão e não
    tem o contrato montado — é o caso de quem está gravando uma edição que
    troca a lei ou a data de início na mesma chamada. Uma fórmula, dois
    chamadores.
    """
    if data_inicio and prazo_meses:
        return soma_meses(data_inicio, prazo_meses) - timedelta(days=1)
    return None


def limite_legal(c) -> date | None:
    """Teto de prorrogação pelo prazo comum da lei: início + prazo − 1 dia."""
    return limite_legal_de(
        c.data_inicio, c.lei.prazo_meses if c.lei else None
    )


def limite_maximo(c) -> date | None:
    """Teto da lei somada à prorrogação excepcional que ela própria permite."""
    limite = limite_legal(c)
    if limite and c.lei and c.lei.excepcional_meses:
        return soma_meses(limite, c.lei.excepcional_meses)
    return limite


def excepcional(c) -> bool:
    """True quando o limite gravado passa do prazo comum da lei."""
    limite = limite_legal(c)
    return bool(
        limite
        and c.limite_vigencia
        and (c.limite_vigencia - limite).days > TOLERANCIA_DIAS
    )


def situacao_de(situacao_manual: str | None, fim: date | None, dia: date) -> str:
    """A regra de situação a partir dos valores, sem precisar do contrato.

    Existe para a listagem poder calcular a situação a partir das views, sem
    carregar os termos de todos os contratos só para descobrir o fim do
    período. `situacao()` passa a ser esta mesma regra aplicada ao objeto, de
    modo que há uma implementação só.
    """
    if situacao_manual == "ENCERRADO" or (fim and dia > fim):
        return "ENCERRADO"
    return situacao_manual or "VIGENTE"


def situacao(c, dia: date | None = None) -> str:
    """ENCERRADO / VIGENTE / a marcação manual de renovação.

    `situacao_manual = ENCERRADO` vence a data: é como se registra o contrato
    que terminou antes do fim do período (rescisão).
    """
    _, fim = periodo_atual(c)
    return situacao_de(c.situacao_manual, fim, dia or hoje())


def dias_a_vencer(c, dia: date | None = None) -> int | None:
    _, fim = periodo_atual(c)
    return (fim - (dia or hoje())).days if fim else None


# --- valores ----------------------------------------------------------------

def _itens(c) -> list:
    return list(c.itens or [])


def soma_itens(c) -> Decimal:
    """Soma do valor mensal dos itens. Item sem valor unitário conta zero."""
    return sum((i.valor_mensal or Decimal(0) for i in _itens(c)), Decimal(0))


def mensal(c) -> Decimal:
    """Valor mensal do contrato.

    `valor_global_mensal` tem precedência: é o valor contratado quando ele NÃO
    é a soma das funções. Vazio, o valor é a soma dos itens.
    """
    if c.valor_global_mensal is not None:
        return c.valor_global_mensal
    return soma_itens(c)


def anual(c) -> Decimal:
    return mensal(c) * 12


def totais(c) -> tuple[int, int]:
    """(postos, funcionários). Só itens do tipo POSTO têm essas quantidades."""
    postos_itens = [i for i in _itens(c) if i.tipo_cobranca == "POSTO"]
    return (
        sum(i.postos or 0 for i in postos_itens),
        sum(i.funcionarios or 0 for i in postos_itens),
    )


def resumo(c, dia: date | None = None) -> dict:
    """Tudo o que a listagem e o faturamento precisam, num cálculo só."""
    postos, funcionarios = totais(c)
    valor = mensal(c)
    inicio, fim = periodo_atual(c)
    return {
        "situacao": situacao(c, dia),
        "dias": dias_a_vencer(c, dia),
        "mensal": valor,
        "anual": valor * 12,
        "postos": postos,
        "funcionarios": funcionarios,
        "excepcional": excepcional(c),
        "limite_legal": limite_legal(c),
        "limite_maximo": limite_maximo(c),
        "soma_itens": soma_itens(c),
        "periodo_inicio": inicio,
        "periodo_fim": fim,
    }


# --- divergências -----------------------------------------------------------

@dataclass(frozen=True)
class Divergencia:
    """ERRO afeta valores ou prazos. AVISO é conferir."""

    nivel: str
    texto: str
    aba: str
    nota_id: int | None = None

    def to_dict(self) -> dict:
        return {
            "nivel": self.nivel,
            "texto": self.texto,
            "aba": self.aba,
            "aba_nome": ABAS.get(self.aba, self.aba),
            "nota_id": self.nota_id,
        }


# Prefixo que a carga inicial grava nas notas: "Linha 256: ", "Linhas 219-220: ".
_LINHA_DA_PLANILHA = re.compile(r"^Linhas? \d+(?:[–-]\d+)?:\s*")


def sem_referencia_a_planilha(texto: str) -> str:
    """Tira da nota a referência à linha da planilha.

    A planilha foi só a origem da montagem; citá-la na tela não ajuda quem vai
    corrigir o contrato — a decisão é do sistema de origem
    (`contratos/regras.py::texto_da_nota`). O texto INTEIRO continua gravado no
    banco, como rastro de onde o aviso nasceu; isto é só apresentação.

    7 das 18 notas da carga têm esse prefixo.
    """
    limpo = _LINHA_DA_PLANILHA.sub("", texto or "")
    return limpo[:1].upper() + limpo[1:]


def _data(valor) -> str:
    return valor.strftime("%d/%m/%Y") if valor else "—"


def _brl(valor) -> str:
    return "R$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _cnpj_do_contratante(c) -> str | None:
    """O CNPJ vive em `clientes`: contrato -> orgao -> cliente."""
    orgao = getattr(c, "orgao", None)
    cliente = getattr(orgao, "cliente", None) if orgao is not None else None
    return getattr(cliente, "cnpj", None) if cliente is not None else None


def divergencias(c, dia: date | None = None, conferidos=None) -> list[Divergencia]:
    """Divergências que devem aparecer para este contrato.

    `conferidos` é o conjunto de TEXTOS de AVISO que alguém deu por conferidos.
    Guardar o texto (e não um id de regra) é de propósito: se o dado mudar, o
    texto muda e o aviso volta a aparecer. ERRO nunca se dá por conferido.

    A tabela que persiste esses textos entra na migration 007; até lá o
    chamador passa `None` e nada é filtrado.
    """
    conferidos = conferidos or frozenset()
    saida = [
        d
        for d in calcular(c, dia)
        if not (d.nivel == "AVISO" and d.nota_id is None and d.texto in conferidos)
    ]
    for nota in getattr(c, "notas", None) or []:
        if not nota.conferida:
            saida.append(Divergencia(
                "AVISO",
                f"Na carga inicial: {sem_referencia_a_planilha(nota.texto)}",
                nota.aba,
                nota.nota_id,
            ))
    return saida


def avisos_ainda_validos(c, conferidos, dia: date | None = None) -> set[str]:
    """Dos textos conferidos, os que o cálculo ainda produziria.

    Serve para limpar registros de 'conferido' que perderam sentido porque o
    dado mudou.
    """
    atuais = {d.texto for d in calcular(c, dia) if d.nivel == "AVISO"}
    return {t for t in (conferidos or ()) if t in atuais}


def calcular(c, dia: date | None = None) -> list[Divergencia]:
    """As 27 regras calculadas, na ordem em que aparecem no cadastro."""
    dia = dia or hoje()
    saida: list[Divergencia] = []

    def erro(texto, aba):
        saida.append(Divergencia("ERRO", texto, aba))

    def aviso(texto, aba):
        saida.append(Divergencia("AVISO", texto, aba))

    _contratante(c, erro, aviso)
    _prazos(c, dia, erro, aviso)
    _itens_e_valores(c, erro, aviso)
    _cct(c, dia, erro, aviso)
    _responsavel(c, aviso)
    return saida


def _contratante(c, erro, aviso) -> None:
    orgao = getattr(c, "orgao", None)
    if orgao is None:
        erro("Contratante não informado.", "geral")
    else:
        # esfera/uf/cidade são NOT NULL no banco: a checagem é defensiva, para
        # o caso de a restrição ser relaxada ou o objeto vir incompleto.
        faltando = [
            nome
            for nome, valor in (
                ("âmbito", orgao.esfera),
                ("UF", orgao.uf),
                ("cidade", orgao.cidade),
            )
            if not valor
        ]
        if faltando:
            aviso("Contratante sem " + ", ".join(faltando) + ".", "geral")

    cnpj = _cnpj_do_contratante(c)
    if not cnpj:
        aviso("CNPJ não informado.", "geral")
    elif not CNPJ_RE.match(cnpj):
        aviso(f'CNPJ fora do formato 00.000.000/0000-00: "{cnpj}".', "geral")

    if not c.contrato_analit:
        aviso("Nome de referência não preenchido.", "geral")


def _prazos(c, dia, erro, aviso) -> None:
    if not c.lei:
        erro("Lei não informada — não dá para conferir o limite de vigência.", "geral")
    if not c.data_inicio:
        erro("Data de início do contrato não informada.", "vigencia")
    if not c.limite_vigencia:
        erro("Limite de vigência não informado.", "vigencia")

    inicio, fim = periodo_atual(c)
    if not inicio or not fim:
        erro("Início / término da vigência atual não informado.", "vigencia")

    limite, maximo = limite_legal(c), limite_maximo(c)
    if limite and c.limite_vigencia:
        diferenca = (c.limite_vigencia - limite).days
        if maximo and (c.limite_vigencia - maximo).days > TOLERANCIA_DIAS:
            erro(
                f"Limite de vigência {_data(c.limite_vigencia)} passa do máximo da lei "
                f"{c.lei.codigo} ({_data(maximo)}, já contando prorrogação excepcional).",
                "vigencia",
            )
        elif diferenca > TOLERANCIA_DIAS:
            # O que autoriza é o OBJETO do termo, não o instrumento: desde a
            # 008 `tipo` é ADITIVO/APOSTILAMENTO e `objeto` é para que serve.
            tem_termo = any(
                t.objeto == "PRORROGACAO_EXCEPCIONAL" for t in _termos(c)
            )
            if not tem_termo:
                aviso(
                    f"Limite {_data(c.limite_vigencia)} é maior que o prazo da lei "
                    f"({_data(limite)}): prorrogação excepcional — registrar o termo "
                    "que a autorizou.",
                    "vigencia",
                )
        elif diferenca < -TOLERANCIA_DIAS:
            aviso(
                f"Limite {_data(c.limite_vigencia)} é menor que o prazo que a lei "
                f"permite ({_data(limite)}). Conferir.",
                "vigencia",
            )

    if inicio and fim and inicio > fim:
        erro("Início da vigência atual é depois do término.", "vigencia")
    if fim and c.limite_vigencia and (fim - c.limite_vigencia).days > TOLERANCIA_DIAS:
        erro(
            f"Término da vigência atual ({_data(fim)}) é depois do limite de "
            f"vigência ({_data(c.limite_vigencia)}).",
            "vigencia",
        )
    if fim and fim < dia and c.situacao_manual != "ENCERRADO":
        aviso(
            f"Vigência venceu em {_data(fim)}: registrar a prorrogação ou confirmar "
            "o encerramento.",
            "vigencia",
        )


def _itens_e_valores(c, erro, aviso) -> None:
    itens = _itens(c)
    if not itens:
        erro("Contrato sem funções.", "itens")

    for posicao, item in enumerate(itens, 1):
        nome_funcao = getattr(item.funcao, "nome", None) if item.funcao else None
        rotulo = f"Função {posicao} ({nome_funcao or 'sem nome'})"
        if not nome_funcao:
            erro(f"Função {posicao}: função não informada.", "itens")
        if item.tipo_cobranca == "POSTO":
            if not item.postos:
                erro(f"{rotulo}: qtd postos vazia ou zero.", "itens")
            elif item.funcionarios is not None and item.funcionarios < item.postos:
                aviso(
                    f"{rotulo}: menos funcionários ({item.funcionarios}) que postos "
                    f"({item.postos}).",
                    "itens",
                )
            elif (
                item.jornada is not None
                and item.jornada.revezamento
                and item.funcionarios == item.postos
            ):
                aviso(
                    f"{rotulo}: jornada 12x36 com 1 funcionário por posto "
                    "(normalmente são 2). Conferir.",
                    "itens",
                )
        elif not item.horas_mes:
            erro(f"{rotulo}: quantidade de horas/mês vazia.", "itens")

        if item.valor_unitario is None and c.valor_global_mensal is None:
            erro(f"{rotulo}: sem valor unitário.", "itens")

    soma = soma_itens(c)
    if c.valor_global_mensal is not None:
        if soma == 0:
            aviso(
                "Funções sem valor unitário: o faturamento usa o valor global "
                f"informado ({_brl(c.valor_global_mensal)}/mês) e a composição por "
                "função não aparece.",
                "itens",
            )
        elif abs(c.valor_global_mensal - soma) > TOLERANCIA_VALOR:
            erro(
                f"Soma das funções ({_brl(soma)}) diferente do valor global informado "
                f"({_brl(c.valor_global_mensal)}). Diferença: "
                f"{_brl(c.valor_global_mensal - soma)}/mês.",
                "itens",
            )


def _cct(c, dia, erro, aviso) -> None:
    repactuacoes = list(c.repactuacoes or [])
    sem_cct = bool(repactuacoes) and all(
        r.status in STATUS_SEM_CCT for r in repactuacoes
    )

    if not c.sindicato and not sem_cct:
        aviso("Sindicato não informado.", "geral")
    elif c.sindicato and not c.sindicato.data_base:
        aviso(
            f"Sindicato {c.sindicato.nome} sem data base no cadastro de sindicatos.",
            "referencias",
        )

    if not any(r.ano_cct == dia.year for r in repactuacoes):
        aviso(f"Sem registro de repactuação da CCT {dia.year}.", "repac")


def _responsavel(c, aviso) -> None:
    tem = any(
        k.ativo and k.papel in PAPEIS_RESPONSAVEL for k in (c.contatos or [])
    )
    if not tem:
        aviso("Sem gestor/fiscal do contrato cadastrado.", "geral")


def contagem(divs) -> dict:
    """Quantos ERRO e AVISO numa lista de divergências."""
    return {
        "total": len(divs),
        "erros": sum(1 for d in divs if d.nivel == "ERRO"),
        "avisos": sum(1 for d in divs if d.nivel == "AVISO"),
    }
