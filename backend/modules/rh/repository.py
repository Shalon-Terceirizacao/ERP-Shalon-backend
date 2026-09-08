from core.models.contracheques import contracheques
from core.db import SessionLocal
from core.logger import LoggerInfos
from datetime import datetime



logger = LoggerInfos("contracheques_repository")




def get_contra_cheque_by_colaborador_e_vigencia_repo(colaborador_id: int, vigencia_mes: int, vigencia_ano: int):
    """
        Function to retrive the data from database, this should be 

    """
    db = SessionLocal()
    try:
        result = db.query(contracheques).filter(
            contracheques.colaborador_id == colaborador_id,
            contracheques.vigencia_mes == vigencia_mes,
            contracheques.vigencia_ano == vigencia_ano
        ).all()
        print(result)
        return result
    except Exception as e:
        logger.error(f"Error occurred while fetching contra cheques: {e}")
        raise
    finally:
        db.close()


def get_contra_cheque(colaborador_id: int):
    """
        Function to retrieve all contra cheques for a 
        given collaborator from the dtabase.

        @param colaborador_id: the ID of the collaborator on database.
        @return: returns a list of contracheques for the given collaborator on json format.

    """

    db = SessionLocal()
    try:
        id = colaborador_id
        result = db.query(contracheques).filter_by(colaborador_id=id).all()
        if not result:
            logger.info("Não encontrado contra-cheque para o colaborador que foi informado.")
            return []
        else:
            logger.info("contra-cheque encontrado com sucesso.")
            return result
    except Exception as e:
        logger.error(f"Erro ao buscar contra-cheque: {e}")
        return []
    finally:
        db.close()
