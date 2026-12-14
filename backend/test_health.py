"""Health check do banco usando SQLite em memória (sem PostgreSQL real)."""

import unittest
from unittest.mock import patch

from flask import Flask
from sqlalchemy import create_engine

with patch("core.logger.configure_logging"):
    from core import db as database
    from core.health.routes import bp


class HealthTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(bp, url_prefix="/api/v1/health")
        self.client = app.test_client()

    def test_banco_respondendo(self):
        engine = create_engine("sqlite://")
        with patch.object(database, "engine", engine):
            response = self.client.get("/api/v1/health/db")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["data"]["database"], "ok")
        self.assertIsInstance(payload["data"]["latency_ms"], float)

    def test_banco_indisponivel_sem_vazar_detalhes(self):
        # Caminho inexistente força OperationalError na conexão.
        engine = create_engine("sqlite:////caminho/inexistente/senha-secreta.db")
        with patch.object(database, "engine", engine):
            response = self.client.get("/api/v1/health/db")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["error"]["code"], "DATABASE_UNAVAILABLE")
        self.assertNotIn("senha-secreta", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
