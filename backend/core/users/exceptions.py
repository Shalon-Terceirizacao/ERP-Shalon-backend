"""Erros do login com mensagens públicas e um motivo interno para diagnóstico.

`code`/`mensagem` vão para o cliente. `motivo` vai para o log (e para a
resposta somente com DEBUG=true): não revelar ao cliente se um e-mail existe.
"""


class ErroLogin(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    mensagem = "Erro interno do servidor"

    def __init__(self, motivo: str | None = None, mensagem: str | None = None):
        self.motivo = motivo or self.code
        super().__init__(mensagem or self.mensagem)


class DadosLoginInvalidos(ErroLogin):
    status_code = 400
    code = "INVALID_REQUEST"
    mensagem = "Dados de login inválidos"


class CredenciaisInvalidas(ErroLogin):
    # Conta inexistente e senha errada têm a mesma resposta (evita enumeração).
    status_code = 401
    code = "INVALID_CREDENTIALS"
    mensagem = "E-mail ou senha inválidos"


class ContaInativa(ErroLogin):
    status_code = 403
    code = "ACCOUNT_INACTIVE"
    mensagem = "Conta desativada. Procure o administrador do sistema"


class PerfilNaoVinculado(ErroLogin):
    status_code = 403
    code = "USER_PROFILE_MISSING"
    mensagem = (
        "Conta sem perfil de usuário vinculado (tabela usuarios). "
        "Procure o administrador do sistema"
    )


class BancoIndisponivel(ErroLogin):
    status_code = 503
    code = "DATABASE_UNAVAILABLE"
    mensagem = "Serviço temporariamente indisponível. Tente novamente em instantes"


# --- Ativação de conta de colaborador (app mobile) --------------------------
#
# Qualquer divergência com o cadastro responde IdentidadeNaoConfere, com a
# mesma mensagem: o motivo específico (CPF ausente, nascimento ou e-mail
# diferente) fica no log e só vai ao cliente com DEBUG=true, para que a rota
# não sirva de oráculo de quais CPFs existem.


class DadosAtivacaoInvalidos(ErroLogin):
    status_code = 400
    code = "INVALID_REQUEST"
    mensagem = "Dados de ativação inválidos"


class IdentidadeNaoConfere(ErroLogin):
    status_code = 422
    code = "IDENTITY_MISMATCH"
    mensagem = (
        "Não foi possível validar os dados informados com o cadastro. "
        "Procure o Departamento Pessoal"
    )


class ContaJaExiste(ErroLogin):
    status_code = 409
    code = "ACCOUNT_ALREADY_EXISTS"
    mensagem = "Já existe uma conta para este colaborador. Use a opção de entrar"


class PerfilColaboradorAusente(ErroLogin):
    # A migration 004 insere tipo_usuario (5, 'colaborador'); sem ela a FK
    # fk_tipo_usuario recusaria o INSERT em usuarios.
    status_code = 500
    code = "ROLE_NOT_CONFIGURED"
    mensagem = "Perfil de colaborador não configurado. Procure o administrador do sistema"
