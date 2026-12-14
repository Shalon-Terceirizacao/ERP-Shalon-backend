"""Consultas de resumo do dashboard operacional (somente leitura).

As datas de corte são calculadas na camada de serviço e passadas como
parâmetros vinculados, para não depender de funções de data específicas do
PostgreSQL e manter as consultas portáveis (inclusive nos testes em SQLite).
"""

from datetime import date

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from core.db import SessionLocal
from core.logger import LoggerInfos
from core.models.colaboradores import Colaborador
from core.models.operacional import Alocacao, FeriasColaborador, PostoTrabalho, Substituicao

logger = LoggerInfos("dashboard_repository")

# Vocabulário definido por CHECK constraint no banco (não inventar valores).
SITUACAO_ATIVO = "Ativo"
FERIAS_STATUS_CANCELADA = "CANCELADA"
SUBSTITUICAO_EM_ANDAMENTO = "EM_ANDAMENTO"


def contar_colaboradores_ativos() -> int:
    db = SessionLocal()
    try:
        return db.query(func.count(Colaborador.colaborador_id)).filter(
            func.lower(Colaborador.situacao) == "ativo",
            Colaborador.data_demissao.is_(None),
        ).scalar() or 0
    except SQLAlchemyError as error:
        logger.error("Dashboard: falha ao contar colaboradores ativos (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def contar_ferias_no_periodo(inicio: date, fim: date) -> int:
    """Férias que se sobrepõem ao intervalo [inicio, fim], exceto canceladas."""
    db = SessionLocal()
    try:
        return db.query(func.count(FeriasColaborador.ferias_id)).filter(
            FeriasColaborador.data_inicio <= fim,
            FeriasColaborador.data_fim >= inicio,
            FeriasColaborador.status_ferias != FERIAS_STATUS_CANCELADA,
        ).scalar() or 0
    except SQLAlchemyError as error:
        logger.error("Dashboard: falha ao contar férias do mês (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def contar_substituicoes_em_andamento() -> int:
    """Substituições com status EM_ANDAMENTO (valor definido por CHECK no banco)."""
    db = SessionLocal()
    try:
        return db.query(func.count(Substituicao.substituicao_id)).filter(
            Substituicao.status_substituicao == SUBSTITUICAO_EM_ANDAMENTO,
        ).scalar() or 0
    except SQLAlchemyError as error:
        logger.error("Dashboard: falha ao contar substituições vigentes (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def contar_proximas_ferias(inicio: date, fim: date) -> int:
    db = SessionLocal()
    try:
        return db.query(func.count(FeriasColaborador.ferias_id)).filter(
            FeriasColaborador.data_inicio >= inicio,
            FeriasColaborador.data_inicio <= fim,
            FeriasColaborador.status_ferias != FERIAS_STATUS_CANCELADA,
        ).scalar() or 0
    except SQLAlchemyError as error:
        logger.error("Dashboard: falha ao contar próximas férias (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def listar_proximas_ferias(inicio: date, fim: date, limite: int) -> list[dict]:
    """Lista de destaque; o posto/local vem da alocação vigente (pode ser nulo)."""
    db = SessionLocal()
    try:
        # Subconsulta escalar: nome do posto da alocação que cobre a data de início.
        posto_sub = (
            select(PostoTrabalho.nome_posto)
            .select_from(Alocacao)
            .join(PostoTrabalho, PostoTrabalho.posto_id == Alocacao.posto_id)
            .where(
                Alocacao.colaborador_id == FeriasColaborador.colaborador_id,
                Alocacao.data_inicio <= FeriasColaborador.data_inicio,
                or_(Alocacao.data_fim.is_(None), Alocacao.data_fim >= FeriasColaborador.data_inicio),
            )
            .order_by(Alocacao.data_inicio.desc())
            .limit(1)
            .correlate(FeriasColaborador)
            .scalar_subquery()
        )
        linhas = db.query(
            FeriasColaborador.ferias_id,
            Colaborador.nome,
            FeriasColaborador.data_inicio,
            FeriasColaborador.data_fim,
            posto_sub.label("posto"),
        ).join(
            Colaborador, Colaborador.colaborador_id == FeriasColaborador.colaborador_id,
        ).filter(
            FeriasColaborador.data_inicio >= inicio,
            FeriasColaborador.data_inicio <= fim,
            FeriasColaborador.status_ferias != FERIAS_STATUS_CANCELADA,
        ).order_by(
            FeriasColaborador.data_inicio.asc(), FeriasColaborador.ferias_id.asc(),
        ).limit(limite).all()
        return [
            {
                "ferias_id": linha.ferias_id,
                "colaborador": linha.nome,
                "posto": linha.posto,
                "data_inicio": linha.data_inicio.isoformat(),
                "data_fim": linha.data_fim.isoformat(),
            }
            for linha in linhas
        ]
    except SQLAlchemyError as error:
        logger.error("Dashboard: falha ao listar próximas férias (%s).", type(error).__name__)
        raise
    finally:
        db.close()
