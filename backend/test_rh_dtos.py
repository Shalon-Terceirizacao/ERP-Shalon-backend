"""Testes isolados do DTO de contra-cheque, sem conexão ao banco."""

import json
import subprocess
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import cast
from uuid import UUID

from modules.rh.dtos import ContraChequeMetadadosDTO


class ContraChequeMetadadosDTOTest(unittest.TestCase):
    def test_conversao_nao_acessa_pdf_ou_metadados(self):
        class Registro:
            contra_cheque_id = UUID("4bb19635-c917-4200-b59e-158cdd653fbd")
            colaborador_id = 1
            vigencia_mes = 2
            vigencia_ano = 2026

            @property
            def pdf(self):
                raise AssertionError("PDF não deve ser acessado")

            @property
            def metadados(self):
                raise AssertionError("JSONB não deve ser acessado")

        from core.models.contracheques import contracheques

        dto = ContraChequeMetadadosDTO.from_model(cast(contracheques, Registro()))
        payload = json.loads(json.dumps(dto.to_dict()))
        self.assertEqual(payload, {
            "id": str(Registro.contra_cheque_id),
            "colaborador_id": 1,
            "competencia": "2026-02-01",
            "valor_bruto": None,
            "valor_liquido": None,
            "data_envio": None,
        })

    def test_conversao_do_model_sqlalchemy(self):
        from core.models.contracheques import contracheques

        model = contracheques(
            contra_cheque_id=UUID("4bb19635-c917-4200-b59e-158cdd653fbd"),
            colaborador_id=1,
            vigencia_mes=12,
            vigencia_ano=2026,
        )
        dto = ContraChequeMetadadosDTO.from_model(model)
        self.assertEqual(dto.id, model.contra_cheque_id)
        self.assertEqual(dto.competencia, date(2026, 12, 1))

    def test_serializacao_preserva_precisao_e_zero(self):
        dto = ContraChequeMetadadosDTO(
            id=UUID("4bb19635-c917-4200-b59e-158cdd653fbd"),
            colaborador_id=1,
            competencia=date(2026, 2, 1),
            valor_bruto=Decimal("12345678901234567890.12"),
            valor_liquido=Decimal("0.00"),
            data_envio=date(2026, 3, 5),
        )
        payload = json.loads(json.dumps(dto.to_dict()))
        self.assertEqual(payload["valor_bruto"], "12345678901234567890.12")
        self.assertEqual(payload["valor_liquido"], "0.00")
        self.assertEqual(payload["data_envio"], "2026-03-05")

    def test_competencia_invalida(self):
        from core.models.contracheques import contracheques

        for ano, mes in ((2026, 0), (2026, 13), (0, 1)):
            with self.subTest(ano=ano, mes=mes):
                model = contracheques(vigencia_ano=ano, vigencia_mes=mes)
                with self.assertRaises(ValueError):
                    ContraChequeMetadadosDTO.from_model(model)

    def test_importacao_do_dto_independe_do_banco(self):
        result = subprocess.run(
            [sys.executable, "-c", (
                "import sys; import modules.rh.dtos; "
                "assert 'core.db' not in sys.modules; "
                "assert 'core.models.contracheques' not in sys.modules"
            )],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
