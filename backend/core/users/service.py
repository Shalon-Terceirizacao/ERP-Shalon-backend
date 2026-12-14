from datetime import date

import bcrypt
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from core.auth import generate_token
from core.logger import LoggerInfos
from core.users import repository as user_repository
from core.users.exceptions import (
    BancoIndisponivel,
    ContaInativa,
    ContaJaExiste,
    CredenciaisInvalidas,
    DadosAtivacaoInvalidos,
    DadosLoginInvalidos,
    IdentidadeNaoConfere,
    PerfilColaboradorAusente,
    PerfilNaoVinculado,
)
from core.validadores import formatos_cpf, normalizar_cpf

logger = LoggerInfos("users_service")


def create_user(username: str, email: str, password: str, role: int, recovery_email: str) -> dict:
    """
    Function used to register a new user and associated account.
    @param username: str
    @param email: str
    @param password: str
    @param role: int
    @param recovery_email: str
    @return dict with created account and user data
    """
    return user_repository.create_conta(username, email, password, role, recovery_email)



# 5 = colaborador: perfil das contas criadas pelo app mobile (migration 004).
# Divergência conhecida: tipo_usuario grava 2 como "rh" e 3 como "operacional".
ROLES = {1: "admin", 2: "gerencia", 3: "usuario", 5: "colaborador"}
EMAIL_MAX = 254
SENHA_MAX = 72  # limite do bcrypt

# Hash de valor aleatório descartado: usado quando o e-mail não existe, para que
# o tempo de resposta não revele se a conta existe.
_HASH_FICTICIO = b"$2b$12$ZWkpeu07g6svkILj36IcxefQYO2cz6g.mvR2tW2H05rkXuHSvKyFa"


def _mascarar_email(email: str) -> str:
    usuario, _, dominio = email.partition("@")
    return f"{usuario[:2]}***@{dominio}" if dominio else "***"


def validar_dados_login(data) -> tuple[str, str]:
    """Valida o corpo JSON do login e retorna (email, senha)."""
    if not isinstance(data, dict):
        raise DadosLoginInvalidos(
            "INVALID_JSON",
            "Corpo da requisição deve ser um JSON com os campos email e password "
            "(envie o header Content-Type: application/json)",
        )
    faltando = [campo for campo in ("email", "password") if campo not in data]
    if faltando:
        raise DadosLoginInvalidos("MISSING_FIELDS", f"Campos obrigatórios ausentes: {', '.join(faltando)}")
    email, senha = data["email"], data["password"]
    if not isinstance(email, str) or not isinstance(senha, str):
        raise DadosLoginInvalidos("INVALID_TYPE", "Os campos email e password devem ser texto")
    email = email.strip()
    if not email or not senha:
        raise DadosLoginInvalidos("EMPTY_FIELDS", "Os campos email e password não podem estar vazios")
    if len(email) > EMAIL_MAX or "@" not in email:
        raise DadosLoginInvalidos("INVALID_EMAIL", "E-mail em formato inválido")
    if len(senha.encode("utf-8")) > SENHA_MAX:
        raise DadosLoginInvalidos("PASSWORD_TOO_LONG", f"A senha deve ter no máximo {SENHA_MAX} bytes")
    return email, senha


def _senha_confere(senha: str, hash_salvo: str | None, conta_id: str) -> bool:
    try:
        return bcrypt.checkpw(senha.encode("utf-8"), (hash_salvo or "").encode("utf-8"))
    except ValueError:
        # Senha gravada sem bcrypt (ex.: texto puro inserido direto no banco).
        logger.error("Login: hash de senha inválido na conta %s (não é bcrypt).", conta_id)
        return False


def login_user(email: str, password: str) -> dict:
    """Autentica por e-mail e senha e retorna o token JWT.

    Levanta ErroLogin com `motivo` detalhado para o log; ao cliente, conta
    inexistente e senha errada retornam a mesma resposta.
    """
    mascarado = _mascarar_email(email)
    try:
        contas = user_repository.buscar_credenciais_por_email(email)
    except SQLAlchemyError as error:
        logger.error("Login: falha de banco ao buscar conta (%s).", type(error).__name__)
        raise BancoIndisponivel("DATABASE_ERROR") from error

    if not contas:
        bcrypt.checkpw(password.encode("utf-8"), _HASH_FICTICIO)
        logger.warning("Login negado [ACCOUNT_NOT_FOUND] email=%s: nenhuma conta com esse e-mail (coluna conta.email).", mascarado)
        raise CredenciaisInvalidas("ACCOUNT_NOT_FOUND")
    if len(contas) > 1:
        logger.warning("Login: %s contas com o mesmo e-mail %s; conta.email deveria ser única.", len(contas), mascarado)

    conta = next((c for c in contas if _senha_confere(password, c["password"], c["conta_id"])), None)
    if conta is None:
        motivo = "WRONG_PASSWORD"
        if all(not str(c["password"] or "").startswith("$2") for c in contas):
            motivo = "INVALID_PASSWORD_HASH"
        logger.warning("Login negado [%s] email=%s.", motivo, mascarado)
        raise CredenciaisInvalidas(motivo)

    # A partir daqui a senha foi confirmada: os motivos podem ser informados.
    if not conta["ativo"]:
        logger.warning("Login negado [ACCOUNT_INACTIVE] conta=%s.", conta["conta_id"])
        raise ContaInativa()
    if conta["tipo_id"] is None:
        logger.warning("Login negado [USER_PROFILE_MISSING] conta=%s: sem registro em usuarios.", conta["conta_id"])
        raise PerfilNaoVinculado()
    if conta["total_usuarios"] > 1:
        logger.warning("Login: conta %s possui mais de um registro em usuarios; usando o primeiro.", conta["conta_id"])

    role = ROLES.get(conta["tipo_id"], "guest")
    logger.info("Login realizado conta=%s role=%s.", conta["conta_id"], role)
    return {"message": "Login realizado com sucesso", "token": generate_token(conta["conta_id"], role)}


# === Ativação de conta de colaborador (app mobile) ==========================

# Perfil das contas criadas pelo app: sem acesso às rotas administrativas.
# Inserido pela migration 004 em tipo_usuario.
TIPO_COLABORADOR = 5
SENHA_MIN = 8
CAMPOS_ATIVACAO = ("cpf", "data_nascimento", "email", "password")

# Mesma regra derivada usada em modules/colaboradores/service.py: a tabela
# `colaboradores` não tem coluna booleana de atividade.
_SITUACOES_INATIVAS = frozenset({"inativo", "desligado", "demitido", "rescindido"})


def _colaborador_ativo(cadastro: dict) -> bool:
    if cadastro["data_demissao"] is not None:
        return False
    return (cadastro["situacao"] or "").strip().lower() not in _SITUACOES_INATIVAS


def validar_dados_ativacao(data) -> dict:
    """Valida o corpo da ativação e devolve cpf, data_nascimento, email e senha.

    Só confere formato: a conferência contra o cadastro é feita em
    `ativar_conta_colaborador`, para não revelar aqui se o CPF existe.
    """
    if not isinstance(data, dict):
        raise DadosAtivacaoInvalidos(
            "INVALID_JSON",
            "Corpo da requisição deve ser um JSON com os campos "
            "cpf, data_nascimento, email e password",
        )
    faltando = [campo for campo in CAMPOS_ATIVACAO if campo not in data]
    if faltando:
        raise DadosAtivacaoInvalidos(
            "MISSING_FIELDS", f"Campos obrigatórios ausentes: {', '.join(faltando)}"
        )
    if any(not isinstance(data[campo], str) for campo in CAMPOS_ATIVACAO):
        raise DadosAtivacaoInvalidos(
            "INVALID_TYPE", "Todos os campos devem ser texto"
        )

    try:
        cpf = normalizar_cpf(data["cpf"])
    except ValueError as error:
        raise DadosAtivacaoInvalidos("INVALID_CPF", "CPF inválido") from error

    try:
        nascimento = date.fromisoformat(data["data_nascimento"].strip())
    except ValueError as error:
        raise DadosAtivacaoInvalidos(
            "INVALID_BIRTHDATE", "data_nascimento deve estar no formato YYYY-MM-DD"
        ) from error

    email = data["email"].strip()
    if not email or len(email) > EMAIL_MAX or "@" not in email:
        raise DadosAtivacaoInvalidos("INVALID_EMAIL", "E-mail em formato inválido")

    senha = data["password"]
    if len(senha) < SENHA_MIN:
        raise DadosAtivacaoInvalidos(
            "PASSWORD_TOO_SHORT", f"A senha deve ter ao menos {SENHA_MIN} caracteres"
        )
    if len(senha.encode("utf-8")) > SENHA_MAX:
        raise DadosAtivacaoInvalidos(
            "PASSWORD_TOO_LONG", f"A senha deve ter no máximo {SENHA_MAX} bytes"
        )
    return {"cpf": cpf, "data_nascimento": nascimento, "email": email, "password": senha}


def ativar_conta_colaborador(dados: dict) -> dict:
    """Cria a conta do colaborador após conferir CPF, nascimento e e-mail.

    Os três têm de bater com `colaboradores`: CPF e e-mail são únicos nos 6.967
    registros, e exigir o e-mail do cadastro impede que alguém com uma lista de
    CPFs (dado semipúblico) ative a conta de outra pessoa e leia o
    contra-cheque dela.

    Qualquer divergência responde a mesma `IdentidadeNaoConfere`; o motivo fica
    no log. `conta_colaborador.colaborador_id` é UNIQUE, então a segunda
    ativação do mesmo colaborador é recusada mesmo em concorrência.
    """
    try:
        cadastro = user_repository.obter_cadastro_por_cpf(formatos_cpf(dados["cpf"]))
    except SQLAlchemyError as error:
        logger.error("Ativação: falha de banco ao buscar cadastro (%s).", type(error).__name__)
        raise BancoIndisponivel("DATABASE_ERROR") from error

    mascarado = _mascarar_email(dados["email"])
    if cadastro is None:
        logger.warning("Ativação negada [CPF_NOT_FOUND] email=%s.", mascarado)
        raise IdentidadeNaoConfere("CPF_NOT_FOUND")
    if cadastro["data_nascimento"] != dados["data_nascimento"]:
        logger.warning("Ativação negada [BIRTHDATE_MISMATCH] colaborador=%s.", cadastro["colaborador_id"])
        raise IdentidadeNaoConfere("BIRTHDATE_MISMATCH")
    if (cadastro["email"] or "").strip().lower() != dados["email"].lower():
        logger.warning("Ativação negada [EMAIL_MISMATCH] colaborador=%s.", cadastro["colaborador_id"])
        raise IdentidadeNaoConfere("EMAIL_MISMATCH")
    if not _colaborador_ativo(cadastro):
        logger.warning("Ativação negada [COLABORADOR_INACTIVE] colaborador=%s.", cadastro["colaborador_id"])
        raise IdentidadeNaoConfere("COLABORADOR_INACTIVE")

    colaborador_id = cadastro["colaborador_id"]
    try:
        if user_repository.colaborador_ja_tem_conta(colaborador_id):
            logger.warning("Ativação negada [ACCOUNT_EXISTS] colaborador=%s.", colaborador_id)
            raise ContaJaExiste()
        if not user_repository.perfil_existe(TIPO_COLABORADOR):
            logger.error("Ativação: tipo_usuario %s ausente; aplique a migration 004.", TIPO_COLABORADOR)
            raise PerfilColaboradorAusente()

        senha_hash = bcrypt.hashpw(
            dados["password"].encode("utf-8"), bcrypt.gensalt(),
        ).decode("utf-8")
        # Grava o e-mail do cadastro, não o texto digitado: evita divergência
        # de caixa/espaços entre a conta e `colaboradores`.
        conta_id = user_repository.criar_conta_de_colaborador(
            colaborador_id=colaborador_id,
            email=(cadastro["email"] or "").strip(),
            senha_hash=senha_hash,
            tipo_id=TIPO_COLABORADOR,
        )
    except IntegrityError as error:
        # Corrida entre a verificação e o INSERT (UNIQUE de conta_colaborador).
        logger.warning("Ativação negada [ACCOUNT_EXISTS_RACE] colaborador=%s.", colaborador_id)
        raise ContaJaExiste("ACCOUNT_EXISTS_RACE") from error
    except SQLAlchemyError as error:
        logger.error("Ativação: falha de banco ao criar conta (%s).", type(error).__name__)
        raise BancoIndisponivel("DATABASE_ERROR") from error

    logger.info("Conta de colaborador ativada conta=%s colaborador=%s.", conta_id, colaborador_id)
    return {
        "conta_id": conta_id,
        "token": generate_token(conta_id, ROLES[TIPO_COLABORADOR]),
        "message": "Conta criada com sucesso",
    }
