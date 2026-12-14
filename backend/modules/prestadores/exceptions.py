"""Erros de domínio com mensagens públicas para o módulo de prestadores."""


class ErroPrestador(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    mensagem = "Erro interno do servidor"

    def __init__(self, mensagem: str | None = None):
        super().__init__(mensagem if mensagem is not None else self.mensagem)


class PrestadorNaoEncontrado(ErroPrestador):
    status_code = 404
    code = "RESOURCE_NOT_FOUND"
    mensagem = "Prestador de serviço não encontrado"


class ParametroInvalido(ErroPrestador, ValueError):
    """Query string ou parâmetro de URL inválido."""

    status_code = 400
    code = "INVALID_QUERY"
    mensagem = "Parâmetro inválido"


class DadosInvalidos(ErroPrestador, ValueError):
    """Corpo da requisição inválido."""

    status_code = 400
    code = "INVALID_PAYLOAD"
    mensagem = "Dados inválidos"


class PrestadorDuplicado(ErroPrestador):
    status_code = 409
    code = "CONFLICT"
    mensagem = "Já existe um prestador de serviço com este CPF"
