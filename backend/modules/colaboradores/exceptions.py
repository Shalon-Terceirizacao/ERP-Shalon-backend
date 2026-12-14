"""Erros de domínio com mensagens públicas para o módulo de colaboradores."""


class ErroColaborador(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    mensagem = "Erro interno do servidor"

    def __init__(self, mensagem: str | None = None):
        super().__init__(mensagem if mensagem is not None else self.mensagem)


class ColaboradorNaoEncontrado(ErroColaborador):
    status_code = 404
    code = "RESOURCE_NOT_FOUND"
    mensagem = "Colaborador não encontrado"


class ParametroInvalido(ErroColaborador, ValueError):
    status_code = 400
    code = "INVALID_QUERY"
    mensagem = "Parâmetro inválido"


class ContaSemVinculo(ErroColaborador):
    """Conta autenticada que não corresponde a nenhum colaborador.

    É o caso das contas administrativas: elas consultam colaboradores por id
    ou CPF, não por /me. O vínculo vive em `conta_colaborador`.
    """

    status_code = 403
    code = "ACCOUNT_NOT_LINKED"
    mensagem = (
        "Esta conta não está vinculada a um colaborador. "
        "Procure o Departamento Pessoal"
    )
