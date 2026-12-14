"""Rotas de RH.

GET /api/v1/rh/contracheques
    Metadados paginados dos contra-cheques; o colaborador vem do token.
GET /api/v1/rh/contracheques/{id}/pdf
    Arquivo PDF do contra-cheque, autorizado antes da leitura do BYTEA.
"""

from flask import Blueprint, Response, g, jsonify, request
from flasgger import swag_from
from werkzeug.exceptions import HTTPException

from core.auth import require_auth
from core.logger import LoggerInfos
from modules.rh import service as rh_service
from modules.rh.exceptions import ErroContraCheque
from modules.rh.validacoes import validar_parametros_contracheque

logger = LoggerInfos("rh_routes")
bp = Blueprint("rh", __name__)


@bp.errorhandler(ErroContraCheque)
def tratar_erro_contracheque(error: ErroContraCheque):
    logger.warning("Requisição de contra-cheque rejeitada (%s).", error.code)
    return jsonify({"success": False, "error": str(error), "code": error.code}), error.status_code


@bp.errorhandler(Exception)
@bp.errorhandler(404)
@bp.errorhandler(405)
def tratar_erro_inesperado(error: Exception):
    if isinstance(error, HTTPException):
        response = error.get_response()
        payload = {"success": False, "error": error.name, "code": f"HTTP_{error.code}"}
        response.set_data(jsonify(payload).get_data())
        response.mimetype = "application/json"
        return response
    logger.error("Falha ao processar contra-cheques (%s).", type(error).__name__)
    return jsonify({"success": False, "error": "Erro interno do servidor", "code": "INTERNAL_ERROR"}), 500


@bp.after_request
def padronizar_erros_autenticacao(response: Response) -> Response:
    """Adapta respostas do middleware compartilhado somente neste blueprint."""
    if response.status_code in (401, 403) and response.is_json:
        payload = response.get_json()
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            error = payload["error"]
            response.set_data(jsonify({
                "success": False, "error": error["message"], "code": error["code"],
            }).get_data())
    return response


@bp.get("/contracheques")
@bp.get("/contracheque")
@bp.get("/listarccheques")
@require_auth()
@swag_from({
    "tags": ["RH"],
    "summary": "Listar contra-cheques",
    "description": "Retorna os metadados paginados dos contra-cheques do usuário autenticado, com filtros opcionais via query string.",
    "security": [{"Bearer": []}],
    "parameters": [
        {"name": "ano", "in": "query", "type": "integer", "required": False, "description": "Ano de referência do contra-cheque."},
        {"name": "mes", "in": "query", "type": "integer", "required": False, "description": "Mês de referência do contra-cheque."},
        {"name": "page", "in": "query", "type": "integer", "required": False, "description": "Página da paginação."},
        {"name": "per_page", "in": "query", "type": "integer", "required": False, "description": "Quantidade de itens por página."}
    ],
    "responses": {
        "200": {"description": "Contra-cheques retornados com sucesso."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Usuário sem permissão para consultar o recurso."},
        "500": {"description": "Erro interno do servidor."}
    }
})
def get_contra_cheque():
    """Lista metadados paginados; filtros opcionais são lidos da query string.

    Os caminhos antigos são aliases. O service autoriza o acesso usando a
    conta do token e o vínculo/perfil atual no banco.
    """
    filtros = validar_parametros_contracheque(request.args)
    return jsonify(rh_service.listar_contra_cheques(conta_id=g.user_id, **filtros)), 200


@bp.get("/contracheques/<contra_cheque_id>/pdf")
@require_auth()
@swag_from({
    "tags": ["RH"],
    "summary": "Baixar o PDF de um contra-cheque",
    "description": (
        "Devolve o arquivo em application/pdf. O acesso é autorizado antes de o "
        "arquivo ser lido do banco: administrador ativo, ou a conta vinculada ao "
        "colaborador dono do documento. Trocar o id na URL pelo de outro "
        "colaborador responde 403.\\n\\n"
        "A listagem (GET /contracheques) nunca traz o binário: use o `id` de lá."
    ),
    "security": [{"Bearer": []}],
    "parameters": [{
        "name": "contra_cheque_id", "in": "path", "type": "string", "format": "uuid",
        "required": True, "description": "Identificador do contra-cheque.",
    }],
    "produces": ["application/pdf"],
    "responses": {
        "200": {"description": "PDF do contra-cheque."},
        "400": {"description": "contra_cheque_id fora do formato UUID."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Sem permissão para este contra-cheque."},
        "404": {"description": "Contra-cheque inexistente ou sem arquivo."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def baixar_pdf_contracheque(contra_cheque_id: str):
    """Entrega o BYTEA como arquivo, sem passar por JSON nem Base64."""
    pdf, nome_arquivo = rh_service.obter_pdf_contracheque(
        conta_id=g.user_id, contra_cheque_id=contra_cheque_id,
    )
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{nome_arquivo}"',
            "Content-Length": str(len(pdf)),
            # Documento pessoal: não deve ficar em cache compartilhado.
            "Cache-Control": "private, no-store",
        },
    )
