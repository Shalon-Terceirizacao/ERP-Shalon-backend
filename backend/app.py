# Lib imports 
from flask import Flask
from flask_cors import CORS
from core.config import Config
from core.middlewares import register_middlewares
from core.db import close_db
from core.logger import configure_logging
from flasgger import Swagger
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
from modules.colaboradores.routes import bp as colaboradores_bp
from core.health.routes import bp as health_bp
from modules.dashboard.routes import bp as dashboard_bp
from modules.prestadores.routes import bp as prestadores_bp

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
    Swagger(app, template={
        "swagger": "2.0",
        "info": {
            "title": "Shalon ERP API",
            "version": "1.0.0",
            "description": (
                "Documentação das rotas principais do backend do ERP Shalon. "
                "A API expõe autenticação, clientes, contratos, Trello e dados de RH. "
                "Os endpoints são organizados por módulos e podem ser testados diretamente na interface Swagger."
            )
        },
        "securityDefinitions": {
            "Bearer": {
                "type": "apiKey",
                "name": "Authorization",
                "in": "header",
                "description": "Token JWT no formato: Bearer {token}"
            }
        },
        "tags": [
            {"name": "Autenticação", "description": "Registro, login e logout de usuários."},
            {"name": "Clientes", "description": "Consulta de clientes por limite e filtro."},
            {"name": "Contratos", "description": "Criação e gestão de contratos."},
            {"name": "Trello", "description": "Integração com cartões e sincronização do Trello."},
            {"name": "Dashboard", "description": "Resumo operacional: colaboradores, férias e substituições."},
            {"name": "Health", "description": "Verificação de saúde da API e do banco."},
            {"name": "Colaboradores", "description": "Total de colaboradores e busca por CPF."},
            {"name": "RH", "description": "Consulta de contra-cheques e manutenção de dados do módulo de recursos humanos."},
            {"name": "Prestadores de serviço", "description": "Cadastro, listagem e edição de prestadores de serviço."}
        ]
    })
    # Blueprints
    app.register_blueprint(clientes_bp, url_prefix="/api/v1/clientes")
    app.register_blueprint(users_bp, url_prefix="/api/v1/users")
    app.register_blueprint(contratos_bp, url_prefix="/api/v1/contratos")
    app.register_blueprint(trello_bp, url_prefix="/api/v1/trello")
    app.register_blueprint(rh_bp, url_prefix="/api/v1/rh")
    app.register_blueprint(colaboradores_bp, url_prefix="/api/v1/colaboradores")
    app.register_blueprint(health_bp, url_prefix="/api/v1/health")
    app.register_blueprint(dashboard_bp, url_prefix="/api/v1/dashboard")
    app.register_blueprint(prestadores_bp, url_prefix="/api/v1/prestadores-servico")
    # Teardown da sessão do banco
    @app.teardown_appcontext
    def shutdown_session(exception=None):
        close_db()

    return app

app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=Config.DEBUG)