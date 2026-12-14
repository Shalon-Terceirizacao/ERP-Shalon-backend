# libs imports

import bcrypt
import os



#utils imports 
from core.db import SessionLocal

#models imports 
from core.models.users import Users
from core.models.contas import Conta
from core.models.colaboradores import Colaborador
from core.models.conta_colaborador import ContaColaborador
from core.models.tipo_usuario import TipoUsuario

from sqlalchemy.exc import SQLAlchemyError

from core.logger import LoggerInfos

logger = LoggerInfos("users_repository")







def create_user(username: str, tipo_user: int, conta_id: str) -> dict:
    """
    Function used to create a new User in the database.
    @param username: str
    @param tipo_user: int
    @param conta_id: str (foreign key to contas table)
    @return dict with user data
    """
    database = SessionLocal()
    try:
        user = Users(
            nome_usuario=username,
            tipo_id=tipo_user,
            conta_id=conta_id,
        )
        database.add(user)
        database.commit()
        database.refresh(user)
        return {"user_id": str(user.user_id)}
    except Exception as e:
        database.rollback()
        print(f"Error creating user: {e}")
        return {"error": str(e)}
    finally:
        database.close()



def get_user_by_email(email: str) -> dict:
    """
    Function used to get a user by email, this function is used to validate user credentials during login.
    @param email: str
    @return dict with user data
    """
    database = SessionLocal()
    try:
        conta = database.query(Conta).filter(Conta.email_recup == email).first()
        if conta:
            return {"conta_id": str(conta.conta_id), "password": conta.password}
        else:
            return {"error": "User not found."}
    except Exception as e:
        print(f"Error fetching user by email: {e}")
        return {"error": str(e)}
    finally:
        database.close()
    

def buscar_credenciais_por_email(email: str) -> list[dict]:
    """Retorna as contas com o e-mail informado e o perfil de cada uma.

    Lista (e não um único registro) porque a coluna conta.email não é única no
    banco. `tipo_id` é None quando não há registro em `usuarios` para a conta.
    Erros de banco são propagados (SQLAlchemyError) para a camada de serviço.
    """
    database = SessionLocal()
    try:
        contas = database.query(Conta).filter(Conta.email == email).limit(5).all()
        resultado = []
        for conta in contas:
            tipos = database.query(Users.tipo_id).filter(
                Users.conta_id == str(conta.conta_id),
            ).limit(2).all()
            resultado.append({
                "conta_id": str(conta.conta_id),
                "password": conta.password,
                "ativo": conta.ativo,
                "tipo_id": tipos[0][0] if tipos else None,
                "total_usuarios": len(tipos),
            })
        return resultado
    finally:
        database.close()


def create_conta(login: str, email: str, password: str, role: int, recovery_email: str) -> dict:
    """
    Function used to create a new Account in the database.
    @param login: str
    @param recovery_email: str
    @param email: str
    @param password: str
    @param role: int
    @return dict with account data
    """
    database = SessionLocal()

    if password is None or password.strip() == "":
        return {"error": "Password cannot be empty."}
    else:

        passw = password.strip()
        hashed_password = bcrypt.hashpw(passw.encode('utf-8'), bcrypt.gensalt())

        hashed_password_str = hashed_password.decode('utf-8')


        try:

            conta = Conta(
                login=login,
                email_recup=recovery_email,
                email=email,
                password=hashed_password_str
            )

            database.add(conta)
            database.commit()
            database.refresh(conta)

            user_result = create_user(
                username=login,
                tipo_user=role,
                conta_id=str(conta.conta_id)
            )
            if "error" in user_result:
                return user_result

            return {
                "message": "success",
                "conta_id": str(conta.conta_id),
                "user": user_result,
            }
        except Exception as e:
            database.rollback()
            print(f"Error creating account: {e}")
            return {"error": str(e)}
        finally:
            database.close()


# === Ativação de conta de colaborador (app mobile) ==========================

def obter_cadastro_por_cpf(formatos_cpf: list[str]) -> dict | None:
    """Dados do colaborador usados para conferir a identidade na ativação.

    Recebe o CPF com e sem máscara porque `colaboradores.cpf` não tem formato
    garantido (hoje os 6.967 registros estão mascarados), mantendo a
    comparação por igualdade. Não lê salário nem dados bancários.
    """
    database = SessionLocal()
    try:
        registro = (
            database.query(
                Colaborador.colaborador_id,
                Colaborador.data_nascimento,
                Colaborador.email,
                Colaborador.situacao,
                Colaborador.data_demissao,
            )
            .filter(Colaborador.cpf.in_(formatos_cpf))
            .order_by(Colaborador.colaborador_id.asc())
            .first()
        )
        if registro is None:
            return None
        return {
            "colaborador_id": registro[0],
            "data_nascimento": registro[1],
            "email": registro[2],
            "situacao": registro[3],
            "data_demissao": registro[4],
        }
    except SQLAlchemyError as error:
        logger.error("Ativação: falha ao buscar cadastro (%s).", type(error).__name__)
        raise
    finally:
        database.close()


def colaborador_ja_tem_conta(colaborador_id: int) -> bool:
    """True se já existe vínculo conta<->colaborador (a coluna é UNIQUE)."""
    database = SessionLocal()
    try:
        return (
            database.query(ContaColaborador.conta_id)
            .filter(ContaColaborador.colaborador_id == colaborador_id)
            .first()
            is not None
        )
    except SQLAlchemyError as error:
        logger.error("Ativação: falha ao verificar vínculo (%s).", type(error).__name__)
        raise
    finally:
        database.close()


def perfil_existe(tipo_id: int) -> bool:
    """True se o perfil está cadastrado em tipo_usuario (FK fk_tipo_usuario)."""
    database = SessionLocal()
    try:
        return (
            database.query(TipoUsuario.tipo_id)
            .filter(TipoUsuario.tipo_id == tipo_id)
            .first()
            is not None
        )
    except SQLAlchemyError as error:
        logger.error("Ativação: falha ao verificar perfil (%s).", type(error).__name__)
        raise
    finally:
        database.close()


def criar_conta_de_colaborador(
    colaborador_id: int, email: str, senha_hash: str, tipo_id: int,
) -> str:
    """Cria conta, perfil e vínculo em UMA transação; devolve o conta_id.

    Diferente de `create_conta`, que faz dois commits e pode deixar uma conta
    sem registro em `usuarios`: aqui as três linhas entram juntas ou nenhuma
    entra. `login`/`nome_usuario` usam o colaborador_id (ambas as colunas são
    UNIQUE) para não gravar CPF em campo que aparece em log.
    """
    database = SessionLocal()
    try:
        conta = Conta(
            login=f"colaborador_{colaborador_id}",
            email=email,
            email_recup=email,
            password=senha_hash,
            ativo=True,
        )
        database.add(conta)
        database.flush()  # gera o conta_id sem encerrar a transação

        database.add(Users(
            nome_usuario=f"colaborador_{colaborador_id}",
            tipo_id=tipo_id,
            conta_id=str(conta.conta_id),
        ))
        database.add(ContaColaborador(
            conta_id=conta.conta_id,
            colaborador_id=colaborador_id,
        ))
        database.commit()
        return str(conta.conta_id)
    except Exception:
        database.rollback()
        logger.error("Ativação: falha ao criar conta de colaborador.", exc_info=True)
        raise
    finally:
        database.close()
