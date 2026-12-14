from flask import Blueprint, request, jsonify
from flasgger import swag_from
from core.auth import require_auth
from core.config import Config
from core.users import service as user_service
from core.users import repository as user_repository
from core.users.exceptions import ErroLogin


bp = Blueprint('users', __name__)


@bp.errorhandler(ErroLogin)
def tratar_erro_login(error: ErroLogin):
    """Formato: {"success": false, "error": {"code", "message"[, "detail"]}}.

    `detail` traz o motivo interno (ex.: ACCOUNT_NOT_FOUND, WRONG_PASSWORD) e
    só é incluído com DEBUG=true, para não revelar em produção se o e-mail existe.
    """
    erro = {"code": error.code, "message": str(error)}
    if Config.DEBUG and error.motivo != error.code:
        erro["detail"] = error.motivo
    return jsonify({"success": False, "error": erro}), error.status_code


@bp.post('/register')
@require_auth("admin")
@swag_from({
    "tags": ["Autenticação"],
    "summary": "Registrar novo usuário (somente admin)",
    "description": (
        "Cria um usuário e sua conta. Exige token de admin: a rota grava perfil "
        "administrativo e não é o caminho de cadastro do app mobile — para isso "
        "use POST /api/v1/users/ativacao."
    ),
    "security": [{"Bearer": []}],
    "parameters": [{
        "name": "body",
        "in": "body",
        "required": True,
        "schema": {
            "type": "object",
            "required": ["name", "email", "password", "recoveryEmail"],
            "properties": {
                "name": {"type": "string", "example": "Maria Silva"},
                "email": {"type": "string", "format": "email", "example": "maria@shalon.com.br"},
                "password": {"type": "string", "example": "Senha123!"},
                "recoveryEmail": {"type": "string", "format": "email", "example": "recuperacao@shalon.com.br"}
            }
        }
    }],
    "responses": {
        "201": {"description": "Usuário criado com sucesso."},
        "400": {"description": "Dados inválidos ou ausentes."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão (exige admin)."},
        "500": {"description": "Erro interno do servidor."}
    }
})
def register_user() -> dict:
    data = request.get_json()

    if not data:
        return jsonify({"error": "No data provided"}), 400
    elif not all(key in data for key in ("name", "email", "password", "recoveryEmail")):
        return jsonify({"error": "Missing required fields: name, email, password, recoveryEmail"}), 400
    else:
        login = data["name"]
        email = data["email"]
        recovery_email = data["recoveryEmail"]
        password = data["password"]
        role = 1

        if role not in range(0, 5):
            return jsonify({"error": "Invalid role"}), 400

        try:
            result = user_repository.create_conta(login, email, password, role, recovery_email)
            if "error" in result:
                return jsonify(result), 400
            return jsonify({"message": "User and account created successfully"}), 201
        except Exception as e:
            return jsonify({"error": str(e)}), 500


@bp.post('/login')
@swag_from({
    "tags": ["Autenticação"],
    "summary": "Autenticar usuário",
    "description": "Valida as credenciais do usuário e retorna um token JWT em caso de sucesso.",
    "parameters": [{
        "name": "body",
        "in": "body",
        "required": True,
        "schema": {
            "type": "object",
            "required": ["email", "password"],
            "properties": {
                "email": {"type": "string", "format": "email", "example": "maria@shalon.com.br"},
                "password": {"type": "string", "example": "Senha123!"}
            }
        }
    }],
    "responses": {
        "200": {"description": "Login realizado com sucesso.", "schema": {"type": "object", "properties": {"token": {"type": "string"}}}},
        "400": {"description": "Corpo inválido: INVALID_JSON, MISSING_FIELDS, INVALID_TYPE, EMPTY_FIELDS, INVALID_EMAIL, PASSWORD_TOO_LONG."},
        "401": {"description": "INVALID_CREDENTIALS: e-mail ou senha inválidos."},
        "403": {"description": "ACCOUNT_INACTIVE ou USER_PROFILE_MISSING (conta sem registro em usuarios)."},
        "503": {"description": "DATABASE_UNAVAILABLE: banco não respondeu."},
        "500": {"description": "Erro interno do servidor."}
    }
})
def login_user():
    data = request.get_json(silent=True)
    email, password = user_service.validar_dados_login(data)
    result = user_service.login_user(email, password)
    return jsonify({"success": True, "token": result["token"], "message": result["message"]}), 200


@bp.post('/logout')
@swag_from({
    "tags": ["Autenticação"],
    "summary": "Logout do usuário",
    "description": "Endpoint de saída do sistema. Em geral, o token deve ser invalidado no cliente ou no mecanismo de autenticação utilizado pelo backend.",
    "responses": {
        "200": {"description": "Logout processado com sucesso."},
        "401": {"description": "Token ausente ou inválido."}
    }
})
def logout_user():
    return {}




DOC_ATIVACAO = {
    "tags": ["Autenticação"],
    "summary": "Criar conta de colaborador (app mobile)",
    "description": (
        "Cadastro do próprio colaborador pelo aplicativo. Os três dados de "
        "identificação precisam bater com a tabela `colaboradores`: CPF, data de "
        "nascimento e o e-mail que consta no cadastro. Em caso de sucesso a conta "
        "é criada com o perfil `colaborador`, já vinculada ao registro do "
        "colaborador, e a resposta devolve um token JWT — o app não precisa "
        "chamar /login em seguida.\n\n"
        "Qualquer divergência responde 422 com a mesma mensagem, sem informar "
        "qual campo não conferiu: a rota é pública e não deve servir para "
        "descobrir quais CPFs existem."
    ),
    "parameters": [{
        "name": "body",
        "in": "body",
        "required": True,
        "schema": {
            "type": "object",
            "required": ["cpf", "data_nascimento", "email", "password"],
            "properties": {
                "cpf": {"type": "string", "description": "Com ou sem máscara.", "example": "529.982.247-25"},
                "data_nascimento": {"type": "string", "format": "date", "example": "1990-06-15"},
                "email": {
                    "type": "string", "format": "email",
                    "description": "Precisa ser o e-mail que está em colaboradores.email.",
                    "example": "maria@shalon.com.br",
                },
                "password": {
                    "type": "string",
                    "description": "Senha escolhida pelo colaborador: 8 a 72 bytes.",
                    "example": "SenhaForte123",
                },
            },
        },
    }],
    "responses": {
        "201": {"description": "Conta criada; resposta inclui token JWT."},
        "400": {"description": "Corpo inválido: INVALID_JSON, MISSING_FIELDS, INVALID_TYPE, INVALID_CPF, INVALID_BIRTHDATE, INVALID_EMAIL, PASSWORD_TOO_SHORT, PASSWORD_TOO_LONG."},
        "409": {"description": "ACCOUNT_ALREADY_EXISTS: o colaborador já tem conta."},
        "422": {"description": "IDENTITY_MISMATCH: dados não conferem com o cadastro."},
        "500": {"description": "ROLE_NOT_CONFIGURED (migration 004 não aplicada) ou erro interno."},
        "503": {"description": "DATABASE_UNAVAILABLE: banco não respondeu."},
    },
}


@bp.post('/ativacao')
@swag_from(DOC_ATIVACAO)
def ativar_conta():
    """Cria a conta do colaborador provando a identidade contra o cadastro."""
    dados = user_service.validar_dados_ativacao(request.get_json(silent=True))
    resultado = user_service.ativar_conta_colaborador(dados)
    return jsonify({
        "success": True,
        "data": {"conta_id": resultado["conta_id"], "token": resultado["token"]},
        "message": resultado["message"],
    }), 201
