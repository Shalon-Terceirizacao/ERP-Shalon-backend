from flask import Blueprint, jsonify
from flasgger import swag_from
from modules.trello import service as trello_service
from core.logger import LoggerInfos

logger = LoggerInfos("trello_routes")

bp = Blueprint('trello', __name__)


@bp.get('/cards')
@swag_from({
    "tags": ["Trello"],
    "summary": "Listar cards do Trello",
    "description": "Consulta os cartões disponíveis no sistema integrado do Trello.",
    "responses": {
        "200": {"description": "Cards retornados com sucesso."},
        "500": {"description": "Erro ao consultar os cards."}
    }
})
def get_cards():
    try:
        cards = trello_service.get_all_cards()
        return jsonify(cards), 200
    except Exception as e:
        logger.error(f"Error getting cards: {e}")
        return jsonify({"error": str(e)}), 500


@bp.post('/sync')
@swag_from({
    "tags": ["Trello"],
    "summary": "Sincronizar dados do Trello",
    "description": "Dispara a sincronização dos dados do Trello com o sistema local.",
    "responses": {
        "200": {"description": "Sincronização concluída com sucesso."},
        "500": {"description": "Falha durante a sincronização."}
    }
})
def sync_trello():
    try:
        success = trello_service.sync_trello_data()
        if success:
            return jsonify({"message": "Sync completed successfully"}), 200
        else:
            return jsonify({"error": "Sync failed"}), 500
    except Exception as e:
        logger.error(f"Error syncing Trello: {e}")
        return jsonify({"error": str(e)}), 500
