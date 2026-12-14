"""Erros de domínio com mensagens públicas para o módulo de contra-cheques."""


class ErroContraCheque(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    mensagem = "Erro interno do servidor"

    def __init__(self, mensagem: str | None = None):
        super().__init__(mensagem if mensagem is not None else self.mensagem)


class ContraChequeNaoEncontrado(ErroContraCheque):
    status_code = 404
    code = "CONTRACHEQUE_NOT_FOUND"
    mensagem = "Contracheque não encontrado"


class PermissaoNegada(ErroContraCheque, PermissionError):
    status_code = 403
    code = "FORBIDDEN"
    mensagem = "Usuário sem permissão para acessar este contracheque"


class ParametroInvalido(ErroContraCheque, ValueError):
    status_code = 400
    code = "INVALID_QUERY"
    mensagem = "Parâmetro inválido"
