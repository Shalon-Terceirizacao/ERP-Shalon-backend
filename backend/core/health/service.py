import time

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from core import db as database
from core.logger import LoggerInfos

logger = LoggerInfos("health_service")


def verificar_banco() -> dict:
    """Abre uma conexão do pool e executa SELECT 1 para confirmar resposta do banco."""
    inicio = time.perf_counter()
    try:
        with database.engine.connect() as conexao:
            conexao.execute(text("SELECT 1")).scalar_one()
    except SQLAlchemyError as error:
        # Apenas o tipo do erro: a mensagem pode conter host/usuário do banco.
        logger.error("Health check do banco falhou (%s).", type(error).__name__)
        return {"status": "indisponivel", "latency_ms": None}
    latencia = round((time.perf_counter() - inicio) * 1000, 2)
    return {"status": "ok", "latency_ms": latencia}
