import requests 
from modules.rh.repository import get_contra_cheque_by_colaborador_e_vigencia_repo





def get_contra_cheque_by_colaborador_e_vigencia_service(colaborador_id: int, vigencia_mes: int, vigencia_ano: int):
    """
       Function to retrieve the data of contra cheques from database,
       this function should only call the repository function.
    """

    return get_contra_cheque_by_colaborador_e_vigencia_repo(colaborador_id, vigencia_mes, vigencia_ano)



def get_contra_cheque(colaborador_id: int):
    """
        Function to retrieve all contra cheques for a 
        given collaborator from the dtabase.

        @param colaborador_id: the ID of the collaborator on database.
        @return: returns a list of contracheques for the given collaborator on json format.
    """

    return get_contra_cheque(colaborador_id)
