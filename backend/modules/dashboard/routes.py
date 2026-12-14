"""Dashboard operacional.

GET /api/v1/dashboard
    Autenticação: Bearer JWT, perfis "admin" ou "gerencia".
    Resposta 200:
        {
          "success": true,
          "data": {
            "colaboradores_ativos": 0,
            "em_ferias_no_mes": 0,
            "substituicoes_em_andamento": 0,
            "proximas_ferias": {"total": 0, "janela_dias": 7, "destaques": []}
          },
          "meta": {...},
          "message": "..."
        }
    Erros: 401 token ausente/inválido; 403 perfil sem permissão; 500 erro interno.

Observações:
    - "colaboradores_ativos": situacao = 'Ativo' e sem data_demissao.
    - "substituicoes_em_andamento": vigência por data (hoje entre início e fim).
    - Cards de atestados não estão incluídos: não há tabela correspondente.
"""

from flask import Blueprint, jsonify
from flasgger import swag_from
from werkzeug.exceptions import HTTPException

from core.auth import require_auth
from core.logger import LoggerInfos
from modules.dashboard import service as dashboard_service

logger = LoggerInfos("dashboard_routes")
bp = Blueprint("dashboard", __name__)


@bp.errorhandler(Exception)
def tratar_erro(error: Exception):
    if isinstance(error, HTTPException):
        return jsonify({"success": False, "error": {
            "code": f"HTTP_{error.code}", "message": error.name,
        }}), error.code or 500
    logger.error("Dashboard: falha inesperada (%s).", type(error).__name__)
    return jsonify({"success": False, "error": {
        "code": "INTERNAL_ERROR", "message": "Erro interno do servidor",
    }}), 500


@bp.get("")
@bp.get("/")
@require_auth("admin", "gerencia")
@swag_from({
    "tags": ["Dashboard"],
    "summary": "Resumo operacional do dashboard",
    "description": "Indicadores diretos: colaboradores ativos, em férias no mês, substituições em andamento e próximas férias (contagem + destaques).",
    "security": [{"Bearer": []}],
    "responses": {
        "200": {"description": "Resumo gerado com sucesso."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "500": {"description": "Erro interno do servidor."},
    },
})
def obter_resumo():
    return jsonify(dashboard_service.montar_resumo()), 200
