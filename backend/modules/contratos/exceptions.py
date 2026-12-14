"""Erros de domínio com mensagens públicas para o módulo de contratos.

Cada classe carrega o status HTTP e o código que a rota devolve, para o
handler do blueprint não precisar conhecer caso nenhum.
"""


class ErroContrato(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    mensagem = "Erro interno do servidor"

    def __init__(self, mensagem: str | None = None):
        super().__init__(mensagem if mensagem is not None else self.mensagem)


class ContratoNaoEncontrado(ErroContrato):
    status_code = 404
    code = "RESOURCE_NOT_FOUND"
    mensagem = "Contrato não encontrado"


class OrgaoNaoEncontrado(ErroContrato):
    status_code = 404
    code = "ORGAO_NOT_FOUND"
    mensagem = "Órgão não encontrado"


class ParametroInvalido(ErroContrato, ValueError):
    status_code = 400
    code = "INVALID_PAYLOAD"
    mensagem = "Dados inválidos"


class ContratoDuplicado(ErroContrato):
    status_code = 409
    code = "CONFLICT"
    mensagem = "Já existe um contrato com este número para o órgão informado"


# --- registros filhos do contrato -------------------------------------------

class RegistroNaoEncontrado(ErroContrato):
    """Item, contato, repactuação, termo, nota ou aviso inexistente.

    Vale também para o registro que existe mas pertence a OUTRO contrato: a
    resposta é a mesma, para a URL não revelar a existência de registro alheio.
    """

    status_code = 404
    code = "RESOURCE_NOT_FOUND"
    mensagem = "Registro não encontrado neste contrato"


class RepactuacaoDuplicada(ErroContrato):
    status_code = 409
    code = "CONFLICT"
    mensagem = "Já existe repactuação para este ano de CCT — edite a existente"


class ReferenciaDuplicada(ErroContrato):
    status_code = 409
    code = "CONFLICT"
    mensagem = "Já existe um registro com este nome"


class ReferenciaEmUso(ErroContrato):
    status_code = 409
    code = "CONFLICT"
    mensagem = "Registro em uso por algum contrato"


class PeriodoSobreposto(ErroContrato):
    """O período do termo invade o período de outro termo do mesmo contrato.

    `excl_termo_periodo` garante isso no banco. A prorrogação normal começa no
    dia seguinte ao fim do período anterior; sobreposição é quase sempre erro
    de digitação de data.
    """

    status_code = 409
    code = "CONFLICT"
    mensagem = (
        "O período informado se sobrepõe ao de outro termo deste contrato. "
        "A prorrogação começa depois do fim do período anterior."
    )


class SequenciaDuplicada(ErroContrato):
    status_code = 409
    code = "CONFLICT"
    mensagem = "Já existe termo com esta sequência neste contrato"


class AvisoNaoCalculado(ErroContrato):
    """Tentativa de conferir um texto que as regras não produzem agora.

    Dar por conferido um aviso que não existe deixaria lixo na tabela, e o
    aviso real continuaria aparecendo. 422 e não 400: o formato do pedido está
    certo, o conteúdo é que não corresponde ao estado do contrato.
    """

    status_code = 422
    code = "UNPROCESSABLE_ENTITY"
    mensagem = (
        "Este texto não corresponde a nenhum AVISO calculado para o contrato "
        "agora. Recarregue as divergências."
    )


class ErroNaoEhAviso(ErroContrato):
    status_code = 422
    code = "UNPROCESSABLE_ENTITY"
    mensagem = "ERRO não pode ser dado por conferido — corrija o cadastro"
