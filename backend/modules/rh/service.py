from typing import TYPE_CHECKING
from uuid import UUID

from modules.rh import repository as rh_repository
from modules.rh.dtos import ContraChequeMetadadosDTO
from modules.rh.exceptions import (
    ContraChequeNaoEncontrado,
    ParametroInvalido,
    PermissaoNegada,
)

if TYPE_CHECKING:
    from core.models.contracheques import contracheques


def _obter_acesso(conta_id: str) -> tuple[bool, int | None]:
    try:
        identidade = UUID(conta_id)
    except (ValueError, TypeError, AttributeError) as error:
        raise PermissaoNegada() from error
    acesso = rh_repository.obter_acesso_contracheque(identidade)
    if acesso is None:
        raise PermissaoNegada()
    return acesso


def validar_acesso_contracheque(conta_id: str, colaborador_id: int) -> bool:
    """Autoriza administrador ativo ou a conta ativa vinculada ao colaborador."""
    administrador, vinculado = _obter_acesso(conta_id)
    if administrador or (vinculado is not None and vinculado == colaborador_id):
        return True
    raise PermissaoNegada()


def resolver_colaborador_contracheque(conta_id: str) -> int | None:
    """Sem filtro: admin consulta todos; os demais ficam restritos ao próprio."""
    administrador, vinculado = _obter_acesso(conta_id)
    if administrador:
        return None
    if vinculado is None:
        raise PermissaoNegada()
    return vinculado





def get_contra_cheque_by_colaborador_e_vigencia_service(colaborador_id: int, vigencia_mes: int, vigencia_ano: int):
    """
       Function to retrieve the data of contra cheques from database,
       this function should only call the repository function.
    """

    return rh_repository.get_contra_cheque_by_colaborador_e_vigencia_repo(colaborador_id, vigencia_mes, vigencia_ano)



def get_contra_cheque(colaborador_id: int) -> list["contracheques"]:
    """Retorna a lista de models com metadados fornecida pelo repository."""
    return rh_repository.get_contra_cheque(colaborador_id)


def listar_contra_cheques(
    conta_id: str,
    colaborador_id: int | None = None,
    mes: int | None = None,
    ano: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """Serializa a página de metadados, sem expor o PDF ou JSONB arbitrário."""
    if colaborador_id is None:
        colaborador_id = resolver_colaborador_contracheque(conta_id)
    else:
        validar_acesso_contracheque(conta_id, colaborador_id)
    models, total = rh_repository.listar_contra_cheques(
        colaborador_id=colaborador_id, mes=mes, ano=ano,
        limit=limit, offset=offset,
    )
    return {
        "success": True,
        "data": [ContraChequeMetadadosDTO.from_model(model).to_dict() for model in models],
        "message": "Registros encontrados" if models else "Nenhum contracheque encontrado",
        "pagination": {
            "page": offset // limit + 1 if offset % limit == 0 else None,
            "per_page": limit,
            "total": total,
            "pages": (total + limit - 1) // limit,
            "limit": limit,
            "offset": offset,
            "next": offset + limit if offset + limit < total else None,
            "prev": min(max(0, offset - limit), ((total - 1) // limit) * limit)
            if offset > 0 and total > 0 else None,
        },
    }


def obter_pdf_contracheque(conta_id: str, contra_cheque_id: str) -> tuple[bytes, str]:
    """Devolve (bytes do PDF, nome do arquivo) após autorizar o acesso.

    A ordem importa: primeiro descobre de quem é o documento e autoriza, só
    depois carrega o BYTEA. Assim uma tentativa negada nunca lê o arquivo.

    O nome do arquivo é montado a partir da competência, e não do
    `metadados->>'nome_arquivo'` gravado no banco: valor vindo de dados não é
    colocado em cabeçalho HTTP.
    """
    try:
        identidade = UUID(str(contra_cheque_id))
    except (ValueError, TypeError, AttributeError) as error:
        raise ParametroInvalido("contra_cheque_id deve ser um UUID") from error

    competencia = rh_repository.obter_competencia_do_contracheque(identidade)
    if competencia is None:
        raise ContraChequeNaoEncontrado()
    colaborador_id, mes, ano = competencia

    validar_acesso_contracheque(conta_id, colaborador_id)

    pdf = rh_repository.get_pdf_by_id(identidade)
    if pdf is None:
        raise ContraChequeNaoEncontrado("Contracheque sem arquivo PDF")
    return pdf, f"contracheque_{ano:04d}-{mes:02d}.pdf"
