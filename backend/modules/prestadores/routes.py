"""Rotas de prestadores de serviço.

Autenticação em todas as rotas: Bearer JWT, perfis "admin" ou "gerencia" — o
cadastro guarda CPF, chave PIX e conta bancária.

POST /api/v1/prestadores-servico
    Body: nome_prestador (obrigatório), cpf, telefone, endereco, chave_pix,
          nome_banco, conta_bancaria, ativo.
    201: {"success": true, "data": {...prestador completo...}, "message": "..."}
    Erros: 400 corpo inválido; 401 token; 403 perfil; 409 CPF já cadastrado; 500.

GET /api/v1/prestadores-servico
    Query: page (>=1, padrão 1), per_page (1..100, padrão 20),
           nome (filtro parcial), cpf (com ou sem máscara), ativo (true/false).
    200: {"success": true, "data": [ {prestador_id, nome_prestador, cpf,
          telefone, ativo, criado_em} ], "pagination": {...}, "message": "..."}
    Dados de pagamento e endereço não vêm na listagem; use o detalhe.
    Erros: 400 parâmetro inválido; 401 token; 403 perfil; 500.

GET /api/v1/prestadores-servico/{prestador_id}
    200: registro completo (origem dos dados da tela de edição).
    Erros: 400 id fora do formato UUID; 401; 403; 404 não encontrado; 500.

PATCH /api/v1/prestadores-servico/{prestador_id}
    Altera apenas os campos enviados (ao menos um).
PUT /api/v1/prestadores-servico/{prestador_id}
    Substitui todos os campos editáveis: os omitidos ficam nulos e `ativo`
    omitido volta a true. nome_prestador continua obrigatório.
    200: registro completo após a alteração.
    Erros: 400 corpo inválido; 401; 403; 404 não encontrado; 409 CPF de outro
    prestador; 500.
"""

from flasgger import swag_from
from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from core.auth import require_auth
from core.logger import LoggerInfos
from modules.prestadores import service as prestador_service
from modules.prestadores.exceptions import DadosInvalidos, ErroPrestador

logger = LoggerInfos("prestadores_routes")
bp = Blueprint("prestadores", __name__)

PARAMETRO_ID = {
    "name": "prestador_id",
    "in": "path",
    "type": "string",
    "format": "uuid",
    "required": True,
    "description": "Identificador (UUID) do prestador de serviço.",
}

CAMPOS_BODY = {
    "nome_prestador": {"type": "string", "maxLength": 100, "example": "João da Silva"},
    "cpf": {
        "type": "string",
        "description": "Com ou sem máscara; é gravado apenas com os 11 dígitos.",
        "example": "529.982.247-25",
    },
    "telefone": {"type": "string", "maxLength": 30, "example": "(81) 99999-0000"},
    "endereco": {"type": "string", "maxLength": 255},
    "chave_pix": {"type": "string", "maxLength": 100},
    "nome_banco": {"type": "string", "maxLength": 50, "example": "Banco do Brasil"},
    "conta_bancaria": {"type": "string", "maxLength": 30},
    "ativo": {"type": "boolean", "example": True},
}


def _erro(code: str, message: str, status: int):
    return jsonify({"success": False, "error": {"code": code, "message": message}}), status


@bp.errorhandler(ErroPrestador)
def tratar_erro_prestador(error: ErroPrestador):
    logger.warning("Requisição de prestador rejeitada (%s).", error.code)
    return _erro(error.code, str(error), error.status_code)


@bp.errorhandler(Exception)
def tratar_erro_inesperado(error: Exception):
    if isinstance(error, HTTPException):
        return _erro(f"HTTP_{error.code}", error.name, error.code or 500)
    logger.error("Falha ao processar prestadores (%s).", type(error).__name__)
    return _erro("INTERNAL_ERROR", "Erro interno do servidor", 500)


def _corpo_json() -> dict:
    """Corpo JSON da requisição; erro 400 quando ausente ou malformado."""
    dados = request.get_json(silent=True)
    if dados is None:
        raise DadosInvalidos("Corpo JSON ausente ou inválido")
    return dados


@bp.post("")
@bp.post("/")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Prestadores de serviço"],
    "summary": "Cadastrar prestador de serviço",
    "security": [{"Bearer": []}],
    "parameters": [{
        "name": "body",
        "in": "body",
        "required": True,
        "schema": {
            "type": "object",
            "required": ["nome_prestador"],
            "properties": CAMPOS_BODY,
        },
    }],
    "responses": {
        "201": {"description": "Prestador criado."},
        "400": {"description": "Corpo inválido ou campo obrigatório ausente."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "409": {"description": "CPF já cadastrado para outro prestador."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def criar_prestador():
    return jsonify(prestador_service.criar_prestador(_corpo_json())), 201


@bp.get("")
@bp.get("/")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Prestadores de serviço"],
    "summary": "Listar prestadores de serviço",
    "description": (
        "Lista paginada com prestador_id, nome_prestador, cpf, telefone, ativo e "
        "criado_em. Chave PIX, banco, conta bancária e endereço só aparecem no "
        "detalhe do prestador."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        {"name": "page", "in": "query", "type": "integer", "required": False,
         "description": "Página (>=1). Padrão 1."},
        {"name": "per_page", "in": "query", "type": "integer", "required": False,
         "description": "Itens por página (1..100). Padrão 20."},
        {"name": "nome", "in": "query", "type": "string", "required": False,
         "description": "Filtro parcial por nome do prestador."},
        {"name": "cpf", "in": "query", "type": "string", "required": False,
         "description": "CPF com ou sem máscara (busca exata)."},
        {"name": "ativo", "in": "query", "type": "boolean", "required": False,
         "description": "Filtra por situação: true ou false."},
    ],
    "responses": {
        "200": {"description": "Lista paginada de prestadores."},
        "400": {"description": "Parâmetro de consulta inválido."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def listar_prestadores():
    filtros = prestador_service.validar_filtros(request.args)
    return jsonify(prestador_service.listar_prestadores(filtros)), 200


@bp.get("/<prestador_id>")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Prestadores de serviço"],
    "summary": "Detalhe do prestador de serviço",
    "security": [{"Bearer": []}],
    "parameters": [PARAMETRO_ID],
    "responses": {
        "200": {"description": "Prestador encontrado."},
        "400": {"description": "prestador_id fora do formato UUID."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Prestador não encontrado."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def obter_prestador(prestador_id: str):
    return jsonify(prestador_service.obter_prestador(prestador_id)), 200


@bp.patch("/<prestador_id>")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Prestadores de serviço"],
    "summary": "Editar prestador de serviço (alteração parcial)",
    "description": "Altera somente os campos enviados; ao menos um é obrigatório.",
    "security": [{"Bearer": []}],
    "parameters": [
        PARAMETRO_ID,
        {"name": "body", "in": "body", "required": True,
         "schema": {"type": "object", "properties": CAMPOS_BODY}},
    ],
    "responses": {
        "200": {"description": "Prestador atualizado."},
        "400": {"description": "Corpo inválido ou nenhum campo informado."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Prestador não encontrado."},
        "409": {"description": "CPF já cadastrado para outro prestador."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def editar_prestador(prestador_id: str):
    resposta = prestador_service.atualizar_prestador(
        prestador_id, _corpo_json(), parcial=True
    )
    return jsonify(resposta), 200


@bp.put("/<prestador_id>")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Prestadores de serviço"],
    "summary": "Substituir prestador de serviço (alteração completa)",
    "description": (
        "Substitui todos os campos editáveis: os omitidos ficam nulos e 'ativo' "
        "omitido volta a true. Para alterar apenas alguns campos, use PATCH."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        PARAMETRO_ID,
        {"name": "body", "in": "body", "required": True,
         "schema": {"type": "object", "required": ["nome_prestador"],
                    "properties": CAMPOS_BODY}},
    ],
    "responses": {
        "200": {"description": "Prestador substituído."},
        "400": {"description": "Corpo inválido ou nome_prestador ausente."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Prestador não encontrado."},
        "409": {"description": "CPF já cadastrado para outro prestador."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def substituir_prestador(prestador_id: str):
    resposta = prestador_service.atualizar_prestador(
        prestador_id, _corpo_json(), parcial=False
    )
    return jsonify(resposta), 200
