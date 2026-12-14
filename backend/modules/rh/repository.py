from typing import Any, cast
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import QueryableAttribute, load_only

from core.db import SessionLocal
from core.logger import LoggerInfos
from core.models.conta_colaborador import ContaColaborador
from core.models.contas import Conta
from core.models.contracheques import contracheques
from core.models.users import Users

logger = LoggerInfos("contracheques_repository")


def get_pdf_by_id(contra_cheque_id: UUID | str) -> bytes | None:
    """Busca apenas BYTEA por UUID; ausente/NULL retorna None.

    UUID malformado levanta ValueError antes de abrir sessão. Esta consulta
    interna deve ser chamada somente após a autorização na camada de serviço.
    """
    identidade = UUID(str(contra_cheque_id))
    db = SessionLocal()
    try:
        pdf = db.query(contracheques.pdf).filter(
            contracheques.contra_cheque_id == identidade,
        ).scalar()
        return bytes(pdf) if pdf is not None else None
    except SQLAlchemyError as error:
        logger.error("Falha ao buscar PDF de contra-cheque (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def obter_acesso_contracheque(conta_id: UUID) -> tuple[bool, int | None] | None:
    """Retorna (administrador, colaborador vinculado) para uma conta ativa.

    Conta inexistente, sem usuário ou com perfis conflitantes não é autorizada.
    Não consulta senha, dados pessoais ou conteúdo dos documentos.
    """
    db = SessionLocal()
    try:
        perfis = db.query(Users.tipo_id).join(
            Conta, Users.conta_id == Conta.conta_id,
        ).filter(Conta.conta_id == conta_id, Conta.ativo.is_(True)).distinct().limit(2).all()
        if len(perfis) != 1:
            return None
        if perfis[0][0] == 1:
            return True, None
        colaborador_id = db.query(ContaColaborador.colaborador_id).filter(
            ContaColaborador.conta_id == conta_id,
        ).scalar()
        return False, colaborador_id
    except SQLAlchemyError as error:
        logger.error("Falha ao verificar acesso a contra-cheques (%s).", type(error).__name__)
        raise
    finally:
        db.close()


# O model legado anota Column, mas os atributos da classe são instrumentados.
_CAMPOS_METADADOS = cast(tuple[QueryableAttribute[Any], ...], (
    contracheques.contra_cheque_id,
    contracheques.colaborador_id,
    contracheques.vigencia_mes,
    contracheques.vigencia_ano,
    contracheques.metadados,
))

# A competência no banco é formada por dois inteiros, não por uma data/string.
_ORDEM_COMPETENCIA = (
    contracheques.vigencia_ano.desc(),
    contracheques.vigencia_mes.desc(),
    contracheques.contra_cheque_id.asc(),
)




def get_contra_cheque_by_colaborador_e_vigencia_repo(colaborador_id: int, vigencia_mes: int, vigencia_ano: int) -> list[contracheques]:
    """Retorna models com metadados da competência, sem carregar o PDF."""
    db = SessionLocal()
    try:
        result = db.query(contracheques).options(load_only(
            *_CAMPOS_METADADOS,
            raiseload=True,
        )).filter(
            contracheques.colaborador_id == colaborador_id,
            contracheques.vigencia_mes == vigencia_mes,
            contracheques.vigencia_ano == vigencia_ano
        ).order_by(*_ORDEM_COMPETENCIA).all()
        return result
    except SQLAlchemyError as e:
        logger.error("Falha ao consultar contra-cheques por competência (%s).", type(e).__name__)
        raise
    finally:
        db.close()


def get_contra_cheque(colaborador_id: int) -> list[contracheques]:
    """Retorna models com metadados do colaborador, sem carregar o PDF."""

    db = SessionLocal()
    try:
        result = db.query(contracheques).options(load_only(
            *_CAMPOS_METADADOS,
            raiseload=True,
        )).filter_by(colaborador_id=colaborador_id).order_by(*_ORDEM_COMPETENCIA).all()
        if not result:
            logger.info("Não encontrado contra-cheque para o colaborador que foi informado.")
            return []
        else:
            logger.info("contra-cheque encontrado com sucesso.")
            return result
    except SQLAlchemyError as e:
        logger.error("Falha ao listar contra-cheques (%s).", type(e).__name__)
        raise
    finally:
        db.close()


def listar_contra_cheques(
    colaborador_id: int | None = None,
    mes: int | None = None,
    ano: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[contracheques], int]:
    """Consulta paginada de metadados com filtros independentes."""
    db = SessionLocal()
    try:
        query = db.query(contracheques).options(load_only(
            *_CAMPOS_METADADOS, raiseload=True,
        ))
        if colaborador_id is not None:
            query = query.filter(contracheques.colaborador_id == colaborador_id)
        if mes is not None:
            query = query.filter(contracheques.vigencia_mes == mes)
        if ano is not None:
            query = query.filter(contracheques.vigencia_ano == ano)
        # Contagem por ID evita que a subconsulta de COUNT inclua o PDF.
        total = query.with_entities(contracheques.contra_cheque_id).count()
        results = query.order_by(*_ORDEM_COMPETENCIA).limit(limit).offset(offset).all()
        return results, total
    except SQLAlchemyError as error:
        logger.error("Falha na consulta paginada de contra-cheques (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def obter_competencia_do_contracheque(
    contra_cheque_id: UUID,
) -> tuple[int, int, int] | None:
    """(colaborador_id, vigencia_mes, vigencia_ano) do contra-cheque, sem o PDF.

    Serve para autorizar o download ANTES de carregar o BYTEA: a camada de
    serviço precisa saber de quem é o documento sem trazer o arquivo.
    """
    db = SessionLocal()
    try:
        registro = db.query(
            contracheques.colaborador_id,
            contracheques.vigencia_mes,
            contracheques.vigencia_ano,
        ).filter(contracheques.contra_cheque_id == contra_cheque_id).first()
        return tuple(registro) if registro is not None else None
    except SQLAlchemyError as error:
        logger.error("Falha ao buscar competência do contra-cheque (%s).", type(error).__name__)
        raise
    finally:
        db.close()
