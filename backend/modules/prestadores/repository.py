"""Acesso ao banco para prestadores de serviço.

Toda escrita é feita em transação própria: commit no sucesso, rollback em
qualquer falha. A violação do UNIQUE de CPF é traduzida para o erro de domínio
`PrestadorDuplicado`, de modo que o service não precise conhecer SQLAlchemy.
"""

from uuid import UUID

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import load_only

from core.db import SessionLocal
from core.logger import LoggerInfos
from core.models.prestador_servico import PrestadorServico
from modules.prestadores.exceptions import PrestadorDuplicado

logger = LoggerInfos("prestadores_repository")

# Colunas da listagem: dados de pagamento (chave_pix, nome_banco,
# conta_bancaria) e endereço ficam fora e só são lidos no detalhe.
_CAMPOS_LISTA = (
    PrestadorServico.prestador_id,
    PrestadorServico.nome_prestador,
    PrestadorServico.cpf,
    PrestadorServico.telefone,
    PrestadorServico.ativo,
    PrestadorServico.criado_em,
)


def _conflito_de_cpf(error: IntegrityError) -> bool:
    """True quando a IntegrityError veio do UNIQUE de CPF."""
    return "cpf" in str(getattr(error, "orig", error)).lower()


def listar(
    limit: int,
    offset: int,
    nome: str | None = None,
    cpf: str | None = None,
    ativo: bool | None = None,
) -> tuple[list[PrestadorServico], int]:
    """Página de prestadores (apenas colunas da listagem) e o total filtrado."""
    database = SessionLocal()
    try:
        query = database.query(PrestadorServico).options(
            load_only(*_CAMPOS_LISTA, raiseload=True)
        )
        if nome:
            query = query.filter(PrestadorServico.nome_prestador.ilike(f"%{nome}%"))
        if cpf:
            query = query.filter(PrestadorServico.cpf == cpf)
        if ativo is not None:
            query = query.filter(PrestadorServico.ativo.is_(ativo))

        total = query.with_entities(
            func.count(PrestadorServico.prestador_id)
        ).scalar() or 0
        registros = (
            query.order_by(
                PrestadorServico.nome_prestador.asc(),
                PrestadorServico.prestador_id.asc(),
            )
            .limit(limit)
            .offset(offset)
            .all()
        )
        return registros, total
    except SQLAlchemyError as error:
        logger.error("Falha ao listar prestadores (%s).", type(error).__name__)
        raise
    finally:
        database.close()


def obter_por_id(prestador_id: UUID) -> PrestadorServico | None:
    """Registro completo de um prestador pela chave primária."""
    database = SessionLocal()
    try:
        return database.get(PrestadorServico, prestador_id)
    except SQLAlchemyError as error:
        logger.error("Falha ao buscar prestador por id (%s).", type(error).__name__)
        raise
    finally:
        database.close()


def cpf_em_uso(cpf: str, ignorar_id: UUID | None = None) -> bool:
    """True se o CPF já pertence a outro prestador.

    `ignorar_id` exclui o próprio registro na edição, para que reenviar o
    mesmo CPF não seja tratado como conflito.
    """
    database = SessionLocal()
    try:
        query = database.query(PrestadorServico.prestador_id).filter(
            PrestadorServico.cpf == cpf
        )
        if ignorar_id is not None:
            query = query.filter(PrestadorServico.prestador_id != ignorar_id)
        return query.first() is not None
    except SQLAlchemyError as error:
        logger.error("Falha ao verificar CPF de prestador (%s).", type(error).__name__)
        raise
    finally:
        database.close()


def criar(dados: dict) -> PrestadorServico:
    """Insere um prestador já validado e devolve o registro gravado."""
    database = SessionLocal()
    try:
        prestador = PrestadorServico(**dados)
        database.add(prestador)
        database.commit()
        database.refresh(prestador)
        return prestador
    except IntegrityError as error:
        database.rollback()
        if _conflito_de_cpf(error):
            # CPF duplicado entre a verificação do service e o INSERT.
            raise PrestadorDuplicado() from error
        logger.error("Falha de integridade ao criar prestador.", exc_info=True)
        raise
    except Exception:
        database.rollback()
        logger.error("Falha ao criar prestador.", exc_info=True)
        raise
    finally:
        database.close()


def atualizar(prestador_id: UUID, dados: dict) -> PrestadorServico | None:
    """Aplica os campos já validados. Devolve None se o prestador não existe."""
    database = SessionLocal()
    try:
        prestador = database.get(PrestadorServico, prestador_id)
        if prestador is None:
            return None
        for campo, valor in dados.items():
            setattr(prestador, campo, valor)
        database.commit()
        database.refresh(prestador)
        return prestador
    except IntegrityError as error:
        database.rollback()
        if _conflito_de_cpf(error):
            raise PrestadorDuplicado() from error
        logger.error("Falha de integridade ao atualizar prestador.", exc_info=True)
        raise
    except Exception:
        database.rollback()
        logger.error("Falha ao atualizar prestador.", exc_info=True)
        raise
    finally:
        database.close()
