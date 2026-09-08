from flask import Blueprint, request, jsonify
from modules.rh import service as rh_service
from core.logger import LoggerInfos
from core.db import get_db, close_db




logger = LoggerInfos("rh_routes")


bp = Blueprint('rh', __name__)



@bp.get('/contracheque?colaborador_id=<int:colaborador_id>&vigencia_mes=<int:vigencia_mes>&vigencia_ano=<int:vigencia_ano>')
def get_contra_cheque_by_colaborador_e_vigencia(colaborador_id: int, vigencia_mes: int, vigencia_ano:int) -> dict:
    ## 
    # This function should bt used to 
    # send the contra cheque to the user in mobile app
    ##

    return(rh_service.get_contra_cheque_by_colaborador_e_vigencia_service(colaborador_id, vigencia_mes, vigencia_ano))


@bp.get('/listarccheques?colaborador_id=<int:colaborador_id>')
def get_contra_cheque(colaborador_id:int):
    """
        Function to retrieve all contra cheques for a 
        given collaborator from the dtabase.

        @param colaborador_id: the ID of the collaborator on database.
        @return: returns a list of contracheques for the given collaborator on json format.
    """
    try:
         colab_id = colaborador_id if colaborador_id else None
         if not colab_id:
             logger.error("Colaborador ID não fornecido.")
             return jsonify({"error": "Colaborador ID não fornecido."}), 400
         else:
             result = rh_service.get_contra_cheque(colab_id)
             if not result:
                 return jsonify({})
    except Exception as E:
        logger.error(f"Erro ao processar a requisição: {E}")
        return jsonify({"error": "Erro ao processar a requisição."}), 500
    