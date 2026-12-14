"""GET /api/v1/health/db

Autenticação: nenhuma (usado por monitoramento/load balancer).
Resposta 200: {"success": true, "data": {"database": "ok", "latency_ms": 12.3}, "message": "..."}
Resposta 503: {"success": false, "error": {"code": "DATABASE_UNAVAILABLE", "message": "..."}}
Não expõe detalhes da conexão (host, usuário, mensagem do driver).
"""

from flask import Blueprint, jsonify
from flasgger import swag_from

from core.health import service as health_service

bp = Blueprint("health", __name__)


@bp.get("/db")
@swag_from({
    "tags": ["Health"],
    "summary": "Verifica se o banco de dados está respondendo",
    "responses": {
        "200": {"description": "Banco respondendo."},
        "503": {"description": "Banco indisponível."},
    },
})
def verificar_banco():
    resultado = health_service.verificar_banco()
    if resultado["status"] != "ok":
        return jsonify({"success": False, "error": {
            "code": "DATABASE_UNAVAILABLE",
            "message": "Banco de dados não está respondendo",
        }}), 503
    return jsonify({
        "success": True,
        "data": {"database": "ok", "latency_ms": resultado["latency_ms"]},
        "message": "Banco de dados respondendo",
    }), 200
