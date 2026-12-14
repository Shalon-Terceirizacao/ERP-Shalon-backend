"""Regressão da delegação do service de RH, sem acesso ao banco."""

import unittest
from unittest.mock import patch

with patch("core.logger.configure_logging"):
    from modules.rh import service


class ContraChequeServiceTest(unittest.TestCase):
    def test_listagem_delega_uma_vez_e_preserva_resultado(self):
        from core.models.contracheques import contracheques

        for result in ([], [contracheques(colaborador_id=1)]):
            with self.subTest(quantidade=len(result)), patch.object(
                service.rh_repository, "get_contra_cheque", return_value=result
            ) as repository:
                self.assertIs(service.get_contra_cheque(1), result)
                repository.assert_called_once_with(1)

    def test_erro_do_repository_nao_causa_nova_chamada(self):
        with patch.object(
            service.rh_repository, "get_contra_cheque", side_effect=RuntimeError("teste")
        ) as repository:
            with self.assertRaisesRegex(RuntimeError, "teste"):
                service.get_contra_cheque(1)
            repository.assert_called_once_with(1)

    def test_consulta_por_competencia_preserva_delegacao(self):
        result = []
        with patch.object(
            service.rh_repository,
            "get_contra_cheque_by_colaborador_e_vigencia_repo",
            return_value=result,
        ) as repository:
            self.assertIs(
                service.get_contra_cheque_by_colaborador_e_vigencia_service(1, 2, 2026),
                result,
            )
            repository.assert_called_once_with(1, 2, 2026)


if __name__ == "__main__":
    unittest.main()
