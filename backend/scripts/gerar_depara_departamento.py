"""Gera a planilha de-para `departamento` -> contrato, para conferência humana.

POR QUE EXISTE
--------------
`colaboradores.departamento` é a lotação de fato (6.964 de 6.967 preenchidos),
e na prática aponta para o contrato — mas é texto livre, digitado à mão. Não há
chave entre colaborador e contrato no banco: `alocacoes` e `postos_trabalho`
estão vazias. Enquanto não houver, este de-para é o único caminho para saber
quantas pessoas estão em cada contrato.

O script NÃO decide: ele prepara a decisão. Para cada departamento do banco,
identifica o contrato quando o texto permite, e quando não permite lista os
candidatos com o nome legível, para alguém da operação marcar qual é.

ENTRADAS
--------
- banco: `colaboradores.departamento` com a contagem (a verdade atual)
- temp_files/CARGA_INICIAL_contratos_retrato.json: os 93 contratos e 67 órgãos
- temp_files/depara_departamento_contrato.csv (opcional): a versão anterior.
  As 74 sugestões dela foram conferidas contra o retrato uma a uma — todas
  apontam para contrato existente — então são aproveitadas como ponto de
  partida, nunca descartadas por um palpite deste script.
- gestao-integrada-v1/contratos/listas/contrato_analit.csv (opcional): o nome
  de referência de cada contrato ("CPRH - 017/2024 - APOIO LABORAT."), que é o
  que torna a escolha possível para quem conhece a operação.

SAÍDA
-----
Um CSV com uma linha por departamento do banco e as colunas `CONTRATO_numero`
e `ORGAO_CONFIRMADO` vazias, para preenchimento. A segunda só é necessária
quando o número escolhido existe em mais de um órgão. `status` diz o que cada
linha exige:

    RESOLVIDO       contrato único identificado e sem sinal contraditório
    CONFERIR        um contrato identificado, MAS algo no texto o contradiz
                    (a UF citada é de outro estado, ou o número citado não
                    existe). A coluna `alerta` diz o quê. São poucos e são
                    justamente onde um erro passaria batido.
    ESCOLHER        N contratos possíveis: escolher um
    SEM_CANDIDATO   nada no texto permite identificar; precisa de quem sabe

Sobre `RESOLVIDO`: é sugestão conferível, não verdade. A coluna `origem` diz
de onde veio cada uma, para a revisão poder desconfiar do que convém.

Uso:
    python scripts/gerar_depara_departamento.py
    python scripts/gerar_depara_departamento.py --saida /caminho/outro.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from sqlalchemy import text  # noqa: E402

from core.db import SessionLocal  # noqa: E402

RETRATO = RAIZ / "temp_files" / "CARGA_INICIAL_contratos_retrato.json"
DEPARA_V1 = RAIZ / "temp_files" / "depara_departamento_contrato.csv"
ANALIT = (RAIZ / "temp_files" / "gestao-integrada-v1" / "contratos" / "listas"
          / "contrato_analit.csv")
SAIDA = RAIZ / "temp_files" / "depara_departamento_contrato_v2.csv"

# Siglas que NÃO aparecem no nome do órgão e por isso precisam ser traduzidas.
# As que aparecem (CPRH, IMA, JUCEPE, TCE/PE...) casam sozinhas.
SIGLAS = {
    "PREF": "PREFEITURA MUNICIPAL",
    "PCR": "PREFEITURA MUNICIPAL DO RECIFE",
    "PRC": "PREFEITURA MUNICIPAL DO RECIFE",
    "SEDUC": "SECRETARIA DE EDUCACAO",
    "SEDUC/PE": "SECRETARIA DE EDUCACAO DO ESTADO DE PERNAMBUCO",
    "SAD": "SECRETARIA DE ADMINISTRACAO",
    "SEAD": "SECRETARIA DE ADMINISTRACAO",
    "SDS": "SECRETARIA DE DEFESA SOCIAL",
    "SES": "SECRETARIA ESTADUAL DE SAUDE",
    "SESPE": "SECRETARIA DE ESPORTES",
    "ALEPE": "ASSEMBLEIA LEGISLATIVA DO ESTADO DE PERNAMBUCO",
    "ALECE": "ASSEMBLEIA LEGISLATIVA DO ESTADO DO CEARA",
    "UPE": "UNIVERSIDADE DE PERNAMBUCO",
    "PGE": "PROCURADORIA GERAL DO ESTADO",
    "MPPB": "MINISTERIO PUBLICO DA PARAIBA",
    "MPPE": "MINISTERIO PUBLICO DE PERNAMBUCO",
    "TJPE": "TRIBUNAL DE JUSTICA DE PERNAMBUCO",
    "IASSEPE": "INSTITUTO DE ATENCAO A SAUDE E BEM ESTAR DOS SERVIDORES",
    "IPSEN": "INSTITUTO DE PREVIDENCIA SOCIAL",
    "FUNAPE": "FUNDACAO DE APOSENTADORIAS E PENSOES",
    "FUNPDEC": "FUNDO ESTADUAL DE PROTECAO E DEFESA CIVIL",
    "PROCAPE": "PRONTO SOCORRO CARDIOLOGICO DE PERNAMBUCO",
    "PERPART": "PERNAMBUCO PARTICIPACOES E INVESTIMENTOS",
    "DASIS": "DIRETORIA DE APOIO ADMINISTRATIVO AO SISTEMA DE SAUDE",
    "DER": "DEPARTAMENTO DE ESTRADAS E RODAGENS",
    "METROFOR": "COMPANHIA CEARENSE DE TRANSPORTES METROPOLITANOS",
}

# Palavras que aparecem em quase todo nome de órgão: não distinguem nada, e
# pontuá-las faria 'ADMINISTRAÇÃO' casar com meia dúzia de órgãos.
VAZIAS = {
    "DE", "DO", "DA", "DOS", "DAS", "E", "A", "O", "EM", "NO", "NA",
    "ESTADO", "MUNICIPAL", "MUNICIPIO", "SECRETARIA", "FUNDO", "GERAL",
    "LOTE", "CT", "ADM", "ADMINISTRACAO", "PREDIAL", "MANUT", "MANUTENCAO",
    "SERV", "DIVERSOS", "APOIO",
}


def sem_acento(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto or "")
    return base.encode("ascii", "ignore").decode("ascii")


def normalizar(texto: str) -> str:
    """Maiúsculas, sem acento, só letras e números separados por espaço."""
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", sem_acento(texto).upper())).strip()


def expandir(texto: str) -> str:
    """Troca as siglas conhecidas pelo nome que aparece no cadastro de órgãos."""
    palavras = normalizar(texto).split()
    return " ".join(SIGLAS.get(p, p) for p in palavras)


def tokens_uteis(texto: str) -> set[str]:
    return {p for p in expandir(texto).split() if p not in VAZIAS and len(p) > 2}


# --- números de contrato ----------------------------------------------------

def candidatos_numero(texto: str) -> list[str]:
    """Números de contrato que o texto do departamento pode estar citando.

    A digitação varia muito, e cada formato abaixo saiu de um caso real:
        'ALEPE 077/2023'                -> 077/2023
        'PREF CONDE/PB - 0187/25-SDS'   -> 187/2025   (ano de 2 dígitos)
        'PCR SAUDE CHASQUIL 4801.4024/2024' -> 4801.4024/2024
        'PCR EDUCACAO 1401.40162024 ...'    -> 1401.4016/2024 (sem a barra)
        'ALECE 642025'                  -> 064/2025   (sem separador nenhum)
        'MONTEIRO PB 17201/26 - ...'    -> 17201/2026
    Devolve as formas possíveis; quem chama confere contra os contratos reais.
    """
    bruto = sem_acento(texto).upper()
    achados: list[str] = []

    def ano(valor: str) -> str:
        return valor if len(valor) == 4 else f"20{valor}"

    # prefixo.numero/ano  (formato da Prefeitura do Recife)
    for pre, num, an in re.findall(r"(\d{3,4})\s*\.\s*(\d{3,4})\s*/\s*(\d{2,4})", bruto):
        achados.append(f"{pre}.{num}/{ano(an)}")
    # prefixo.numeroano, sem a barra: 1401.40162024
    for pre, num, an in re.findall(r"(\d{3,4})\s*\.\s*(\d{4})(\d{4})\b", bruto):
        achados.append(f"{pre}.{num}/{an}")
    # prefixo.numero.ano
    for pre, num, an in re.findall(r"(\d{3,4})\s*\.\s*(\d{3,4})\s*\.\s*(\d{4})", bruto):
        achados.append(f"{pre}.{num}/{an}")
    # numero/ano, com ou sem zeros à esquerda
    for num, an in re.findall(r"(?<![\d.])(\d{1,5})\s*/\s*(\d{2,4})(?!\d)", bruto):
        a = ano(an)
        achados.append(f"{num}/{a}")
        achados.append(f"{int(num):03d}/{a}")
    # numero + ano colados, sem separador: 642025 -> 64/2025
    for bloco in re.findall(r"(?<![\d./])(\d{5,6})(?![\d./])", bruto):
        num, a = bloco[:-4], bloco[-4:]
        if a.startswith("20"):
            achados.append(f"{int(num):03d}/{a}")
            achados.append(f"{num}/{a}")
    # 'A42/2024': letra colada no número
    for num, an in re.findall(r"[A-Z](\d{2,4})\s*/\s*(\d{2,4})", bruto):
        achados.append(f"{int(num):03d}/{ano(an)}")

    vistos, saida = set(), []
    for n in achados:
        if n not in vistos:
            vistos.add(n)
            saida.append(n)
    return saida


# --- carga das entradas -----------------------------------------------------

def ler_retrato(caminho: Path) -> tuple[dict, dict, dict]:
    objetos = json.loads(caminho.read_text(encoding="utf-8"))["objetos"]
    orgaos = {o["pk"]: o["fields"] for o in objetos if o["model"] == "contratos.orgao"}
    # O contrato é identificado por `pk`; `fields` não repete o id. Os itens
    # referenciam esse pk em `contrato`.
    contratos = {o["pk"]: o["fields"] for o in objetos
                 if o["model"] == "contratos.contrato"}
    itens = [o["fields"] for o in objetos if o["model"] == "contratos.item"]

    previstos: dict = defaultdict(int)
    for item in itens:
        if (item.get("tipo") or item.get("tipo_cobranca")) == "POSTO":
            previstos[item["contrato"]] += item.get("funcionarios") or 0

    # A identidade do contrato é (órgão, número) — número sozinho repete.
    por_numero: dict = defaultdict(list)
    por_orgao: dict = defaultdict(list)
    for pk, c in contratos.items():
        c["_previstos"] = previstos.get(pk, 0)
        por_numero[c["numero"]].append(c)
        por_orgao[c["orgao"]].append(c)
    return orgaos, dict(por_numero), dict(por_orgao)


def ler_analit(caminho: Path) -> dict[tuple[str, str], str]:
    """Nome de referência de cada contrato, por (número, contratante).

    Chavear só pelo número atribuiria rótulo errado: 010/2024 é da JUCEPE e
    também do DER/PE, e a lista de escolha mostraria o nome do contrato do
    outro órgão — exatamente o erro que esta planilha existe para evitar.
    Dos 93 contratos, 77 casam; os 16 restantes caem no nome do órgão.
    """
    if not caminho.exists():
        return {}
    nomes: dict[tuple[str, str], str] = {}
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        for linha in csv.DictReader(arquivo, delimiter=";"):
            numero = (linha.get("NUMERO") or "").strip()
            contratante = normalizar(linha.get("CONTRATANTE") or "")
            rotulo = (linha.get("CONTRATO_ANALIT") or "").strip()
            if numero and rotulo:
                nomes.setdefault((numero, contratante), rotulo)
    return nomes


def ler_v1(caminho: Path) -> dict[str, dict]:
    if not caminho.exists():
        return {}
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        return {
            (l.get("departamento") or "").strip(): l
            for l in csv.DictReader(arquivo)
            if (l.get("departamento") or "").strip()
        }


def ler_departamentos() -> list[tuple[str, int]]:
    with SessionLocal() as sessao:
        return [
            (linha[0], linha[1])
            for linha in sessao.execute(text("""
                SELECT departamento, count(*)
                  FROM public.colaboradores
                 WHERE departamento IS NOT NULL AND btrim(departamento) <> ''
                 GROUP BY departamento
                 ORDER BY count(*) DESC, departamento
            """)).all()
        ]


# --- identificação ----------------------------------------------------------

@dataclass(frozen=True)
class Contexto:
    """Tudo o que a resolução precisa, montado uma vez."""

    orgaos: dict
    por_numero: dict
    por_orgao: dict
    analit: dict
    mapa: dict
    peso: dict
    ufs: set

    @classmethod
    def montar(cls, orgaos, por_numero, por_orgao, analit) -> "Contexto":
        mapa = tokens_por_orgao(orgaos)
        return cls(
            orgaos=orgaos, por_numero=por_numero, por_orgao=por_orgao,
            analit=analit, mapa=mapa, peso=pesos(mapa),
            ufs={(o.get("uf") or "").upper() for o in orgaos.values() if o.get("uf")},
        )


def tokens_por_orgao(orgaos: dict) -> dict[int, set[str]]:
    return {
        pk: tokens_uteis(o["nome"]) | tokens_uteis(o.get("cidade") or "")
        for pk, o in orgaos.items()
    }


def pesos(mapa: dict[int, set[str]]) -> dict[str, float]:
    """Peso de cada token: quanto mais raro entre os órgãos, mais vale.

    Sem isto, 'UPE ENFERMAGEM 003/2024' casava com a FACULDADE DE CIÊNCIAS
    MÉDICAS, porque a expansão de UPE deu dois tokens comuns (UNIVERSIDADE,
    PERNAMBUCO) contra o único token que importa (ENFERMAGEM, que aparece em
    um órgão só). Contar tokens trata os dois casos como iguais; pesar pela
    raridade não.
    """
    frequencia: dict[str, int] = defaultdict(int)
    for tokens in mapa.values():
        for token in tokens:
            frequencia[token] += 1
    return {token: 1.0 / n for token, n in frequencia.items()}


# Diferença de peso abaixo da qual dois órgãos são considerados empatados.
EMPATE = 0.05

# Evidência mínima para afirmar que o texto aponta para um órgão: equivale a um
# token presente em no máximo 5 órgãos. Abaixo disso a única coisa em comum é
# palavra genérica — 'SEDUC' sozinho casa com os 14 órgãos que têm EDUCAÇÃO no
# nome, e apresentar 26 contratos não é oferecer uma escolha.
PESO_MINIMO = 0.2

# Acima disto a lista deixa de ser decidível e a linha vai para SEM_CANDIDATO.
MAX_OPCOES = 8


def achar_orgaos(departamento: str, orgaos: dict, mapa: dict, peso: dict
                 ) -> tuple[list[int], float]:
    """(órgãos que o texto aponta, pontuação do melhor).

    Devolve TODOS os empatados no topo: um empate é informação para quem
    revisa, não algo a resolver por desempate arbitrário.
    """
    alvo = tokens_uteis(departamento)
    if not alvo:
        return [], 0.0
    melhor, achados = 0.0, []
    for pk, tokens in mapa.items():
        pontos = sum(peso.get(t, 0.0) for t in alvo & tokens)
        if pontos > melhor + EMPATE:
            melhor, achados = pontos, [pk]
        elif pontos > 0 and abs(pontos - melhor) <= EMPATE:
            achados.append(pk)
            melhor = max(melhor, pontos)
    if melhor < PESO_MINIMO:
        return [], melhor

    # UF citada no texto estreita os candidatos. Resolve 'MINISTERIO PUBLICO
    # DE PE', que empatava entre o MP da Paraíba e o de Pernambuco. Só estreita
    # quando sobra alguém: se nada casa, a divergência de UF é reportada depois.
    citadas = ufs_citadas(departamento, {(o.get("uf") or "").upper()
                                         for o in orgaos.values() if o.get("uf")})
    if citadas:
        filtrados = [pk for pk in achados
                     if (orgaos[pk].get("uf") or "").upper() in citadas]
        if filtrados:
            achados = filtrados
    return achados, melhor


def ufs_citadas(texto: str, validas: set[str]) -> set[str]:
    """UFs que o texto menciona ('SES/PE', 'MONTEIRO PB', 'SEDUC SP').

    Só as UFs que realmente aparecem no cadastro de órgãos, porque siglas de
    duas letras são ambíguas fora desse conjunto ('AL' é Alagoas e também
    Assembleia Legislativa).
    """
    return {t for t in normalizar(texto).split() if t in validas}


def rotular(contrato: dict, orgaos: dict, analit: dict) -> str:
    orgao = orgaos[contrato["orgao"]]["nome"]
    numero = contrato["numero"]
    nome = analit.get((numero, normalizar(orgao))) or orgao
    return f"{numero} = {nome} ({contrato['_previstos']} prev.)"


def resolver(departamento: str, ctx: "Contexto", v1: dict) -> dict:
    """Decide o status de um departamento e monta as opções para a revisão."""
    anterior = v1.get(departamento) or {}
    sugestao_v1 = (anterior.get("sugestao_contrato_numero") or "").strip()
    orgao_v1 = (anterior.get("sugestao_orgao") or "").strip()

    citados = candidatos_numero(departamento)
    existentes = [n for n in citados if n in ctx.por_numero]
    # Número digitado que não corresponde a contrato nenhum: quase sempre erro
    # de digitação ('064/2041' por '064/2026'). Não invalida a resolução por
    # outro caminho, mas quem revisa precisa saber.
    alerta_numero = ""
    if citados and not existentes:
        alerta_numero = (f"o texto cita {', '.join(citados[:2])}, que não é "
                         "contrato de nenhum órgão")

    pistas, forca = achar_orgaos(departamento, ctx.orgaos, ctx.mapa, ctx.peso)

    # 1. Número citado no próprio texto, conferido contra os contratos reais.
    for numero in existentes:
        achados = ctx.por_numero[numero]
        if len(achados) == 1:
            return _linha("RESOLVIDO", achados[0], ctx, "número no texto",
                          departamento, alerta_numero)
        filtrados = [c for c in achados if c["orgao"] in set(pistas)]
        if len(filtrados) == 1:
            return _linha("RESOLVIDO", filtrados[0], ctx,
                          "número no texto + órgão", departamento, alerta_numero)
        return _opcoes(achados, ctx, f"número {numero} em {len(achados)} contratos",
                       alerta_numero)

    # 2. A sugestão da versão anterior, já conferida contra o retrato.
    if sugestao_v1:
        achados = ctx.por_numero.get(sugestao_v1, [])
        if len(achados) == 1:
            return _linha("RESOLVIDO", achados[0], ctx, "de-para anterior",
                          departamento, alerta_numero)
        filtrados = [c for c in achados
                     if normalizar(ctx.orgaos[c["orgao"]]["nome"]) == normalizar(orgao_v1)]
        if len(filtrados) == 1:
            return _linha("RESOLVIDO", filtrados[0], ctx,
                          "de-para anterior + órgão", departamento, alerta_numero)
        if achados:
            return _opcoes(achados, ctx, "de-para anterior, número repetido",
                           alerta_numero)

    # 3. Órgão identificado pelo texto.
    if pistas:
        contratos = [c for pk in pistas for c in ctx.por_orgao.get(pk, [])]
        if len(contratos) == 1:
            return _linha("RESOLVIDO", contratos[0], ctx,
                          "órgão com um único contrato", departamento, alerta_numero)
        if contratos:
            quantos = len(pistas)
            return _opcoes(contratos, ctx,
                           f"{len(contratos)} contratos de "
                           f"{quantos} órgão{'s' if quantos > 1 else ''}",
                           alerta_numero)

    return {
        "status": "SEM_CANDIDATO",
        "orgao_identificado": "",
        "contrato_sugerido": "",
        "qtd_opcoes": 0,
        "opcoes": "",
        "funcionarios_previstos": "",
        "origem": "nada no texto identifica órgão ou contrato",
        "alerta": alerta_numero,
    }


def _linha(status: str, contrato: dict, ctx: "Contexto", origem: str,
           departamento: str, alerta: str) -> dict:
    """Uma linha com um contrato sugerido, rebaixada a CONFERIR se algo destoa."""
    orgao = ctx.orgaos[contrato["orgao"]]
    avisos = [a for a in (alerta,) if a]

    # UF citada no texto contra a UF do órgão. Foi o que pegou
    # 'SEDUC SP 010/2023', que resolvia para uma prefeitura de Pernambuco só
    # porque o número 010/2023 é único.
    citadas = ufs_citadas(departamento, ctx.ufs)
    if citadas and (orgao.get("uf") or "").upper() not in citadas:
        avisos.append(f"o texto cita {'/'.join(sorted(citadas))} e o órgão é "
                      f"de {orgao.get('uf') or '?'}")

    return {
        "status": "CONFERIR" if avisos else status,
        "orgao_identificado": orgao["nome"],
        "contrato_sugerido": contrato["numero"],
        "qtd_opcoes": 1,
        "opcoes": rotular(contrato, ctx.orgaos, ctx.analit),
        "funcionarios_previstos": contrato["_previstos"],
        "origem": origem,
        "alerta": "; ".join(avisos),
    }


def _opcoes(contratos: list, ctx: "Contexto", origem: str, alerta: str) -> dict:
    if len(contratos) > MAX_OPCOES:
        return {
            "status": "SEM_CANDIDATO",
            "orgao_identificado": "",
            "contrato_sugerido": "",
            "qtd_opcoes": len(contratos),
            "opcoes": "",
            "funcionarios_previstos": "",
            "origem": f"{origem} — lista grande demais para decidir",
            "alerta": alerta,
        }
    nomes = sorted({ctx.orgaos[c["orgao"]]["nome"] for c in contratos})
    ordenados = sorted(contratos, key=lambda c: (-c["_previstos"], c["numero"]))
    return {
        "status": "ESCOLHER",
        "orgao_identificado": " | ".join(nomes),
        "contrato_sugerido": "",
        "qtd_opcoes": len(contratos),
        "opcoes": " | ".join(rotular(c, ctx.orgaos, ctx.analit) for c in ordenados),
        "funcionarios_previstos": sum(c["_previstos"] for c in contratos),
        "origem": origem,
        "alerta": alerta,
    }


def divergencias_de_texto(departamentos: list[tuple[str, int]],
                          v1: dict) -> dict[str, str]:
    """Departamento do banco que casaria com o de-para se o texto fosse igual.

    Vale mais corrigir o cadastro do colaborador do que acrescentar linha ao
    de-para: 'ALECE 642025' são 200 pessoas presas a um separador faltando.
    """
    por_normal: dict[str, str] = {}
    for chave, linha in v1.items():
        if (linha.get("sugestao_contrato_numero") or "").strip():
            por_normal.setdefault(normalizar(chave), chave)
    saida = {}
    for nome, _ in departamentos:
        if nome in v1:
            continue
        equivalente = por_normal.get(normalizar(nome))
        if equivalente:
            saida[nome] = equivalente
    return saida


def conferir_headcount(linhas: list[dict]) -> None:
    """Marca os casamentos em que há mais gente do que o contrato comporta.

    Um contrato que prevê 2 funcionários e recebe 7 pessoas é quase certamente
    casamento errado. Já FALTAR gente não diz nada enquanto o de-para está
    incompleto: 088/2025 prevê 1212 e só 42 pessoas chegaram nele porque as
    outras estão em 'SEDUC CARUARU', que ainda espera decisão. Por isso só a
    sobra é reportada.

    Soma por (número, órgão), não por número: 003/2024 é da Faculdade de
    Ciências Médicas E da Faculdade de Enfermagem, e somar os dois inventaria
    uma divergência inexistente.

    Previsto 0 não é avaliado — é dado que falta no contrato (item sem
    funcionários), não divergência de lotação.
    """
    pessoas: dict[tuple[str, str], int] = defaultdict(int)
    previstos: dict[tuple[str, str], int] = {}
    for linha in linhas:
        if not linha["contrato_sugerido"]:
            continue
        chave = (linha["contrato_sugerido"], linha["orgao_identificado"])
        pessoas[chave] += linha["colaboradores"]
        previstos[chave] = int(linha["funcionarios_previstos"] or 0)

    for linha in linhas:
        if not linha["contrato_sugerido"]:
            continue
        chave = (linha["contrato_sugerido"], linha["orgao_identificado"])
        previsto = previstos.get(chave) or 0
        total = pessoas[chave]
        # Três vezes o previsto E ao menos 3 pessoas de sobra: o fator sozinho
        # dispararia em contrato de 1 posto, onde a diferença não significa nada.
        if previsto > 0 and total > previsto * 3 and total - previsto >= 3:
            aviso = (f"{total} pessoa(s) apontam para este contrato, que prevê "
                     f"{previsto}")
            linha["alerta"] = f"{linha['alerta']}; {aviso}" if linha["alerta"] else aviso
            linha["status"] = "CONFERIR"


COLUNAS = [
    "departamento", "colaboradores", "status", "alerta", "orgao_identificado",
    "contrato_sugerido", "qtd_opcoes", "opcoes", "funcionarios_previstos",
    "origem", "texto_equivalente_no_depara_anterior",
    # Preenchidas por quem revisa. ORGAO_CONFIRMADO só é necessária quando o
    # número escolhido existe em mais de um órgão: 8 números se repetem entre
    # os 93 contratos, e hoje isso afeta uma única linha pendente
    # ('SEDUC SP 022/2024 LOTE9'). Sem ela, a carga recusaria a decisão por
    # não saber qual dos dois contratos foi escolhido.
    "CONTRATO_numero", "ORGAO_CONFIRMADO", "OBSERVACAO",
]


def main() -> int:
    analisador = argparse.ArgumentParser(description=__doc__)
    analisador.add_argument("--saida", type=Path, default=SAIDA)
    analisador.add_argument("--retrato", type=Path, default=RETRATO)
    argumentos = analisador.parse_args()

    if not argumentos.retrato.exists():
        print(f"Retrato não encontrado: {argumentos.retrato}", file=sys.stderr)
        return 1

    orgaos, por_numero, por_orgao = ler_retrato(argumentos.retrato)
    contexto = Contexto.montar(orgaos, por_numero, por_orgao, ler_analit(ANALIT))
    v1 = ler_v1(DEPARA_V1)
    departamentos = ler_departamentos()
    # O de-para anterior foi chaveado pela planilha, não pelo banco. Quando o
    # texto do banco só difere na pontuação, aproveita-se a linha equivalente.
    divergentes = divergencias_de_texto(departamentos, v1)

    linhas = []
    for nome, quantos in departamentos:
        dados = resolver(divergentes.get(nome, nome), contexto, v1)
        linhas.append({
            "departamento": nome,
            "colaboradores": quantos,
            **dados,
            "texto_equivalente_no_depara_anterior": divergentes.get(nome, ""),
            "CONTRATO_numero": "",
            "ORGAO_CONFIRMADO": "",
            "OBSERVACAO": "",
        })

    conferir_headcount(linhas)

    ordem = {"RESOLVIDO": 0, "CONFERIR": 1, "ESCOLHER": 2, "SEM_CANDIDATO": 3}
    linhas.sort(key=lambda l: (ordem[l["status"]], -l["colaboradores"]))

    argumentos.saida.parent.mkdir(parents=True, exist_ok=True)
    with argumentos.saida.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.DictWriter(arquivo, fieldnames=COLUNAS)
        escritor.writeheader()
        escritor.writerows(linhas)

    total = sum(l["colaboradores"] for l in linhas)
    print(f"{argumentos.saida}\n")
    print(f"{len(linhas)} departamentos, {total} colaboradores\n")
    for status in ordem:
        grupo = [l for l in linhas if l["status"] == status]
        if not grupo:
            continue
        pessoas = sum(l["colaboradores"] for l in grupo)
        print(f"  {status:17} {len(grupo):4} dep  {pessoas:5} colab  "
              f"({100 * pessoas / total:.0f}%)")
    decidir = [l for l in linhas if l["status"] in ("ESCOLHER", "CONFERIR")]
    print(f"\nLinhas que exigem uma pessoa: {len(decidir)} "
          f"({sum(l['colaboradores'] for l in decidir)} colaboradores)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
