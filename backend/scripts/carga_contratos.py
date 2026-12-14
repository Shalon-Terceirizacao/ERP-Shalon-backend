"""Carga inicial de contratos a partir do retrato JSON da planilha.

Lê temp_files/CARGA_INICIAL_contratos_retrato.json e popula, em uma única
transação: leis, sindicatos, clientes (os que faltam), orgaos, contratos,
termos_aditivos, repactuacoes, contatos_contrato, notas_importacao_contrato,
funcoes, complementos_funcao, jornadas, itens_contrato, eventos_contrato e
avisos_conferidos_contrato.

Pré-requisito: migrations 003_contratos_remodelagem.sql e
005_contratos_itens_eventos.sql aplicadas.

Uso:
    python scripts/carga_contratos.py --dry-run
    python scripts/carga_contratos.py
    python scripts/carga_contratos.py --arquivo caminho/do/retrato.json

Conferência: o retrato traz um resumo (quantidades e totais). Depois de
gravar, o script recalcula o mesmo resumo no banco — contratos, itens,
repactuações, contatos, notas, valor mensal, postos e funcionários dos
contratos do retrato — e, se algum número não bater, desfaz tudo.

O script é idempotente: rodar de novo não duplica registros. A identidade de
cada entidade é a sua chave natural (código da lei, nome do sindicato, CNPJ do
cliente, nome+cliente do órgão, órgão+número do contrato).

Decisões de mapeamento, todas registradas no banco:

- O JSON não traz histórico de termos aditivos (Termo: 0), só o período
  vigente de cada contrato. Nos contratos em que periodo_inicio != inicio,
  grava-se UM termo com historico_incompleto = TRUE e sequencia = 1. A
  vigência atual fica correta; os termos anteriores a ela não existem na
  origem e não são inventados. Nesses casos contratos.data_fim fica nulo,
  porque o fim da vigência original não está na origem.

- Quando periodo_inicio == inicio, o contrato está na vigência original:
  nenhum termo é criado e data_fim recebe periodo_fim.

- O CNPJ vem no contrato, não no órgão. Um órgão com dois CNPJs vira dois
  registros em orgaos (mesmo nome, clientes diferentes), o que preserva a
  informação em vez de escolher um e descartar o outro.

- Itens: carregados por contrato. Um contrato que já tem itens no banco é
  pulado inteiro, para não duplicar nem misturar duas versões.

- Eventos e avisos conferidos: quem registrou vai como texto (o e-mail do
  retrato), já que a pessoa pode não ter conta neste sistema.

- contratos.importacao (1) e as tabelas historical* do JSON não são
  carregadas: são rastro da planilha e da auditoria do sistema de origem.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from decimal import Decimal  # noqa: E402

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from core.db import SessionLocal  # noqa: E402

CAMINHO_JSON = RAIZ / "temp_files" / "CARGA_INICIAL_contratos_retrato.json"

# Desde a migration 008 o termo tem duas dimensões: `tipo` é o instrumento e
# `objeto` é para que serve. O termo que a carga cria é um aditivo de
# prorrogação (ver o cabeçalho sobre Termo: 0 na origem).
TIPO_TERMO = "ADITIVO"
OBJETO_TERMO_PRORROGACAO = "PRORROGACAO"
ESFERAS_VALIDAS = {"FEDERAL", "ESTADUAL", "MUNICIPAL", "PRIVADO"}


# ---------------------------------------------------------------------------
# Leitura do retrato
# ---------------------------------------------------------------------------
def carregar_retrato(caminho: Path) -> tuple[dict[str, dict[int, dict[str, Any]]], dict, str]:
    """(objetos agrupados por model sem os `historical*`, resumo do retrato, gerado_em)."""
    with caminho.open(encoding="utf-8") as arquivo:
        bruto = json.load(arquivo)

    agrupado: dict[str, dict[int, dict[str, Any]]] = defaultdict(dict)
    for objeto in bruto["objetos"]:
        model = objeto["model"]
        if "historical" in model:
            continue
        agrupado[model][objeto["pk"]] = objeto["fields"]
    return agrupado, bruto.get("resumo") or {}, bruto.get("gerado_em") or "?"


def so_digitos(valor: str | None) -> str:
    return re.sub(r"\D", "", valor or "")


def vazio_para_none(valor: Any) -> Any:
    if isinstance(valor, str) and not valor.strip():
        return None
    return valor


def truncar(valor: Any, limite: int, rotulo: str, avisos: list[str]) -> Any:
    """Corta o valor no limite da coluna e registra o aviso, em vez de estourar."""
    if isinstance(valor, str) and len(valor) > limite:
        avisos.append(f"{rotulo}: truncado de {len(valor)} para {limite} caracteres")
        return valor[:limite]
    return valor


# ---------------------------------------------------------------------------
# Vocabulários
# ---------------------------------------------------------------------------
def carregar_leis(sessao, leis: dict[int, dict]) -> dict[int, int]:
    mapa: dict[int, int] = {}
    for pk, campos in leis.items():
        lei_id = sessao.execute(
            text("SELECT lei_id FROM leis WHERE codigo = :codigo"),
            {"codigo": campos["codigo"]},
        ).scalar()
        if lei_id is None:
            lei_id = sessao.execute(
                text(
                    """INSERT INTO leis (codigo, nome, prazo_meses, excepcional_meses)
                       VALUES (:codigo, :nome, :prazo, :excepcional)
                       RETURNING lei_id"""
                ),
                {
                    "codigo": campos["codigo"],
                    "nome": campos["nome"],
                    "prazo": campos.get("prazo_meses"),
                    "excepcional": campos.get("excepcional_meses") or 0,
                },
            ).scalar()
        mapa[pk] = lei_id
    return mapa


def carregar_sindicatos(sessao, sindicatos: dict[int, dict]) -> dict[int, int]:
    mapa: dict[int, int] = {}
    for pk, campos in sindicatos.items():
        sindicato_id = sessao.execute(
            text("SELECT sindicato_id FROM sindicatos WHERE nome = :nome"),
            {"nome": campos["nome"]},
        ).scalar()
        if sindicato_id is None:
            sindicato_id = sessao.execute(
                text(
                    """INSERT INTO sindicatos (nome, data_base)
                       VALUES (:nome, :data_base) RETURNING sindicato_id"""
                ),
                {"nome": campos["nome"], "data_base": campos.get("data_base")},
            ).scalar()
        mapa[pk] = sindicato_id
    return mapa


# ---------------------------------------------------------------------------
# Clientes e órgãos
# ---------------------------------------------------------------------------
def indexar_clientes_por_cnpj(sessao) -> dict[str, str]:
    linhas = sessao.execute(text("SELECT cliente_id, cnpj FROM clientes")).all()
    return {so_digitos(cnpj): str(cliente_id) for cliente_id, cnpj in linhas if cnpj}


def obter_ou_criar_cliente(
    sessao,
    indice: dict[str, str],
    cnpj_formatado: str,
    nome_sugerido: str,
    estatisticas: dict[str, int],
) -> str:
    chave = so_digitos(cnpj_formatado)
    if chave in indice:
        return indice[chave]

    cliente_id = sessao.execute(
        text(
            """INSERT INTO clientes (nome_cliente, razao_social, cnpj, ativo)
               VALUES (:nome, :nome, :cnpj, TRUE)
               RETURNING cliente_id"""
        ),
        {"nome": nome_sugerido, "cnpj": cnpj_formatado},
    ).scalar()
    indice[chave] = str(cliente_id)
    estatisticas["clientes_criados"] += 1
    return str(cliente_id)


def carregar_orgaos(
    sessao,
    contratos: dict[int, dict],
    orgaos: dict[int, dict],
    estatisticas: dict[str, int],
    avisos: list[str],
) -> dict[tuple[int, str], int]:
    """Cria um órgão por par (órgão do JSON, CNPJ do contrato).

    O CNPJ está no contrato, então é ele que diz a qual cliente o órgão
    pertence. Um órgão que aparece com dois CNPJs gera dois registros.
    """
    indice_clientes = indexar_clientes_por_cnpj(sessao)

    pares: dict[tuple[int, str], None] = {}
    for campos in contratos.values():
        pares[(campos["orgao"], campos["cnpj"])] = None

    mapa: dict[tuple[int, str], int] = {}
    for orgao_pk, cnpj in pares:
        dados = orgaos[orgao_pk]
        nome = truncar(dados["nome"], 150, f"orgaos.nome ({dados['nome'][:30]})", avisos)
        esfera = (dados.get("ambito") or "").upper()
        if esfera not in ESFERAS_VALIDAS:
            raise ValueError(f"Esfera inesperada em {nome!r}: {esfera!r}")

        cliente_id = obter_ou_criar_cliente(
            sessao, indice_clientes, cnpj, nome[:150], estatisticas
        )

        orgao_id = sessao.execute(
            text(
                """SELECT orgao_id FROM orgaos
                    WHERE cliente_id = :cliente_id AND nome = :nome"""
            ),
            {"cliente_id": cliente_id, "nome": nome},
        ).scalar()
        if orgao_id is None:
            orgao_id = sessao.execute(
                text(
                    """INSERT INTO orgaos (cliente_id, nome, esfera, uf, cidade)
                       VALUES (:cliente_id, :nome, :esfera, :uf, :cidade)
                       RETURNING orgao_id"""
                ),
                {
                    "cliente_id": cliente_id,
                    "nome": nome,
                    "esfera": esfera,
                    "uf": (dados.get("uf") or "")[:2],
                    "cidade": truncar(
                        dados.get("cidade") or "", 60, "orgaos.cidade", avisos
                    ),
                },
            ).scalar()
            estatisticas["orgaos_criados"] += 1
        mapa[(orgao_pk, cnpj)] = orgao_id
    return mapa


# ---------------------------------------------------------------------------
# Contratos e termos
# ---------------------------------------------------------------------------
def carregar_contratos(
    sessao,
    contratos: dict[int, dict],
    mapa_orgaos: dict[tuple[int, str], int],
    mapa_leis: dict[int, int],
    mapa_sindicatos: dict[int, int],
    estatisticas: dict[str, int],
    avisos: list[str],
) -> dict[int, str]:
    mapa: dict[int, str] = {}

    for pk, campos in sorted(contratos.items()):
        orgao_id = mapa_orgaos[(campos["orgao"], campos["cnpj"])]
        numero = truncar(campos["numero"], 20, f"contrato {campos['numero']}", avisos)

        inicio = campos["inicio"]
        periodo_inicio = campos.get("periodo_inicio")
        periodo_fim = campos.get("periodo_fim")
        tem_termo = bool(periodo_inicio) and str(periodo_inicio) != str(inicio)

        # Só há fim da vigência original quando o contrato nunca foi prorrogado.
        data_fim = None if tem_termo else periodo_fim

        contrato_id = sessao.execute(
            text(
                """SELECT contrato_id FROM contratos
                    WHERE orgao_id = :orgao_id AND numero_contrato = :numero"""
            ),
            {"orgao_id": orgao_id, "numero": numero},
        ).scalar()

        parametros = {
            "orgao_id": orgao_id,
            "cliente_id": sessao.execute(
                text("SELECT cliente_id FROM orgaos WHERE orgao_id = :id"),
                {"id": orgao_id},
            ).scalar(),
            "numero": numero,
            "lei_id": mapa_leis[campos["lei"]],
            "sindicato_id": (
                mapa_sindicatos[campos["sindicato"]] if campos.get("sindicato") else None
            ),
            "data_inicio": inicio,
            "data_fim": data_fim,
            "limite_vigencia": campos.get("limite_vigencia"),
            "analit": truncar(
                vazio_para_none(campos.get("contrato_analit")), 60,
                f"contrato_analit {numero}", avisos,
            ),
            "processo": truncar(
                vazio_para_none(campos.get("processo_licitatorio")), 150,
                f"processo_licitatorio {numero}", avisos,
            ),
            "cidade_servico": truncar(
                vazio_para_none(campos.get("cidade_servico")), 60,
                f"cidade_servico {numero}", avisos,
            ),
            "endereco_servico": truncar(
                vazio_para_none(campos.get("endereco")), 150,
                f"endereco_servico {numero}", avisos,
            ),
            "cct_faturada": truncar(
                vazio_para_none(campos.get("cct_faturada")), 10,
                f"cct_faturada {numero}", avisos,
            ),
            "situacao_manual": vazio_para_none(campos.get("situacao_manual")),
            "observacao_vigencia": truncar(
                vazio_para_none(campos.get("observacao_vigencia")), 80,
                f"observacao_vigencia {numero}", avisos,
            ),
            "observacoes": vazio_para_none(campos.get("observacoes")),
            # O retrato traz `valor_global_mensal`: o valor mensal informado
            # nos contratos em que ele NÃO é a soma das funções (3 dos 93).
            # Vai para a coluna de mesmo nome, criada pela migration 005, que é
            # a lida por vw_contratos_valores e por modules/contratos/regras.py.
            # Sem isso o faturamento fica só com a soma dos itens e a
            # conferência final acusa diferença de R$ 4.833.297,56.
            "valor_global_mensal": campos.get("valor_global_mensal"),
            # `valor_mensal` é a coluna legada (prevista para remoção); recebe o
            # mesmo valor para não mudar o que vw_contratos_vigencia já devolvia.
            "valor_mensal": campos.get("valor_global_mensal"),
            "origem": truncar(
                vazio_para_none(campos.get("origem")), 60, f"origem {numero}", avisos
            ),
        }

        if contrato_id is None:
            contrato_id = sessao.execute(
                text(
                    """INSERT INTO contratos (
                           cliente_id, orgao_id, numero_contrato, lei_id, sindicato_id,
                           data_inicio, data_fim, limite_vigencia, contrato_analit,
                           processo_licitatorio, cidade_servico, endereco_servico,
                           cct_faturada, situacao_manual, observacao_vigencia,
                           observacoes, valor_global_mensal, valor_mensal,
                           status_contrato, origem_carga)
                       VALUES (
                           :cliente_id, :orgao_id, :numero, :lei_id, :sindicato_id,
                           :data_inicio, :data_fim, :limite_vigencia, :analit,
                           :processo, :cidade_servico, :endereco_servico,
                           :cct_faturada, :situacao_manual, :observacao_vigencia,
                           :observacoes, :valor_global_mensal, :valor_mensal,
                           'ATIVO', :origem)
                       RETURNING contrato_id"""
                ),
                parametros,
            ).scalar()
            estatisticas["contratos_criados"] += 1
        else:
            estatisticas["contratos_existentes"] += 1

        mapa[pk] = str(contrato_id)

        if tem_termo:
            criar_termo_vigente(
                sessao, str(contrato_id), periodo_inicio, periodo_fim,
                parametros["origem"], estatisticas,
            )

    return mapa


def criar_termo_vigente(
    sessao,
    contrato_id: str,
    vigencia_inicio: str,
    vigencia_fim: str,
    origem: str | None,
    estatisticas: dict[str, int],
) -> None:
    """Grava o período vigente como termo 1, marcado como histórico incompleto."""
    existe = sessao.execute(
        text(
            """SELECT 1 FROM termos_aditivos
                WHERE contrato_id = :contrato_id AND sequencia = 1"""
        ),
        {"contrato_id": contrato_id},
    ).scalar()
    if existe:
        return

    sessao.execute(
        text(
            """INSERT INTO termos_aditivos (
                   contrato_id, sequencia, tipo, objeto, vigencia_inicio,
                   vigencia_fim, historico_incompleto, observacao, origem_carga)
               VALUES (
                   :contrato_id, 1, :tipo, :objeto, :inicio, :fim, TRUE,
                   'Período vigente importado da carga inicial. Os termos '
                   'aditivos anteriores a este não constavam na origem.',
                   :origem)"""
        ),
        {
            "contrato_id": contrato_id,
            "tipo": TIPO_TERMO,
            "objeto": OBJETO_TERMO_PRORROGACAO,
            "inicio": vigencia_inicio,
            "fim": vigencia_fim,
            "origem": origem,
        },
    )
    estatisticas["termos_criados"] += 1


# ---------------------------------------------------------------------------
# Tabelas filhas
# ---------------------------------------------------------------------------
def carregar_repactuacoes(
    sessao, repactuacoes: dict[int, dict], mapa_contratos: dict[int, str],
    estatisticas: dict[str, int],
) -> None:
    for campos in repactuacoes.values():
        sessao.execute(
            text(
                """INSERT INTO repactuacoes
                       (contrato_id, ano_cct, status, data_protocolo, observacao)
                   VALUES (:contrato_id, :ano, :status, :protocolo, :observacao)
                   ON CONFLICT (contrato_id, ano_cct) DO NOTHING"""
            ),
            {
                "contrato_id": mapa_contratos[campos["contrato"]],
                "ano": campos["ano_cct"],
                "status": campos["status"],
                "protocolo": campos.get("data_protocolo"),
                "observacao": vazio_para_none(campos.get("observacao")),
            },
        )
        estatisticas["repactuacoes"] += 1


def carregar_contatos(
    sessao, contatos: dict[int, dict], mapa_contratos: dict[int, str],
    estatisticas: dict[str, int], avisos: list[str],
) -> None:
    for campos in contatos.values():
        contrato_id = mapa_contratos[campos["contrato"]]
        nome = truncar(campos["nome"], 80, "contatos_contrato.nome", avisos)
        existe = sessao.execute(
            text(
                """SELECT 1 FROM contatos_contrato
                    WHERE contrato_id = :contrato_id AND nome = :nome"""
            ),
            {"contrato_id": contrato_id, "nome": nome},
        ).scalar()
        if existe:
            continue
        sessao.execute(
            text(
                """INSERT INTO contatos_contrato
                       (contrato_id, nome, papel, telefone, email, ativo)
                   VALUES (:contrato_id, :nome, :papel, :telefone, :email, :ativo)"""
            ),
            {
                "contrato_id": contrato_id,
                "nome": nome,
                "papel": (campos.get("papel") or "GESTOR").upper(),
                "telefone": truncar(
                    vazio_para_none(campos.get("telefone")), 40,
                    "contatos_contrato.telefone", avisos,
                ),
                "email": truncar(
                    vazio_para_none(campos.get("email")), 120,
                    "contatos_contrato.email", avisos,
                ),
                "ativo": bool(campos.get("ativo", True)),
            },
        )
        estatisticas["contatos"] += 1


def carregar_notas(
    sessao, notas: dict[int, dict], mapa_contratos: dict[int, str],
    estatisticas: dict[str, int], avisos: list[str],
) -> None:
    for campos in notas.values():
        contrato_id = mapa_contratos[campos["contrato"]]
        texto = campos["texto"]
        existe = sessao.execute(
            text(
                """SELECT 1 FROM notas_importacao_contrato
                    WHERE contrato_id = :contrato_id AND texto = :texto"""
            ),
            {"contrato_id": contrato_id, "texto": texto},
        ).scalar()
        if existe:
            continue
        sessao.execute(
            text(
                """INSERT INTO notas_importacao_contrato (contrato_id, aba, texto)
                   VALUES (:contrato_id, :aba, :texto)"""
            ),
            {
                "contrato_id": contrato_id,
                "aba": truncar(
                    campos.get("aba") or "geral", 30,
                    "notas_importacao_contrato.aba", avisos,
                ),
                "texto": texto,
            },
        )
        estatisticas["notas"] += 1


# ---------------------------------------------------------------------------
# Itens do contrato (migration 005)
# ---------------------------------------------------------------------------
def carregar_vocabulario(
    sessao, tabela: str, coluna_id: str, registros: dict[int, dict],
    limite_nome: int, avisos: list[str], extras: tuple[str, ...] = (),
) -> dict[int, int]:
    """Funções, complementos e jornadas: identidade pelo nome."""
    mapa: dict[int, int] = {}
    for pk, campos in registros.items():
        nome = truncar(campos["nome"].strip(), limite_nome, f"{tabela}.nome", avisos)
        ident = sessao.execute(
            text(f"SELECT {coluna_id} FROM {tabela} WHERE nome = :nome"), {"nome": nome}
        ).scalar()
        if ident is None:
            colunas = ", ".join(("nome", *extras))
            valores = ", ".join(f":{c}" for c in ("nome", *extras))
            ident = sessao.execute(
                text(f"INSERT INTO {tabela} ({colunas}) VALUES ({valores}) RETURNING {coluna_id}"),
                {"nome": nome, **{c: campos.get(c) for c in extras}},
            ).scalar()
        mapa[pk] = ident
    return mapa


def carregar_itens(
    sessao, itens: dict[int, dict], mapa_contratos: dict[int, str],
    mapa_funcoes: dict[int, int], mapa_complementos: dict[int, int],
    mapa_jornadas: dict[int, int], estatisticas: dict[str, int], avisos: list[str],
) -> None:
    por_contrato: dict[int, list[dict]] = defaultdict(list)
    for pk, campos in sorted(itens.items()):
        por_contrato[campos["contrato"]].append(campos)

    for contrato_pk, lista in por_contrato.items():
        contrato_id = mapa_contratos[contrato_pk]
        ja_tem = sessao.execute(
            text("SELECT 1 FROM itens_contrato WHERE contrato_id = :c LIMIT 1"),
            {"c": contrato_id},
        ).scalar()
        if ja_tem:
            estatisticas["contratos_com_itens_existentes"] += 1
            continue
        for campos in sorted(lista, key=lambda i: i.get("ordem") or 0):
            posto = campos["tipo"] == "POSTO"
            sessao.execute(
                text(
                    """INSERT INTO itens_contrato (
                           contrato_id, tipo_cobranca, funcao_id, complemento_id,
                           jornada_id, turno, postos, funcionarios, horas_mes,
                           valor_unitario, ordem, origem_carga)
                       VALUES (
                           :contrato_id, :tipo, :funcao, :complemento, :jornada,
                           :turno, :postos, :funcionarios, :horas, :valor, :ordem,
                           :origem)"""
                ),
                {
                    "contrato_id": contrato_id,
                    "tipo": campos["tipo"],
                    "funcao": mapa_funcoes[campos["funcao"]],
                    "complemento": mapa_complementos.get(campos.get("complemento")),
                    "jornada": mapa_jornadas.get(campos.get("jornada")),
                    "turno": vazio_para_none(campos.get("turno")),
                    "postos": campos.get("postos") if posto else None,
                    # Mesma regra do formulário de origem: sem funcionários = 1 por posto.
                    "funcionarios": (
                        (campos.get("funcionarios") if campos.get("funcionarios") is not None
                         else campos.get("postos")) if posto else None
                    ),
                    "horas": None if posto else campos.get("quantidade"),
                    "valor": campos.get("valor_unitario"),
                    "ordem": campos.get("ordem") or 0,
                    "origem": truncar(
                        vazio_para_none(campos.get("origem")), 60, "itens_contrato.origem", avisos
                    ),
                },
            )
            estatisticas["itens"] += 1


def _email(usuario: Any) -> str | None:
    """No retrato, usuário vem como chave natural: ["email"] ou None."""
    if isinstance(usuario, (list, tuple)) and usuario:
        return str(usuario[0])[:120]
    return None


def carregar_eventos(
    sessao, eventos: dict[int, dict], mapa_contratos: dict[int, str],
    estatisticas: dict[str, int], avisos: list[str],
) -> None:
    for campos in eventos.values():
        contrato_id = mapa_contratos[campos["contrato"]]
        existe = sessao.execute(
            text(
                """SELECT 1 FROM eventos_contrato
                    WHERE contrato_id = :c AND data = :data AND descricao = :descricao"""
            ),
            {"c": contrato_id, "data": campos["data"], "descricao": campos["descricao"]},
        ).scalar()
        if existe:
            continue
        sessao.execute(
            text(
                """INSERT INTO eventos_contrato (
                       contrato_id, data, tipo, descricao, contato, proximo_passo,
                       data_retorno, automatico, registrado_por, criado_em)
                   VALUES (
                       :c, :data, :tipo, :descricao, :contato, :proximo, :retorno,
                       :automatico, :por, COALESCE(CAST(:criado_em AS timestamptz), now()))"""
            ),
            {
                "c": contrato_id,
                "data": campos["data"],
                "tipo": campos["tipo"],
                "descricao": campos["descricao"],
                "contato": truncar(vazio_para_none(campos.get("contato")), 150,
                                   "eventos_contrato.contato", avisos),
                "proximo": truncar(vazio_para_none(campos.get("proximo_passo")), 300,
                                   "eventos_contrato.proximo_passo", avisos),
                "retorno": campos.get("data_retorno"),
                "automatico": bool(campos.get("automatico")),
                "por": _email(campos.get("usuario")),
                "criado_em": campos.get("criado_em"),
            },
        )
        estatisticas["eventos"] += 1


def carregar_avisos_conferidos(
    sessao, avisos_conferidos: dict[int, dict], mapa_contratos: dict[int, str],
    estatisticas: dict[str, int],
) -> None:
    for campos in avisos_conferidos.values():
        resultado = sessao.execute(
            text(
                """INSERT INTO avisos_conferidos_contrato
                       (contrato_id, texto, conferido_por, conferido_em)
                   VALUES (:c, :texto, :por, COALESCE(CAST(:em AS timestamptz), now()))
                   ON CONFLICT (contrato_id, texto) DO NOTHING"""
            ),
            {
                "c": mapa_contratos[campos["contrato"]],
                "texto": campos["texto"],
                "por": _email(campos.get("conferido_por")),
                "em": campos.get("conferido_em"),
            },
        )
        estatisticas["avisos_conferidos"] += resultado.rowcount


# ---------------------------------------------------------------------------
# Conferência com o resumo do retrato
# ---------------------------------------------------------------------------
def conferir_resumo(sessao, resumo: dict, mapa_contratos: dict[int, str]) -> list[str]:
    """Diferenças entre o resumo do retrato e o que ficou no banco (vazia = bateu)."""
    ids = list(mapa_contratos.values())
    filtro = "contrato_id = ANY(CAST(:ids AS uuid[]))"

    def contar(tabela: str) -> int:
        return sessao.execute(
            text(f"SELECT count(*) FROM {tabela} WHERE {filtro}"), {"ids": ids}
        ).scalar()

    mensal, postos, funcionarios = sessao.execute(
        text(f"""SELECT COALESCE(SUM(valor_mensal), 0), COALESCE(SUM(postos), 0),
                        COALESCE(SUM(funcionarios), 0)
                   FROM vw_contratos_valores WHERE {filtro}"""),
        {"ids": ids},
    ).one()

    obtido = {
        "Contrato": len(set(ids)),
        "Item": contar("itens_contrato"),
        "Repactuacao": contar("repactuacoes"),
        "Contato": contar("contatos_contrato"),
        "NotaImportacao": contar("notas_importacao_contrato"),
        "Evento": contar("eventos_contrato"),
        "AvisoConferido": contar("avisos_conferidos_contrato"),
        "faturamento_mensal_possivel": f"{Decimal(mensal):.2f}",
        "postos": int(postos),
        "funcionarios": int(funcionarios),
    }
    diferencas = []
    for chave, valor in obtido.items():
        if chave not in resumo:
            continue
        esperado = resumo[chave]
        if str(esperado) != str(valor):
            diferencas.append(f"{chave}: retrato {esperado}, banco {valor}")
    return diferencas


# ---------------------------------------------------------------------------
# Orquestração
# ---------------------------------------------------------------------------
def executar(dry_run: bool, caminho: Path = CAMINHO_JSON) -> int:
    if not caminho.exists():
        print(f"Arquivo não encontrado: {caminho}", file=sys.stderr)
        return 1

    retrato, resumo, gerado_em = carregar_retrato(caminho)
    print(f"Retrato: {caminho.name}, gerado em {gerado_em}.")
    estatisticas: dict[str, int] = defaultdict(int)
    avisos: list[str] = []

    sessao = SessionLocal()
    try:
        mapa_leis = carregar_leis(sessao, retrato["contratos.lei"])
        mapa_sindicatos = carregar_sindicatos(sessao, retrato["contratos.sindicato"])
        mapa_orgaos = carregar_orgaos(
            sessao, retrato["contratos.contrato"], retrato["contratos.orgao"],
            estatisticas, avisos,
        )
        mapa_contratos = carregar_contratos(
            sessao, retrato["contratos.contrato"], mapa_orgaos, mapa_leis,
            mapa_sindicatos, estatisticas, avisos,
        )
        carregar_repactuacoes(
            sessao, retrato["contratos.repactuacao"], mapa_contratos, estatisticas
        )
        carregar_contatos(
            sessao, retrato["contratos.contato"], mapa_contratos, estatisticas, avisos
        )
        carregar_notas(
            sessao, retrato["contratos.notaimportacao"], mapa_contratos,
            estatisticas, avisos,
        )
        mapa_funcoes = carregar_vocabulario(
            sessao, "funcoes", "funcao_id", retrato["contratos.funcao"], 100, avisos
        )
        mapa_complementos = carregar_vocabulario(
            sessao, "complementos_funcao", "complemento_id",
            retrato["contratos.complemento"], 60, avisos,
        )
        mapa_jornadas = carregar_vocabulario(
            sessao, "jornadas", "jornada_id", retrato["contratos.jornada"], 40, avisos,
            extras=("revezamento",),
        )
        carregar_itens(
            sessao, retrato["contratos.item"], mapa_contratos, mapa_funcoes,
            mapa_complementos, mapa_jornadas, estatisticas, avisos,
        )
        carregar_eventos(
            sessao, retrato["contratos.evento"], mapa_contratos, estatisticas, avisos
        )
        carregar_avisos_conferidos(
            sessao, retrato["contratos.avisoconferido"], mapa_contratos, estatisticas
        )

        diferencas = conferir_resumo(sessao, resumo, mapa_contratos)
        if diferencas:
            raise ValueError(
                "o resultado não bate com o resumo do retrato:\n  - "
                + "\n  - ".join(diferencas)
            )
        print("Conferência com o resumo do retrato: tudo bateu.")

        if dry_run:
            sessao.rollback()
            print("DRY-RUN: nada foi gravado (rollback).")
        else:
            sessao.commit()
            print("Carga concluída (commit).")
    except (SQLAlchemyError, ValueError, KeyError) as erro:
        sessao.rollback()
        print(f"Carga abortada, nada foi gravado: {type(erro).__name__}: {erro}",
              file=sys.stderr)
        return 1
    finally:
        sessao.close()

    print("\nResumo:")
    for chave in (
        "clientes_criados", "orgaos_criados", "contratos_criados",
        "contratos_existentes", "termos_criados", "repactuacoes",
        "contatos", "notas", "itens", "contratos_com_itens_existentes",
        "eventos", "avisos_conferidos",
    ):
        print(f"  {chave:30s} {estatisticas[chave]}")

    if avisos:
        print(f"\nAvisos ({len(avisos)}):")
        for aviso in avisos[:30]:
            print(f"  - {aviso}")
        if len(avisos) > 30:
            print(f"  ... e {len(avisos) - 30} outros")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Carga inicial de contratos.")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Executa tudo e desfaz no final, sem gravar.",
    )
    parser.add_argument(
        "--arquivo", type=Path, default=CAMINHO_JSON,
        help=f"Retrato JSON a carregar (padrão: {CAMINHO_JSON.relative_to(RAIZ)}).",
    )
    argumentos = parser.parse_args()
    return executar(argumentos.dry_run, argumentos.arquivo)


if __name__ == "__main__":
    sys.exit(main())
