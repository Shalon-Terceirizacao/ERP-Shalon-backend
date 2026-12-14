from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import load_only

from core.db import SessionLocal
from core.logger import LoggerInfos
from core.models.colaboradores import Colaborador
from core.models.conta_colaborador import ContaColaborador

logger = LoggerInfos("colaboradores_repository")

# Colunas exibidas na listagem: evita carregar as 43 colunas do registro.
_CAMPOS_LISTA = (
    Colaborador.colaborador_id,
    Colaborador.nome,
    Colaborador.cpf,
    Colaborador.telefone,
    Colaborador.data_nascimento,
    # `departamento` é a lotação preenchida (6964 de 6967); `centro_de_custo`
    # continua na lista por compatibilidade, mas está 100% nulo no banco.
    Colaborador.departamento,
    Colaborador.centro_de_custo,
    Colaborador.tipo_contrato,
    Colaborador.cargo,
    Colaborador.data_admissao,
    # data_demissao e situacao alimentam o campo derivado "ativo" da listagem.
    Colaborador.data_demissao,
    Colaborador.situacao,
)


def contar_colaboradores() -> int:
    """Retorna a quantidade total de registros na tabela colaboradores."""
    db = SessionLocal()
    try:
        return db.query(func.count(Colaborador.colaborador_id)).scalar() or 0
    except SQLAlchemyError as error:
        logger.error("Falha ao contar colaboradores (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def obter_por_cpf(formatos_cpf: list[str]) -> Colaborador | None:
    """Busca um colaborador cujo CPF corresponda a um dos formatos informados.

    Recebe o CPF com e sem máscara para funcionar independentemente de como
    o valor foi gravado, mantendo a comparação por igualdade (usa índice).
    """
    db = SessionLocal()
    try:
        return db.query(Colaborador).filter(
            Colaborador.cpf.in_(formatos_cpf),
        ).order_by(Colaborador.colaborador_id.asc()).first()
    except SQLAlchemyError as error:
        logger.error("Falha ao buscar colaborador por CPF (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def obter_por_id(colaborador_id: int) -> Colaborador | None:
    """Busca o registro completo de um colaborador pela chave primária."""
    db = SessionLocal()
    try:
        return db.get(Colaborador, colaborador_id)
    except SQLAlchemyError as error:
        logger.error("Falha ao buscar colaborador por id (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def listar_colaboradores(
    limit: int,
    offset: int,
    nome: str | None = None,
    departamento: str | None = None,
) -> tuple[list[Colaborador], int]:
    """Página de colaboradores (apenas colunas da listagem), com filtros opcionais.

    `departamento` é comparado por conteúdo (ILIKE parcial) de propósito: boa
    parte dos valores gravados embute o número do contrato
    ('PREF SINOP 057/2025'), então busca exata não serve na prática.
    """
    db = SessionLocal()
    try:
        query = db.query(Colaborador).options(load_only(*_CAMPOS_LISTA, raiseload=True))
        if nome:
            query = query.filter(Colaborador.nome.ilike(f"%{nome}%"))
        if departamento:
            query = query.filter(Colaborador.departamento.ilike(f"%{departamento}%"))
        total = query.with_entities(func.count(Colaborador.colaborador_id)).scalar() or 0
        registros = query.order_by(
            Colaborador.nome.asc(), Colaborador.colaborador_id.asc(),
        ).limit(limit).offset(offset).all()
        return registros, total
    except SQLAlchemyError as error:
        logger.error("Falha ao listar colaboradores (%s).", type(error).__name__)
        raise
    finally:
        db.close()


# Perfil do próprio colaborador (/me): dados pessoais, contato, endereço e
# vínculo. Salário, benefícios, dados bancários, observações internas e campos
# de auditoria ficam fora e não são lidos do banco.
_CAMPOS_PERFIL = (
    Colaborador.colaborador_id,
    Colaborador.nome,
    Colaborador.cpf,
    Colaborador.rg,
    Colaborador.data_nascimento,
    Colaborador.sexo,
    Colaborador.estado_civil,
    Colaborador.nacionalidade,
    Colaborador.email,
    Colaborador.telefone,
    Colaborador.cep,
    Colaborador.logradouro,
    Colaborador.numero,
    Colaborador.complemento,
    Colaborador.bairro,
    Colaborador.cidade,
    Colaborador.estado,
    Colaborador.cargo,
    Colaborador.departamento,
    Colaborador.centro_de_custo,
    Colaborador.tipo_contrato,
    Colaborador.carga_horaria_semanal,
    Colaborador.data_admissao,
    Colaborador.data_demissao,
    Colaborador.situacao,
    Colaborador.contato_emergencia_nome,
    Colaborador.contato_emergencia_telefone,
    Colaborador.contato_emergencia_parentesco,
)


def obter_colaborador_da_conta(conta_id) -> int | None:
    """colaborador_id vinculado à conta autenticada, ou None se não houver.

    O vínculo é 1:1 (`conta_colaborador.colaborador_id` é UNIQUE) e é a única
    origem aceitável da identidade do colaborador: nunca um id vindo do cliente.
    """
    db = SessionLocal()
    try:
        return db.query(ContaColaborador.colaborador_id).filter(
            ContaColaborador.conta_id == conta_id,
        ).scalar()
    except SQLAlchemyError as error:
        logger.error("Falha ao resolver vínculo da conta (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def obter_perfil(colaborador_id: int) -> Colaborador | None:
    """Carrega apenas as colunas do perfil próprio, sem salário nem banco."""
    db = SessionLocal()
    try:
        return db.query(Colaborador).options(
            load_only(*_CAMPOS_PERFIL, raiseload=True),
        ).filter(Colaborador.colaborador_id == colaborador_id).first()
    except SQLAlchemyError as error:
        logger.error("Falha ao buscar perfil do colaborador (%s).", type(error).__name__)
        raise
    finally:
        db.close()


def listar_departamentos() -> list[tuple[str, int]]:
    """(departamento, quantidade de colaboradores), do maior para o menor.

    Alimenta o filtro da tela: são 135 valores distintos, não dá para o cliente
    descobrir sozinho o que existe. Agrupa pelo valor gravado, sem normalizar —
    os nomes já estão consistentes quanto a caixa e espaço no banco.
    """
    db = SessionLocal()
    try:
        return [
            (nome, total)
            for nome, total in db.query(
                Colaborador.departamento,
                func.count(Colaborador.colaborador_id),
            )
            .filter(
                Colaborador.departamento.isnot(None),
                Colaborador.departamento != "",
            )
            .group_by(Colaborador.departamento)
            .order_by(func.count(Colaborador.colaborador_id).desc(),
                      Colaborador.departamento.asc())
            .all()
        ]
    except SQLAlchemyError as error:
        logger.error("Falha ao listar departamentos (%s).", type(error).__name__)
        raise
    finally:
        db.close()
