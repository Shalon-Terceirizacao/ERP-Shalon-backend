# Lib imports 
from flask import Flask
from flask_cors import CORS
from core.config import Config
from core.middlewares import register_middlewares
from core.db import close_db
from core.logger import configure_logging

# Inicializa o logging do sistema antes de criar a aplicação
configure_logging()
#=== 

# Modules imports
from modules.clientes.routes import bp as clientes_bp
from core.users.routes import bp as users_bp
from modules.contratos.routes import bp as contratos_bp
from modules.trello.routes import bp as trello_bp
# from modules.contratos.routes import bp as contratos_bp
from modules.rh.routes import bp as rh_bp

#===
# Models

from core.models.clientes import Clientes
from core.models.contas import Conta
from core.models.users import Users


#== 


def create_app():
    Config.validate()  # Falha rápido se env incompleto

    app = Flask(__name__)
    CORS(app)
    register_middlewares(app)

    # Blueprints
    app.register_blueprint(clientes_bp, url_prefix="/api/v1/clientes")
    app.register_blueprint(users_bp, url_prefix="/api/v1/users")
    app.register_blueprint(contratos_bp, url_prefix="/api/v1/contratos")
    app.register_blueprint(trello_bp, url_prefix="/api/v1/trello")
    app.register_blueprint(rh_bp, url_prefix="/api/v1/rh")
    # Teardown da sessão do banco
    @app.teardown_appcontext
    def shutdown_session(exception=None):
        close_db()

    return app

app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=Config.DEBUG)