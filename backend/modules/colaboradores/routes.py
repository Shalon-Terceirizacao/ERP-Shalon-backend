"""Rotas de colaboradores.

GET /api/v1/colaboradores/total
    Autenticação: Bearer JWT (qualquer perfil autenticado).
    Resposta 200: {"success": true, "data": {"total": 150}, "message": "..."}
    Erros: 401 token ausente/inválido; 500 erro interno.

GET /api/v1/colaboradores
    Autenticação: Bearer JWT, perfis "admin" ou "gerencia".
    Sem cpf -> lista paginada. Query: page (>=1), per_page (1..100),
        nome (filtro parcial), departamento (filtro parcial pela lotação).
        Resposta 200: {"success": true, "data": [ {colaborador_id, nome, cpf, telefone, idade,
            centro_de_custo, tipo_contrato, cargo, data_admissao, data_demissao,
            situacao, ativo} ], "pagination": {...}, "message": "..."}
        `data_admissao`/`data_demissao` vêm em ISO (YYYY-MM-DD) ou null; `ativo` é
        derivado (sem data_demissao e situacao fora da lista de desligamento).
    Com cpf -> busca por CPF (com ou sem máscara), retorna o registro completo.
    Erros: 400 parâmetro inválido; 401 token; 403 perfil; 404 (cpf) não encontrado; 500.

GET /api/v1/colaboradores/departamentos
    Autenticação: Bearer JWT, perfis "admin" ou "gerencia".
    Departamentos existentes e a contagem de colaboradores em cada um,
    do maior para o menor. Alimenta o filtro `departamento` da listagem.
    Resposta 200: {"success": true, "data": [{departamento, total}], ...}

GET /api/v1/colaboradores/me
    Autenticação: Bearer JWT, qualquer perfil, desde que a conta esteja
    vinculada a um colaborador (tabela conta_colaborador).
    Perfil do próprio colaborador, usado pelo app mobile: dados pessoais,
    contato, endereço, vínculo e contato de emergência, mais `idade` e
    `ativo` derivados. Sem salário, dados bancários ou campos internos.
    Resposta 200: {"success": true, "data": {...}, "message": "..."}
    Erros: 401 token; 403 conta sem vínculo; 404 vínculo órfão; 500.

GET /api/v1/colaboradores/{colaborador_id}
    Autenticação: Bearer JWT, perfis "admin" ou "gerencia".
    Detalhe completo do colaborador (destino do "ver mais").
    Resposta 200: {"success": true, "data": {...colaborador completo...}, "message": "..."}
    Erros: 401 token; 403 perfil; 404 não encontrado; 500 erro interno.
"""

from flask import Blueprint, g, jsonify, request
from flasgger import swag_from
from werkzeug.exceptions import HTTPException

from core.auth import require_auth
from core.logger import LoggerInfos
from modules.colaboradores import service as colaborador_service
from modules.colaboradores.exceptions import ErroColaborador, ParametroInvalido

logger = LoggerInfos("colaboradores_routes")
bp = Blueprint("colaboradores", __name__)


def _erro(code: str, message: str, status: int):
    return jsonify({"success": False, "error": {"code": code, "message": message}}), status


@bp.errorhandler(ErroColaborador)
def tratar_erro_colaborador(error: ErroColaborador):
    logger.warning("Requisição de colaborador rejeitada (%s).", error.code)
    return _erro(error.code, str(error), error.status_code)


@bp.errorhandler(Exception)
def tratar_erro_inesperado(error: Exception):
    if isinstance(error, HTTPException):
        return _erro(f"HTTP_{error.code}", error.name, error.code or 500)
    logger.error("Falha ao processar colaboradores (%s).", type(error).__name__)
    return _erro("INTERNAL_ERROR", "Erro interno do servidor", 500)


@bp.get("/total")
@require_auth()
@swag_from({
    "tags": ["Colaboradores"],
    "summary": "Quantidade total de colaboradores",
    "security": [{"Bearer": []}],
    "responses": {
        "200": {"description": "Total retornado com sucesso."},
        "401": {"description": "Token ausente ou inválido."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def contar_colaboradores():
    return jsonify(colaborador_service.contar_colaboradores()), 200


@bp.get("")
@bp.get("/")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Colaboradores"],
    "summary": "Listar colaboradores (ou buscar por CPF)",
    "description": (
        "Sem 'cpf': lista paginada com colaborador_id, nome, cpf, telefone, idade, centro_de_custo, "
        "tipo_contrato, cargo, data_admissao, data_demissao, situacao e ativo. "
        "Com 'cpf': retorna o registro completo do colaborador."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        {"name": "cpf", "in": "query", "type": "string", "required": False,
         "description": "CPF com ou sem máscara. Quando informado, retorna um único colaborador."},
        {"name": "page", "in": "query", "type": "integer", "required": False, "description": "Página (>=1). Padrão 1."},
        {"name": "per_page", "in": "query", "type": "integer", "required": False, "description": "Itens por página (1..100). Padrão 20."},
        {"name": "nome", "in": "query", "type": "string", "required": False, "description": "Filtro parcial por nome."},
        {"name": "departamento", "in": "query", "type": "string", "required": False,
         "description": "Filtro parcial por departamento (lotação). Combina com nome e paginação."},
    ],
    "responses": {
        "200": {"description": "Lista paginada ou colaborador encontrado."},
        "400": {"description": "Parâmetro inválido."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Colaborador não encontrado (busca por CPF)."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def listar_ou_buscar_colaboradores():
    permitidos = {"cpf", "page", "per_page", "nome", "departamento"}
    if set(request.args) - permitidos:
        raise ParametroInvalido(
            "Parâmetro de consulta não reconhecido; use cpf, page, per_page, "
            "nome ou departamento"
        )
    if any(len(request.args.getlist(p)) > 1 for p in permitidos):
        raise ParametroInvalido("Parâmetro repetido na consulta")

    if "cpf" in request.args:
        if request.args.keys() - {"cpf"}:
            raise ParametroInvalido(
                "Use cpf isolado, sem combinar com page/per_page/nome/departamento"
            )
        return jsonify(colaborador_service.buscar_por_cpf(request.args.get("cpf"))), 200

    page, per_page = colaborador_service._validar_paginacao(request.args)
    nome = (request.args.get("nome") or "").strip() or None
    departamento = colaborador_service.validar_departamento(request.args.get("departamento"))
    return jsonify(
        colaborador_service.listar_colaboradores(page, per_page, nome, departamento)
    ), 200


@bp.get("/departamentos")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Colaboradores"],
    "summary": "Departamentos existentes e quantos colaboradores em cada um",
    "description": (
        "Alimenta o filtro da tela de colaboradores. São 135 valores distintos no "
        "cadastro, ordenados do maior para o menor. Use o valor devolvido em "
        "`GET /colaboradores?departamento=`.\n\n"
        "Os nomes vêm como estão gravados: boa parte embute o número do contrato "
        "('ALEPE 077/2023'), e 'GERAL' é um valor coletivo, não um departamento."
    ),
    "security": [{"Bearer": []}],
    "responses": {
        "200": {"description": "Lista de departamentos com a contagem."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def listar_departamentos():
    if set(request.args):
        raise ParametroInvalido("Esta rota não aceita parâmetros de consulta")
    return jsonify(colaborador_service.listar_departamentos()), 200


@bp.get("/<int:colaborador_id>")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Colaboradores"],
    "summary": "Detalhe do colaborador (ver mais)",
    "security": [{"Bearer": []}],
    "parameters": [
        {"name": "colaborador_id", "in": "path", "type": "integer", "required": True,
         "description": "Identificador do colaborador."},
    ],
    "responses": {
        "200": {"description": "Colaborador encontrado."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Colaborador não encontrado."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def obter_colaborador(colaborador_id: int):
    return jsonify(colaborador_service.obter_por_id(colaborador_id)), 200


@bp.get("/me")
@require_auth()
@swag_from({
    "tags": ["Colaboradores"],
    "summary": "Dados pessoais do colaborador autenticado (app mobile)",
    "description": (
        "Perfil do próprio colaborador, resolvido pelo vínculo conta<->colaborador. "
        "Aceita qualquer perfil autenticado, mas exige que a conta esteja vinculada "
        "a um colaborador — contas administrativas recebem 403 e devem usar "
        "GET /colaboradores/{id}.\\n\\n"
        "Não devolve salário, benefícios, dados bancários, chave PIX, observações "
        "internas nem campos de auditoria; essas colunas não são lidas do banco."
    ),
    "security": [{"Bearer": []}],
    "responses": {
        "200": {"description": "Perfil do colaborador autenticado."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "ACCOUNT_NOT_LINKED: conta sem vínculo com colaborador."},
        "404": {"description": "Vínculo aponta para colaborador inexistente."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def obter_perfil_proprio():
    return jsonify(colaborador_service.obter_perfil_proprio(g.user_id)), 200
