# core/db.py - VERSÃO CORRETA
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, scoped_session, declarative_base
from dotenv import load_dotenv
import os

load_dotenv()

# Engine único (fora de qualquer classe ou função)

USER = os.getenv('USER')
PASSWORD = os.getenv('PASSWORD')
PORT = os.getenv('PORT')
DBNAME = os.getenv('DATABASE')
HOST = os.getenv('HOST_DB')

DATABASE_URL = os.getenv('DATABASE_URL')

if not DATABASE_URL:
    DATABASE_URL = (
        f"postgresql+psycopg2://{USER}:{PASSWORD}@{HOST}:{PORT}/{DBNAME}"
        "?sslmode=require"
    )

MIN_DB_TIMEOUT_SECONDS = 121  # requisito: sempre maior que 2 minutos
DEFAULT_DB_TIMEOUT_SECONDS = 150


def _timeout_seconds() -> int:
    """Lê DB_TIMEOUT_SECONDS do ambiente; valores ausentes/inválidos usam o padrão."""
    valor = os.getenv("DB_TIMEOUT_SECONDS", "")
    if not valor.strip().isdecimal():
        return DEFAULT_DB_TIMEOUT_SECONDS
    return max(int(valor), MIN_DB_TIMEOUT_SECONDS)


def connection_timeout(seconds: int) -> dict:
    """Parâmetros libpq/psycopg2 que encerram conexões travadas após `seconds`.

    - connect_timeout: desiste de abrir a conexão (rede/host inacessível).
    - statement_timeout: o PostgreSQL cancela consultas que excedam o tempo.
    - keepalives: detecta conexão TCP morta em ~seconds (idle + interval * count),
      evitando que a requisição fique presa indefinidamente aguardando resposta.
    """
    intervalo = 10
    ocioso = max(seconds - intervalo * 9, 1)
    return {
        "connect_timeout": seconds,
        "options": f"-c statement_timeout={seconds * 1000}",
        "keepalives": 1,
        "keepalives_idle": ocioso,
        "keepalives_interval": intervalo,
        "keepalives_count": 9,
    }


DB_TIMEOUT_SECONDS = _timeout_seconds()

# Tamanho do pool POR PROCESSO. O gunicorn roda 3 workers de 4 threads
# (gunicorn_config.py), então cada worker atende no máximo 4 requisições ao
# mesmo tempo e não precisa de mais que 4 conexões; o overflow cobre o pico.
#
#     (4 + 2) x 3 workers = 18 conexões
#
# O banco tem max_connections = 100. A configuração anterior (15 + 10 de
# overflow padrão) pedia 25 por worker — 75 só desta API, e 150 quando eram 6
# workers, acima do teto. Mexeu em `threads` ou `workers`? Refaça a conta.
engine = create_engine(
    DATABASE_URL,
    pool_size=4,
    max_overflow=2,
    pool_pre_ping=True,  # bool, não inteiro
    echo=False,
    connect_args=connection_timeout(DB_TIMEOUT_SECONDS),
)

Base = declarative_base()

# Fábrica de sessões única
_SessionFactory = sessionmaker(bind=engine)
SessionLocal = _SessionFactory
Session = scoped_session(_SessionFactory)

def get_db():
    """Usado pelos repositories"""
    return Session()

def close_db():
    """Usado no teardown da aplicação"""
    Session.remove()