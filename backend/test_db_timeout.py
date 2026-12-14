"""Configuração de timeout das conexões com o PostgreSQL."""

import os
import unittest
from unittest.mock import patch

from core import db


class ConnectionTimeoutTest(unittest.TestCase):
    def test_parametros_maiores_que_dois_minutos(self):
        args = db.connection_timeout(150)
        self.assertEqual(args["connect_timeout"], 150)
        self.assertEqual(args["options"], "-c statement_timeout=150000")
        detecao = args["keepalives_idle"] + args["keepalives_interval"] * args["keepalives_count"]
        self.assertEqual(detecao, 150)

    def test_leitura_do_ambiente(self):
        for valor, esperado in (("", 150), ("abc", 150), ("-5", 150), ("60", 121), ("300", 300)):
            with self.subTest(valor=valor), patch.dict(os.environ, {"DB_TIMEOUT_SECONDS": valor}):
                self.assertEqual(db._timeout_seconds(), esperado)

    def test_engine_usa_timeout(self):
        self.assertGreater(db.DB_TIMEOUT_SECONDS, 120)


if __name__ == "__main__":
    unittest.main()
