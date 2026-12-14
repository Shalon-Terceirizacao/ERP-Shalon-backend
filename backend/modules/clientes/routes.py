from flask import Blueprint, request, jsonify
from flasgger import swag_from
from modules.clientes import service as client_service

bp = Blueprint('clientes', __name__)


@bp.get('/')
@swag_from({
    "tags": ["Clientes"],
    "summary": "Listar clientes",
    "description": "Retorna a listagem de clientes cadastrados. O endpoint pode ser usado para obter todos os registros disponíveis.",
    "parameters": [{
        "name": "limit",
        "in": "query",
        "type": "string",
        "required": False,
        "description": "Limite opcional da consulta.",
        "default": "max"
    }],
    "responses": {
        "200": {"description": "Clientes retornados com sucesso."},
        "404": {"description": "Nenhum cliente encontrado."},
        "500": {"description": "Erro interno do servidor."}
    }
})
def get_Clients_request(limit: str | int='max')-> dict:
    try:
        clientes = client_service.get_clients()

        if clientes:
            return jsonify(clientes), 200
        else:
            return jsonify({"message": "No clients found"}), 404

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.get('/clientes/cnpj/<int:cnpj>')
@swag_from({
    "tags": ["Clientes"],
    "summary": "Buscar cliente por CNPJ",
    "description": "Consulta um cliente específico com base no número do CNPJ informado na rota.",
    "parameters": [{
        "name": "cnpj",
        "in": "path",
        "type": "integer",
        "required": True,
        "description": "CNPJ do cliente sem máscara."
    }],
    "responses": {
        "200": {"description": "Cliente localizado."},
        "404": {"description": "Cliente não encontrado."}
    }
})
def get_client_by_id(cnpj: str="") -> dict:
    return {}


@bp.get('/clientes/name/<name>')
@swag_from({
    "tags": ["Clientes"],
    "summary": "Buscar cliente por nome",
    "description": "Consulta clientes por nome, conforme valor informado na rota.",
    "parameters": [{
        "name": "name",
        "in": "path",
        "type": "string",
        "required": True,
        "description": "Nome do cliente a ser pesquisado."
    }],
    "responses": {
        "200": {"description": "Resultado da busca por nome."},
        "404": {"description": "Nenhum cliente encontrado."}
    }
})
def get_clients_by_name(name: str) -> dict:
    return {}