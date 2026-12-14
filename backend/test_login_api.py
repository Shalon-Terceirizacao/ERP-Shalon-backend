
import json
import sys
import os
from app import create_app
from core.db import SessionLocal, engine
from core.models.contas import Conta
from core.models.users import Users
from sqlalchemy import text

def test_login_flow():
    app = create_app()
    app.config['TESTING'] = True
    client = app.test_client()

    # 1. Limpar dados de teste se existirem
    db = SessionLocal()
    try:
        test_email = "test@example.com"
        conta = db.query(Conta).filter(Conta.email == test_email).first()
        if conta:
            db.query(Users).filter(Users.conta_id == conta.conta_id).delete()
            db.delete(conta)
            db.commit()
            print("Dados de teste anteriores removidos.")
    except Exception as e:
        print(f"Aviso ao limpar dados: {e}")
    finally:
        db.close()

    # 2. Registrar um usuário
    register_data = {
        "name": "testuser",
        "email": "test@example.com",
        "recoveryEmail": "recovery@example.com",
        "password": "testpassword"
    }
    
    print("\nTentando registrar usuário...")
    response = client.post('/api/v1/users/register', 
                            data=json.dumps(register_data),
                            content_type='application/json')
    
    print(f"Status Registro: {response.status_code}")
    print(f"Resposta Registro: {response.data.decode()}")
    
    if response.status_code != 201:
        print("❌ Falha no registro")
        return

    # 3. Tentar login
    login_data = {
        "email": "test@example.com",
        "password": "testpassword"
    }
    
    print("\nTentando fazer login...")
    response = client.post('/api/v1/users/login', 
                            data=json.dumps(login_data),
                            content_type='application/json')
    
    print(f"Status Login: {response.status_code}")
    print(f"Resposta Login: {response.data.decode()}")
    
    if response.status_code == 200:
        data = json.loads(response.data)
        if "token" in data:
            print("✅ Login funcionou 100%!")
        else:
            print("❌ Token não encontrado na resposta")
    else:
        print(f"❌ Falha no login: {response.status_code}")

if __name__ == "__main__":
    test_login_flow()
