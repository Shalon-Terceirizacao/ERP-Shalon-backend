"""Acesso ao banco para contratos.

Duas coisas a saber antes de mexer aqui:

1. **A vigência atual não é gravada.** Ela vem do último termo aditivo e é
   lida por `vw_contratos_vigencia`. `contratos.data_inicio/data_fim` são a
   vigência ORIGINAL. As colunas `ta_vigente_*` foram removidas pela 003.

2. **O valor do contrato não é gravado.** É a soma de `itens_contrato`, salvo
   quando `valor_global_mensal` está preenchido, e é lido por
   `vw_contratos_valores`. Listar e ordenar por valor pela view evita carregar
   os itens de todos os contratos na aplicação.

As leituras que alimentam as regras (`modules.contratos.regras`) carregam os
relacionamentos com eager loading, porque `regras` percorre o objeto já fora da
sessão. `OPCOES_REGRAS` lista exatamente o que as regras tocam; faltando algum,
o acesso falha alto (DetachedInstanceError) em vez de emitir query silenciosa.
"""

from datetime import date
from uuid import UUID

from sqlalchemy import Date, Integer, case, cast, delete, func, literal, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from sqlalchemy.orm import load_only

from core.db import SessionLocal
from core.logger import LoggerInfos
from core.models.colaboradores import Colaborador
from core.models.contratos import (
    AvisoConferidoContrato,
    Complemento,
    ContatoContrato,
    ContratoValores,
    ContratoVigencia,
    Contratos,
    DepartamentoContrato,
    EventoContrato,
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

logger = LoggerInfos("contratos_repository")

# Tudo o que `regras.calcular` e `regras.resumo` percorrem. Ver o cabeçalho.
OPCOES_REGRAS = (
    joinedload(Contratos.orgao).joinedload(Orgao.cliente),
    joinedload(Contratos.lei),
    joinedload(Contratos.sindicato),
    selectinload(Contratos.termos),
    selectinload(Contratos.repactuacoes),
    selectinload(Contratos.contatos),
    selectinload(Contratos.notas),
    selectinload(Contratos.itens).joinedload(ItemContrato.funcao),
    selectinload(Contratos.itens).joinedload(ItemContrato.complemento),
    selectinload(Contratos.itens).joinedload(ItemContrato.jornada),
)

ORDENACOES = ("vencimento", "valor", "numero")

# As somas do faturamento, iguais no total e em cada quebra. `postos` e
# `funcionarios` voltam como inteiro; SUM() de INTEGER no PostgreSQL devolve
# bigint, que o psycopg2 entrega como int, mas o CAST deixa o tipo explícito.
_SOMAS = (
    func.coalesce(func.sum(ContratoValores.valor_mensal), 0).label("valor_mensal"),
    func.coalesce(func.sum(ContratoValores.valor_anual), 0).label("valor_anual"),
    func.coalesce(func.sum(ContratoValores.postos), 0).cast(Integer).label("postos"),
    func.coalesce(func.sum(ContratoValores.funcionarios), 0)
    .cast(Integer)
    .label("funcionarios"),
)


def situacao_sql(dia: date):
    """A regra de `regras.situacao_de` expressa em SQL.

    É a MESMA regra, escrita duas vezes de propósito: filtrar e paginar por
    situação exige que o banco a conheça, e trazer 93 contratos para descobrir
    a situação de 20 anula a paginação. `test_contratos_rotas.py` compara as
    duas sobre todos os contratos reais — se divergirem, o teste quebra.
    """
    return case(
        (
            (ContratoVigencia.situacao_manual == "ENCERRADO")
            | (
                ContratoVigencia.vigencia_fim.isnot(None)
                & (ContratoVigencia.vigencia_fim < literal(dia))
            ),
            literal("ENCERRADO"),
        ),
        else_=func.coalesce(ContratoVigencia.situacao_manual, literal("VIGENTE")),
    )


def dias_a_vencer_sql(dia: date):
    """Dias até o fim da vigência, contados a partir do `dia` recebido.

    NÃO usa `vw_contratos_vigencia.dias_para_vencer`, que a view calcula com o
    CURRENT_DATE do servidor PostgreSQL. Este banco está em Etc/UTC e a
    aplicação em UTC-3: das 21h às 23h59 locais o banco já está no dia
    seguinte, e a mesma resposta sairia com `situacao` apurada num dia e
    `dias_para_vencer` noutro — um contrato vencendo hoje apareceria como
    VIGENTE com −1 dia, e `vencendo_em=0` não o acharia.

    Com o `dia` ligado como parâmetro, a resposta inteira usa UMA data, o fuso
    do banco deixa de importar e o `dia` passa a ser honrado por todos os
    filtros (o que também torna o teste de janela de vencimento verificável).

    `vigencia_fim` nula propaga nulo, como a coluna da view fazia.
    """
    return cast(ContratoVigencia.vigencia_fim - literal(dia, Date), Integer)


def _com_joins(consulta):
    """Prende a consulta a `contratos` e junta órgão, lei e as duas views.

    O `select_from` explícito é necessário: numa agregação o SELECT não traz
    coluna de `contratos`, e sem ele o SQLAlchemy infere o FROM pela primeira
    coluna — a view — deixando `contratos` fora da cláusula FROM.
    """
    return (
        consulta.select_from(Contratos)
        .join(Orgao, Orgao.orgao_id == Contratos.orgao_id)
        .join(Lei, Lei.lei_id == Contratos.lei_id)
        .join(ContratoVigencia, ContratoVigencia.contrato_id == Contratos.contrato_id)
        .join(ContratoValores, ContratoValores.contrato_id == Contratos.contrato_id)
    )


def _consulta_listagem(dia: date):
    """SELECT da listagem, com os joins e as colunas derivadas das views."""
    situacao = situacao_sql(dia).label("situacao")
    return _com_joins(
        select(
            Contratos.contrato_id,
            Contratos.numero_contrato,
            Contratos.contrato_analit,
            Contratos.status_contrato,
            Contratos.limite_vigencia,
            Contratos.cidade_servico,
            Contratos.assinado,
            Orgao.orgao_id,
            Orgao.nome.label("orgao_nome"),
            Orgao.uf,
            Orgao.cidade.label("orgao_cidade"),
            Orgao.esfera,
            Lei.codigo.label("lei"),
            ContratoVigencia.vigencia_inicio,
            ContratoVigencia.vigencia_fim,
            ContratoVigencia.origem_vigencia,
            dias_a_vencer_sql(dia).label("dias_para_vencer"),
            ContratoValores.valor_mensal,
            ContratoValores.valor_anual,
            ContratoValores.postos,
            ContratoValores.funcionarios,
            ContratoValores.qtd_itens,
            situacao,
        )
    )


def _aplicar_filtros(consulta, filtros: dict, dia: date):
    """Aplica os filtros já validados pelo service. Todos por parâmetro ligado."""
    if filtros.get("orgao_id") is not None:
        consulta = consulta.where(Contratos.orgao_id == filtros["orgao_id"])
    if filtros.get("uf"):
        consulta = consulta.where(Orgao.uf == filtros["uf"])
    if filtros.get("esfera"):
        consulta = consulta.where(Orgao.esfera == filtros["esfera"])
    if filtros.get("lei"):
        consulta = consulta.where(Lei.codigo == filtros["lei"])
    if filtros.get("status"):
        consulta = consulta.where(Contratos.status_contrato == filtros["status"])
    if filtros.get("numero"):
        # ilike com escape: '%' e '_' digitados valem como texto, não curinga.
        padrao = (
            filtros["numero"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        consulta = consulta.where(
            Contratos.numero_contrato.ilike(f"%{padrao}%", escape="\\")
        )
    if filtros.get("situacao"):
        consulta = consulta.where(situacao_sql(dia) == filtros["situacao"])
    if filtros.get("vencendo_em") is not None:
        # Vence dentro de N dias e ainda não venceu, contado do mesmo `dia`
        # que decide a situação.
        dias = dias_a_vencer_sql(dia)
        consulta = consulta.where(
            ContratoVigencia.vigencia_fim.isnot(None),
            dias >= 0,
            dias <= filtros["vencendo_em"],
        )
    return consulta


def _ordenar(consulta, ordenar: str, dia: date):
    """Ordenação com desempate estável, para a paginação não repetir linhas."""
    if ordenar == "valor":
        criterio = ContratoValores.valor_mensal.desc().nullslast()
    elif ordenar == "numero":
        criterio = Contratos.numero_contrato.asc()
    else:
        # Mesmo `dia` do SELECT e do filtro: ordenar por uma data e exibir
        # outra deixaria a lista fora de ordem aos olhos de quem lê.
        criterio = dias_a_vencer_sql(dia).asc().nullslast()
    return consulta.order_by(criterio, Contratos.contrato_id.asc())


def listar(
    filtros: dict, limite: int, offset: int, ordenar: str, dia: date
) -> tuple[list[dict], int]:
    """(linhas da página, total que casa com os filtros)."""
    database = SessionLocal()
    try:
        consulta = _aplicar_filtros(_consulta_listagem(dia), filtros, dia)

        total = database.execute(
            select(func.count()).select_from(
                _aplicar_filtros(
                    _com_joins(select(Contratos.contrato_id)), filtros, dia
                ).subquery()
            )
        ).scalar_one()

        linhas = database.execute(
            _ordenar(consulta, ordenar, dia).limit(limite).offset(offset)
        ).mappings().all()
        return [dict(linha) for linha in linhas], int(total)
    finally:
        database.close()


def obter_para_regras(contrato_id: UUID) -> Contratos | None:
    """O contrato com tudo o que as regras precisam, ou None."""
    database = SessionLocal()
    try:
        return (
            database.query(Contratos)
            .options(*OPCOES_REGRAS)
            .filter(Contratos.contrato_id == contrato_id)
            .first()
        )
    finally:
        database.close()


def listar_para_regras(filtros: dict) -> list[Contratos]:
    """Todos os contratos que casam com os filtros, prontos para as regras.

    Carrega a tabela inteira (93 contratos hoje). As divergências são
    calculadas, não gravadas, e filtrar por nível exige calcular todas antes de
    paginar — não há como empurrar isso para o banco. Se o volume crescer, o
    caminho é materializar a contagem por contrato, não paginar aqui e mentir
    no total.
    """
    database = SessionLocal()
    try:
        consulta = database.query(Contratos).options(*OPCOES_REGRAS)
        if filtros.get("orgao_id") is not None:
            consulta = consulta.filter(Contratos.orgao_id == filtros["orgao_id"])
        if filtros.get("uf") or filtros.get("esfera"):
            consulta = consulta.join(Orgao, Orgao.orgao_id == Contratos.orgao_id)
            if filtros.get("uf"):
                consulta = consulta.filter(Orgao.uf == filtros["uf"])
            if filtros.get("esfera"):
                consulta = consulta.filter(Orgao.esfera == filtros["esfera"])
        if filtros.get("status"):
            consulta = consulta.filter(
                Contratos.status_contrato == filtros["status"]
            )
        return consulta.order_by(Contratos.numero_contrato.asc()).all()
    finally:
        database.close()


def avisos_conferidos(contrato_id: UUID) -> frozenset[str]:
    """Textos de AVISO dados por conferidos neste contrato.

    A identidade é o texto: mudando o dado, muda o texto e o aviso reaparece.
    """
    database = SessionLocal()
    try:
        return frozenset(
            linha[0]
            for linha in database.execute(
                select(AvisoConferidoContrato.texto).where(
                    AvisoConferidoContrato.contrato_id == contrato_id
                )
            ).all()
        )
    finally:
        database.close()


def avisos_conferidos_em_lote(ids) -> dict:
    """{contrato_id: frozenset(textos)} para vários contratos numa query só.

    O painel avalia todos os contratos; chamar `avisos_conferidos` por contrato
    daria uma query por contrato.
    """
    identidades = list(ids)
    if not identidades:
        return {}
    database = SessionLocal()
    try:
        agrupado: dict = {}
        linhas = database.execute(
            select(
                AvisoConferidoContrato.contrato_id, AvisoConferidoContrato.texto
            ).where(AvisoConferidoContrato.contrato_id.in_(identidades))
        ).all()
        for contrato_id, texto in linhas:
            agrupado.setdefault(contrato_id, set()).add(texto)
        return {chave: frozenset(valor) for chave, valor in agrupado.items()}
    finally:
        database.close()


def _agregar(database, coluna, rotulo: str, filtros: dict, dia: date) -> list[dict]:
    """Soma valor, postos e funcionários agrupando por uma coluna."""
    consulta = _com_joins(
        select(
            coluna.label("chave"),
            func.count().label("contratos"),
            *_SOMAS,
        )
    )
    consulta = _aplicar_filtros(consulta, filtros, dia).group_by(coluna).order_by(
        func.sum(ContratoValores.valor_mensal).desc().nullslast()
    )
    return [
        {rotulo: linha["chave"], **{k: v for k, v in linha.items() if k != "chave"}}
        for linha in (dict(m) for m in database.execute(consulta).mappings().all())
    ]


def agregar_faturamento(filtros: dict, dia: date) -> dict:
    """Totais e quebras por UF, lei e âmbito, calculados no banco."""
    database = SessionLocal()
    try:
        total = database.execute(
            _aplicar_filtros(
                _com_joins(select(func.count().label("contratos"), *_SOMAS)),
                filtros,
                dia,
            )
        ).mappings().one()

        return {
            "total": dict(total),
            "por_uf": _agregar(database, Orgao.uf, "uf", filtros, dia),
            "por_lei": _agregar(database, Lei.codigo, "lei", filtros, dia),
            "por_esfera": _agregar(database, Orgao.esfera, "esfera", filtros, dia),
        }
    finally:
        database.close()


# Campos do efetivo por contrato. É uma lista de quem trabalha onde, então
# não traz CPF, salário, dados bancários nem PIX. `raiseload=True` faz qualquer
# outro atributo falhar alto em vez de emitir query e vazar coluna.
_CAMPOS_EFETIVO = (
    Colaborador.colaborador_id,
    Colaborador.nome,
    Colaborador.cargo,
    Colaborador.departamento,
    Colaborador.data_admissao,
    # Alimentam o campo derivado "ativo".
    Colaborador.data_demissao,
    Colaborador.situacao,
)


def departamentos_do_contrato(contrato_id: UUID) -> list[dict]:
    """Os departamentos mapeados para este contrato, e se foram conferidos."""
    database = SessionLocal()
    try:
        return [
            dict(linha)
            for linha in database.execute(
                select(
                    DepartamentoContrato.departamento,
                    DepartamentoContrato.confirmado,
                    DepartamentoContrato.origem,
                    DepartamentoContrato.conferido_por,
                )
                .where(DepartamentoContrato.contrato_id == contrato_id)
                .order_by(DepartamentoContrato.departamento)
            ).mappings().all()
        ]
    finally:
        database.close()


def listar_colaboradores_do_contrato(
    contrato_id: UUID, limite: int, offset: int, apenas_ativos: bool
) -> tuple[list, int]:
    """(página do efetivo, total). Junta pelo texto exato do departamento.

    O vínculo passa por `departamento_contrato` (migration 007), que é o
    de-para do texto livre. Não é o vínculo real — `alocacoes` e
    `postos_trabalho` continuam vazias — e cobre só os departamentos
    mapeados. Quem chama tem de informar essa cobertura junto do resultado.
    """
    database = SessionLocal()
    try:
        consulta = (
            database.query(Colaborador)
            .options(load_only(*_CAMPOS_EFETIVO, raiseload=True))
            .join(
                DepartamentoContrato,
                DepartamentoContrato.departamento == Colaborador.departamento,
            )
            .filter(DepartamentoContrato.contrato_id == contrato_id)
        )
        if apenas_ativos:
            consulta = consulta.filter(Colaborador.data_demissao.is_(None))
        total = consulta.with_entities(
            func.count(Colaborador.colaborador_id)
        ).scalar() or 0
        registros = (
            consulta.order_by(
                Colaborador.nome.asc(), Colaborador.colaborador_id.asc()
            )
            .limit(limite)
            .offset(offset)
            .all()
        )
        return registros, int(total)
    finally:
        database.close()


def cobertura_do_depara() -> dict:
    """Quantos colaboradores o de-para cobre, do total com departamento.

    Vai em toda resposta que usa o de-para: 36% de mapeamento não pode
    circular como se fosse o efetivo completo.
    """
    database = SessionLocal()
    try:
        total = database.execute(
            select(func.count()).select_from(Colaborador).where(
                Colaborador.departamento.isnot(None),
                func.btrim(Colaborador.departamento) != "",
            )
        ).scalar_one()
        cobertos, confirmados = database.execute(
            select(
                func.count(),
                func.coalesce(
                    func.sum(
                        case((DepartamentoContrato.confirmado, 1), else_=0)
                    ),
                    0,
                ),
            )
            .select_from(Colaborador)
            .join(
                DepartamentoContrato,
                DepartamentoContrato.departamento == Colaborador.departamento,
            )
        ).one()
        return {
            "colaboradores_com_departamento": int(total),
            "colaboradores_mapeados": int(cobertos),
            "colaboradores_em_mapeamento_confirmado": int(confirmados),
            "percentual_mapeado": (
                round(100 * cobertos / total, 1) if total else 0.0
            ),
        }
    finally:
        database.close()


def obter_contrato_resumido(contrato_id: UUID) -> dict | None:
    """Número e órgão do contrato, sem carregar itens nem termos."""
    linha = None
    database = SessionLocal()
    try:
        linha = database.execute(
            select(
                Contratos.contrato_id,
                Contratos.numero_contrato,
                Contratos.contrato_analit,
                Orgao.nome.label("orgao_nome"),
                Orgao.uf,
            )
            .join(Orgao, Orgao.orgao_id == Contratos.orgao_id)
            .where(Contratos.contrato_id == contrato_id)
        ).mappings().first()
        return dict(linha) if linha else None
    finally:
        database.close()


def obter_orgao(orgao_id: int) -> Orgao | None:
    """Retorna o órgão, que também determina o cliente faturado."""
    database = SessionLocal()
    try:
        return database.query(Orgao).filter(Orgao.orgao_id == orgao_id).first()
    finally:
        database.close()


def obter_lei_por_codigo(codigo: str) -> Lei | None:
    """Resolve a lei pelo código ('8.666/93', '14.133/21', 'PRIVADO')."""
    database = SessionLocal()
    try:
        return database.query(Lei).filter(Lei.codigo == codigo).first()
    finally:
        database.close()


def numero_ja_usado(orgao_id: int, numero_contrato: str) -> bool:
    """A chave natural do contrato é (órgão, número), não o número isolado."""
    database = SessionLocal()
    try:
        return (
            database.query(Contratos.contrato_id)
            .filter(
                Contratos.orgao_id == orgao_id,
                Contratos.numero_contrato == numero_contrato,
            )
            .first()
            is not None
        )
    finally:
        database.close()


def create_contrato(data: dict) -> dict:
    """Insere um contrato já validado.

    @param data: campos do contrato, com orgao_id, cliente_id e lei_id
                 resolvidos pelo service.
    @return dict com contrato_id
    """
    database = SessionLocal()
    try:
        contrato = Contratos(
            cliente_id=data["cliente_id"],
            orgao_id=data["orgao_id"],
            numero_contrato=data["numero_contrato"],
            lei_id=data["lei_id"],
            sindicato_id=data.get("sindicato_id"),
            descricao=data.get("descricao"),
            objeto=data.get("objeto"),
            contrato_analit=data.get("contrato_analit"),
            processo_licitatorio=data.get("processo_licitatorio"),
            data_inicio=data["data_inicio"],
            data_fim=data.get("data_fim"),
            limite_vigencia=data.get("limite_vigencia"),
            cidade_servico=data.get("cidade_servico"),
            endereco_servico=data.get("endereco_servico"),
            status_contrato=data.get("status_contrato", "ATIVO"),
            situacao_manual=data.get("situacao_manual"),
            observacao_vigencia=data.get("observacao_vigencia"),
            cct_faturada=data.get("cct_faturada"),
            ordem_servico=data.get("ordem_servico"),
            assinado=bool(data.get("assinado", False)),
            valor_mensal=data.get("valor_mensal"),
            valor_anual=data.get("valor_anual"),
            apolice_seguro_garantia_numero=data.get("apolice_seguro_garantia_numero"),
            apolice_seguro_garantia_vigencia=data.get(
                "apolice_seguro_garantia_vigencia"
            ),
            observacoes=data.get("observacoes"),
        )

        database.add(contrato)
        database.commit()
        database.refresh(contrato)
        return {"contrato_id": str(contrato.contrato_id)}
    except Exception:
        database.rollback()
        logger.error("Falha ao criar contrato.", exc_info=True)
        raise
    finally:
        database.close()


# ===========================================================================
# ESCRITA
#
# Cada função abaixo é uma unidade de trabalho: abre a sessão, grava tudo o
# que depende uma da outra e comita, ou desfaz inteiro. É o que a AGENTS.md §13
# pede e o que o sistema de origem faz com `transaction.atomic()`.
#
# Nenhuma delas decide regra de negócio: o service já chega com os valores
# resolvidos e, quando há evento a registrar, com os textos prontos. Assim o
# cálculo (modules.contratos.regras) fica num lugar só.
#
# Registro filho é SEMPRE buscado por (contrato, id). Buscar só pelo id
# deixaria editar o item de outro contrato trocando o número na URL.
# ===========================================================================

# As listas de referência que a API deixa manter, com a coluna de id e os
# campos graváveis de cada uma.
REFERENCIAS = {
    "funcoes": (Funcao, "funcao_id", ("nome", "ativo")),
    "complementos": (Complemento, "complemento_id", ("nome", "ativo")),
    "jornadas": (Jornada, "jornada_id", ("nome", "ativo", "revezamento")),
    "leis": (Lei, "lei_id", ("codigo", "nome", "prazo_meses", "excepcional_meses")),
    "sindicatos": (Sindicato, "sindicato_id", ("nome", "data_base")),
}


def _como_dict(registro) -> dict:
    """Todas as colunas do registro, para a resposta não depender da sessão."""
    return {
        coluna.name: getattr(registro, coluna.key)
        for coluna in registro.__table__.columns
    }


def _filho(database, modelo, coluna_id, contrato_id: UUID, registro_id: int):
    """O registro filho DESTE contrato, ou None."""
    return (
        database.query(modelo)
        .filter(
            getattr(modelo, coluna_id) == registro_id,
            modelo.contrato_id == contrato_id,
        )
        .first()
    )


def contrato_existe(contrato_id: UUID) -> bool:
    database = SessionLocal()
    try:
        return (
            database.query(Contratos.contrato_id)
            .filter(Contratos.contrato_id == contrato_id)
            .first()
            is not None
        )
    finally:
        database.close()


def numero_usado_por_outro(
    orgao_id: int, numero_contrato: str, contrato_id: UUID
) -> bool:
    """A chave natural (órgão, número) já pertence a um contrato diferente?"""
    database = SessionLocal()
    try:
        return (
            database.query(Contratos.contrato_id)
            .filter(
                Contratos.orgao_id == orgao_id,
                Contratos.numero_contrato == numero_contrato,
                Contratos.contrato_id != contrato_id,
            )
            .first()
            is not None
        )
    finally:
        database.close()


def atualizar_contrato(
    contrato_id: UUID, campos: dict, eventos: list[dict]
) -> dict | None:
    """Grava os campos do contrato e os eventos da alteração, de uma vez.

    @param campos: só o que muda; chave ausente deixa a coluna como está.
    @param eventos: textos já formatados pelo service, gravados na mesma
                    transação — um contrato alterado sem o registro da
                    alteração perderia o rastro.
    @return o contrato gravado, ou None se não existir.
    """
    database = SessionLocal()
    try:
        contrato = (
            database.query(Contratos)
            .filter(Contratos.contrato_id == contrato_id)
            .first()
        )
        if contrato is None:
            return None
        for campo, valor in campos.items():
            setattr(contrato, campo, valor)
        for evento in eventos:
            database.add(EventoContrato(contrato_id=contrato_id, **evento))
        database.commit()
        database.refresh(contrato)
        return _como_dict(contrato)
    except Exception:
        database.rollback()
        logger.error("Falha ao atualizar contrato.", exc_info=True)
        raise
    finally:
        database.close()


# --- itens ------------------------------------------------------------------

def criar_item(contrato_id: UUID, campos: dict) -> dict:
    database = SessionLocal()
    try:
        item = ItemContrato(contrato_id=contrato_id, **campos)
        database.add(item)
        database.commit()
        database.refresh(item)
        return _como_dict(item)
    except Exception:
        database.rollback()
        logger.error("Falha ao criar item de contrato.", exc_info=True)
        raise
    finally:
        database.close()


def atualizar_item(contrato_id: UUID, item_id: int, campos: dict) -> dict | None:
    database = SessionLocal()
    try:
        item = _filho(database, ItemContrato, "item_id", contrato_id, item_id)
        if item is None:
            return None
        for campo, valor in campos.items():
            setattr(item, campo, valor)
        database.commit()
        database.refresh(item)
        return _como_dict(item)
    except Exception:
        database.rollback()
        logger.error("Falha ao atualizar item de contrato.", exc_info=True)
        raise
    finally:
        database.close()


def excluir_item(contrato_id: UUID, item_id: int) -> dict | None:
    """Apaga o item e devolve o que ele era, para o service registrar o evento."""
    database = SessionLocal()
    try:
        item = _filho(database, ItemContrato, "item_id", contrato_id, item_id)
        if item is None:
            return None
        antes = _como_dict(item)
        database.delete(item)
        database.commit()
        return antes
    except Exception:
        database.rollback()
        logger.error("Falha ao excluir item de contrato.", exc_info=True)
        raise
    finally:
        database.close()


def obter_item(contrato_id: UUID, item_id: int) -> dict | None:
    database = SessionLocal()
    try:
        item = _filho(database, ItemContrato, "item_id", contrato_id, item_id)
        return _como_dict(item) if item else None
    finally:
        database.close()


# --- contatos ---------------------------------------------------------------

def criar_contato(contrato_id: UUID, campos: dict) -> dict:
    database = SessionLocal()
    try:
        contato = ContatoContrato(contrato_id=contrato_id, **campos)
        database.add(contato)
        database.commit()
        database.refresh(contato)
        return _como_dict(contato)
    except Exception:
        database.rollback()
        logger.error("Falha ao criar contato de contrato.", exc_info=True)
        raise
    finally:
        database.close()


def atualizar_contato(contrato_id: UUID, contato_id: int, campos: dict) -> dict | None:
    database = SessionLocal()
    try:
        contato = _filho(
            database, ContatoContrato, "contato_id", contrato_id, contato_id
        )
        if contato is None:
            return None
        for campo, valor in campos.items():
            setattr(contato, campo, valor)
        database.commit()
        database.refresh(contato)
        return _como_dict(contato)
    except Exception:
        database.rollback()
        logger.error("Falha ao atualizar contato de contrato.", exc_info=True)
        raise
    finally:
        database.close()


# --- repactuações -----------------------------------------------------------

def criar_repactuacao(contrato_id: UUID, campos: dict) -> dict:
    """Cria a repactuação. Levanta IntegrityError se o ano já existe.

    O UNIQUE (contrato, ano_cct) do banco é a última palavra: checar antes e
    inserir depois deixa uma janela em que duas requisições passam as duas.
    """
    database = SessionLocal()
    try:
        repactuacao = Repactuacao(contrato_id=contrato_id, **campos)
        database.add(repactuacao)
        database.commit()
        database.refresh(repactuacao)
        return _como_dict(repactuacao)
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()


def atualizar_repactuacao(
    contrato_id: UUID, repactuacao_id: int, campos: dict
) -> dict | None:
    database = SessionLocal()
    try:
        repactuacao = _filho(
            database, Repactuacao, "repactuacao_id", contrato_id, repactuacao_id
        )
        if repactuacao is None:
            return None
        for campo, valor in campos.items():
            setattr(repactuacao, campo, valor)
        database.commit()
        database.refresh(repactuacao)
        return _como_dict(repactuacao)
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()


def ano_de_cct_usado(contrato_id: UUID, ano: int, repactuacao_id=None) -> bool:
    """Para o service recusar com 409 antes de tentar, com mensagem útil."""
    database = SessionLocal()
    try:
        consulta = database.query(Repactuacao.repactuacao_id).filter(
            Repactuacao.contrato_id == contrato_id, Repactuacao.ano_cct == ano
        )
        if repactuacao_id is not None:
            consulta = consulta.filter(Repactuacao.repactuacao_id != repactuacao_id)
        return consulta.first() is not None
    finally:
        database.close()


# --- eventos ----------------------------------------------------------------

def criar_evento(contrato_id: UUID, campos: dict) -> dict:
    database = SessionLocal()
    try:
        evento = EventoContrato(contrato_id=contrato_id, **campos)
        database.add(evento)
        database.commit()
        database.refresh(evento)
        return _como_dict(evento)
    except Exception:
        database.rollback()
        logger.error("Falha ao registrar evento de contrato.", exc_info=True)
        raise
    finally:
        database.close()


# --- avisos conferidos e notas ----------------------------------------------

def conferir_aviso(contrato_id: UUID, texto: str, por: str | None) -> dict:
    """Marca o AVISO como conferido. Repetir não é erro: devolve o existente.

    A identidade é (contrato, texto) — mudando o dado, muda o texto e o aviso
    reaparece sozinho.
    """
    database = SessionLocal()
    try:
        existente = (
            database.query(AvisoConferidoContrato)
            .filter(
                AvisoConferidoContrato.contrato_id == contrato_id,
                AvisoConferidoContrato.texto == texto,
            )
            .first()
        )
        if existente is not None:
            return _como_dict(existente)
        aviso = AvisoConferidoContrato(
            contrato_id=contrato_id, texto=texto, conferido_por=por
        )
        database.add(aviso)
        database.commit()
        database.refresh(aviso)
        return _como_dict(aviso)
    except IntegrityError:
        # Corrida com outra requisição no mesmo texto: o UNIQUE resolveu, e o
        # resultado desejado (está conferido) já vale.
        database.rollback()
        existente = (
            database.query(AvisoConferidoContrato)
            .filter(
                AvisoConferidoContrato.contrato_id == contrato_id,
                AvisoConferidoContrato.texto == texto,
            )
            .first()
        )
        if existente is None:
            raise
        return _como_dict(existente)
    except Exception:
        database.rollback()
        logger.error("Falha ao conferir aviso.", exc_info=True)
        raise
    finally:
        database.close()


def desconferir_aviso(contrato_id: UUID, aviso_id: int) -> bool:
    database = SessionLocal()
    try:
        removidos = database.execute(
            delete(AvisoConferidoContrato).where(
                AvisoConferidoContrato.aviso_id == aviso_id,
                AvisoConferidoContrato.contrato_id == contrato_id,
            )
        ).rowcount
        database.commit()
        return bool(removidos)
    except Exception:
        database.rollback()
        logger.error("Falha ao desfazer conferência de aviso.", exc_info=True)
        raise
    finally:
        database.close()


def listar_avisos_conferidos(contrato_id: UUID) -> list[dict]:
    database = SessionLocal()
    try:
        return [
            dict(linha)
            for linha in database.execute(
                select(
                    AvisoConferidoContrato.aviso_id,
                    AvisoConferidoContrato.texto,
                    AvisoConferidoContrato.conferido_por,
                    AvisoConferidoContrato.conferido_em,
                )
                .where(AvisoConferidoContrato.contrato_id == contrato_id)
                .order_by(AvisoConferidoContrato.conferido_em.desc())
            ).mappings().all()
        ]
    finally:
        database.close()


def conferir_nota(
    contrato_id: UUID, nota_id: int, conferida: bool, por: str | None
) -> dict | None:
    database = SessionLocal()
    try:
        nota = _filho(
            database, NotaImportacaoContrato, "nota_id", contrato_id, nota_id
        )
        if nota is None:
            return None
        nota.conferida = conferida
        nota.conferida_por = por if conferida else None
        nota.conferida_em = func.now() if conferida else None
        database.commit()
        database.refresh(nota)
        return _como_dict(nota)
    except Exception:
        database.rollback()
        logger.error("Falha ao conferir nota de importação.", exc_info=True)
        raise
    finally:
        database.close()


# --- listas de referência ---------------------------------------------------

def listar_referencias() -> dict:
    """Todas as listas de referência, para a tela de manutenção."""
    database = SessionLocal()
    try:
        saida = {}
        for tipo, (modelo, coluna_id, campos) in REFERENCIAS.items():
            colunas = [getattr(modelo, coluna_id)] + [
                getattr(modelo, campo) for campo in campos
            ]
            ordenar = modelo.nome if hasattr(modelo, "nome") else getattr(modelo, coluna_id)
            saida[tipo] = [
                dict(linha)
                for linha in database.execute(
                    select(*colunas).order_by(ordenar)
                ).mappings().all()
            ]
        return saida
    finally:
        database.close()


def criar_referencia(tipo: str, campos: dict) -> dict:
    modelo = REFERENCIAS[tipo][0]
    database = SessionLocal()
    try:
        registro = modelo(**campos)
        database.add(registro)
        database.commit()
        database.refresh(registro)
        return _como_dict(registro)
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()


def atualizar_referencia(tipo: str, registro_id: int, campos: dict) -> dict | None:
    modelo, coluna_id, _ = REFERENCIAS[tipo]
    database = SessionLocal()
    try:
        registro = (
            database.query(modelo)
            .filter(getattr(modelo, coluna_id) == registro_id)
            .first()
        )
        if registro is None:
            return None
        for campo, valor in campos.items():
            setattr(registro, campo, valor)
        database.commit()
        database.refresh(registro)
        return _como_dict(registro)
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()


def referencia_duplicada(tipo: str, campo: str, valor, registro_id=None) -> bool:
    """O nome (ou código) já existe em outro registro da mesma lista?"""
    modelo, coluna_id, _ = REFERENCIAS[tipo]
    database = SessionLocal()
    try:
        consulta = database.query(getattr(modelo, coluna_id)).filter(
            getattr(modelo, campo) == valor
        )
        if registro_id is not None:
            consulta = consulta.filter(getattr(modelo, coluna_id) != registro_id)
        return consulta.first() is not None
    finally:
        database.close()


# --- termos aditivos --------------------------------------------------------
#
# A vigência atual do contrato NÃO é gravada: ela é derivada do termo com maior
# `vigencia_fim` (regras.periodo_atual e vw_contratos_vigencia). Então gravar o
# termo JÁ move o período — diferente do sistema de origem, que copia as datas
# para colunas do contrato. O que ainda precisa de escrita no contrato é o
# limite de vigência da prorrogação excepcional, e é por isso que a função
# abaixo recebe `limite_vigencia`.

def proxima_sequencia(contrato_id: UUID) -> int:
    database = SessionLocal()
    try:
        maior = database.execute(
            select(func.max(TermoAditivo.sequencia)).where(
                TermoAditivo.contrato_id == contrato_id
            )
        ).scalar()
        return int(maior or 0) + 1
    finally:
        database.close()


def obter_termo(contrato_id: UUID, termo_id: int) -> dict | None:
    database = SessionLocal()
    try:
        termo = _filho(database, TermoAditivo, "termo_id", contrato_id, termo_id)
        return _como_dict(termo) if termo else None
    finally:
        database.close()


def sequencia_usada(contrato_id: UUID, sequencia: int, termo_id=None) -> bool:
    database = SessionLocal()
    try:
        consulta = database.query(TermoAditivo.termo_id).filter(
            TermoAditivo.contrato_id == contrato_id,
            TermoAditivo.sequencia == sequencia,
        )
        if termo_id is not None:
            consulta = consulta.filter(TermoAditivo.termo_id != termo_id)
        return consulta.first() is not None
    finally:
        database.close()


def gravar_termo(
    contrato_id: UUID,
    campos: dict,
    termo_id: int | None,
    limite_vigencia: date | None,
    eventos: list[dict],
) -> dict | None:
    """Grava o termo, o limite de vigência e os eventos, de uma vez.

    @param termo_id: None cria; preenchido altera o termo DESTE contrato.
    @param limite_vigencia: quando não é None, passa a valer no contrato — é o
                            efeito da prorrogação excepcional. O service decide
                            se há o que alargar; aqui só se grava.
    @return o termo gravado, ou None se o id não é deste contrato.
    """
    database = SessionLocal()
    try:
        if termo_id is None:
            termo = TermoAditivo(contrato_id=contrato_id, **campos)
            database.add(termo)
        else:
            termo = _filho(
                database, TermoAditivo, "termo_id", contrato_id, termo_id
            )
            if termo is None:
                return None
            for campo, valor in campos.items():
                setattr(termo, campo, valor)

        if limite_vigencia is not None:
            contrato = (
                database.query(Contratos)
                .filter(Contratos.contrato_id == contrato_id)
                .first()
            )
            if contrato is not None:
                contrato.limite_vigencia = limite_vigencia

        for evento in eventos:
            database.add(EventoContrato(contrato_id=contrato_id, **evento))

        database.commit()
        database.refresh(termo)
        return _como_dict(termo)
    except Exception:
        database.rollback()
        raise
    finally:
        database.close()
