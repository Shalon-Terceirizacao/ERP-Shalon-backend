import functools
from datetime import datetime, timedelta, timezone
from typing import cast

import jwt
from flask import g, jsonify, request

from core.config import Config


def generate_token(user_id: str, role: str) -> str:
    payload = {
        "sub": user_id,
        "role": role,
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(
                   hours=6)
    }
    # Config.validate exige a chave na inicialização da aplicação.
    return jwt.encode(payload, cast(str, Config.JWT_SECRET_KEY), algorithm="HS256")

def decode_token(token: str) -> dict:
    """
        Function to decode and validate a JWT token.
        @param token: str
        @return dict with token payload
    """
    
    payload = jwt.decode(
        token,
        cast(str, Config.JWT_SECRET_KEY),
        algorithms=["HS256"],
        options={"require": ["sub", "role", "exp"]},
    )
    if not isinstance(payload["sub"], str) or not payload["sub"].strip():
        raise jwt.InvalidTokenError("Identidade ausente ou inválida")
    if not isinstance(payload["role"], str) or not payload["role"].strip():
        raise jwt.InvalidTokenError("Perfil ausente ou inválido")
    return payload


def _auth_error(code: str, message: str, status: int):
    response = jsonify({"success": False, "error": {"code": code, "message": message}})
    if status == 401:
        response.headers["WWW-Authenticate"] = "Bearer"
    return response, status

def require_auth(*allowed_roles):
    """
    Uso: @require_auth("admin", "gerencia")
    Se allowed_roles vazio, aceita qualquer role autenticado.
    """
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return _auth_error("TOKEN_MISSING", "Token ausente", 401)
            try:
                token = auth_header.split(" ")[1]
                payload = decode_token(token)
            except jwt.ExpiredSignatureError:
                return _auth_error("TOKEN_EXPIRED", "Token expirado", 401)
            except jwt.InvalidTokenError:
                return _auth_error("TOKEN_INVALID", "Token inválido", 401)

            if allowed_roles and payload.get("role") not in allowed_roles:
                return _auth_error("FORBIDDEN", "Sem permissão", 403)

            # Disponível em g para qualquer camada na mesma requisição
            g.user_id = payload["sub"]
            g.user_role = payload["role"]
            return fn(*args, **kwargs)
        return wrapper
    return decorator
