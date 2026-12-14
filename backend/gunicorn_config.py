# Gunicorn configuration file

# Bind to this address and port
bind = "0.0.0.0:5000"

# Number of workers (recommended: 2*CPU + 1)
workers = 3

# Number of threads per worker
threads = 4

# Worker class - using sync for simplicity
worker_class = "gthread"

# Timeout for requests
timeout = 120

# Keep-alive timeout
keepalive = 5

# Logging
accesslog = "-"
errorlog = "-"
loglevel = "info"

# Preload the application before workers are forked
preload_app = False

def post_fork(server, worker):
    """Cada worker com o seu próprio pool.

    O engine é criado no import de core.db, antes do fork. Sem descartar aqui,
    conexões abertas antes do fork seriam compartilhadas entre os processos.
    """
    from core.db import engine
    engine.dispose()