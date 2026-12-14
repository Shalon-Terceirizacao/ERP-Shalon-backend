"""Consultas reais em SQLite isolado; sem acesso ao PostgreSQL configurado."""

import unittest
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from modules.rh.dtos import ContraChequeMetadadosDTO

# A importação não deve criar arquivos de log durante os testes.
with patch("core.logger.configure_logging"):
    from modules.rh import repository


class ContraChequeRepositoryTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        # DDL de teste: evita criar os models PostgreSQL e sua FK externa.
        with self.engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE conta (conta_id TEXT UNIQUE, ativo BOOLEAN)")
            connection.exec_driver_sql("CREATE TABLE usuarios (user_id TEXT, conta_id TEXT, tipo_id INTEGER)")
            connection.exec_driver_sql("CREATE TABLE colaboradores (colaborador_id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql(
                "CREATE TABLE conta_colaborador (conta_id TEXT PRIMARY KEY, "
                "colaborador_id INTEGER NOT NULL UNIQUE)"
            )
            for number, tipo, ativo in ((1, 1, True), (2, 3, True), (3, 3, True), (4, 1, False), (5, 3, True), (6, 1, True)):
                connection.exec_driver_sql("INSERT INTO conta VALUES (?, ?)", (f"{number:032x}", ativo))
                connection.exec_driver_sql("INSERT INTO usuarios VALUES (?, ?, ?)", (f"{number:032x}", f"{number:032x}", tipo))
            connection.exec_driver_sql("INSERT INTO usuarios VALUES (?, ?, ?)", (f"{7:032x}", f"{6:032x}", 3))
            for number in (1, 2):
                connection.exec_driver_sql("INSERT INTO colaboradores VALUES (?)", (number,))
                connection.exec_driver_sql("INSERT INTO conta_colaborador VALUES (?, ?)", (f"{number + 1:032x}", number))
            connection.exec_driver_sql(
                "CREATE TABLE contra_cheques (contra_cheque_id TEXT PRIMARY KEY, "
                "colaborador_id INTEGER, vigencia_mes INTEGER, vigencia_ano INTEGER, "
                "metadados JSON, pdf BLOB)"
            )
            for number, colaborador, mes, ano in (
                (1, 1, 2, 2026), (2, 1, 3, 2026),
                (3, 2, 2, 2026), (4, 1, 2, 2025),
            ):
                connection.exec_driver_sql(
                    "INSERT INTO contra_cheques VALUES (?, ?, ?, ?, ?, ?)",
                    (f"{number:032x}", colaborador, mes, ano, '{}', b'pdf-teste'),
                )
        self.sql = []
        event.listen(self.engine, "before_cursor_execute", self.capture_sql)
        self.patch = patch.object(repository, "SessionLocal", sessionmaker(bind=self.engine))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def capture_sql(self, conn, cursor, statement, parameters, context, executemany):
        self.sql.append(statement)

    def assert_metadata_only(self, results):
        self.assertTrue(results)
        self.assertEqual(len(self.sql), 1)
        self.assertNotIn("pdf", self.sql[0].lower())
        for model in results:
            state = inspect(model)
            self.assertTrue(state.detached)
            self.assertEqual(state.unloaded, {"pdf"})
            self.assertEqual(model.metadados, {})
            payload = ContraChequeMetadadosDTO.from_model(model).to_dict()
            self.assertNotIn("pdf", payload)
        self.assertEqual(len(self.sql), 1)

    def test_lista_filtra_colaborador_sem_pdf(self):
        results = repository.get_contra_cheque(1)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(model.colaborador_id == 1 for model in results))
        self.assert_metadata_only(results)

    def test_competencia_filtra_colaborador_mes_e_ano_sem_pdf(self):
        results = repository.get_contra_cheque_by_colaborador_e_vigencia_repo(1, 2, 2026)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].vigencia_mes, 2)
        self.assertEqual(results[0].vigencia_ano, 2026)
        self.assert_metadata_only(results)

    def test_sem_registros(self):
        self.assertEqual(repository.get_contra_cheque(99), [])
        self.assertEqual(repository.get_contra_cheque_by_colaborador_e_vigencia_repo(1, 12, 2026), [])

    def test_pdf_por_id_retorna_bytes_e_seleciona_so_pdf(self):
        for identidade in (UUID(int=1), str(UUID(int=1))):
            self.sql.clear()
            self.assertEqual(repository.get_pdf_by_id(identidade), b"pdf-teste")
            self.assertEqual(len(self.sql), 1)
            projection = self.sql[0].split("FROM", 1)[0].lower()
            self.assertIn("contra_cheques.pdf", projection)
            for column in ("contra_cheque_id", "colaborador_id", "vigencia_mes", "vigencia_ano", "metadados"):
                self.assertNotIn(column, projection)

    def test_pdf_ausente_e_uuid_invalido(self):
        self.assertIsNone(repository.get_pdf_by_id(UUID(int=99)))
        with patch.object(repository, "SessionLocal") as session:
            with self.assertRaises(ValueError):
                repository.get_pdf_by_id("uuid-invalido")
            session.assert_not_called()

    def test_pdf_vazio_nao_e_confundido_com_ausente(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE contra_cheques SET pdf = ? WHERE contra_cheque_id = ?", (b"", f"{1:032x}"))
        self.assertEqual(repository.get_pdf_by_id(UUID(int=1)), b"")

    def test_falha_na_busca_pdf_propaga_e_fecha_sessao(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE contra_cheques")
        session = sessionmaker(bind=self.engine)()
        self.addCleanup(session.close)
        with (
            patch.object(repository, "SessionLocal", return_value=session),
            patch.object(session, "close", wraps=session.close) as close,
            self.assertLogs("contracheques_repository", level="ERROR") as logs,
        ):
            with self.assertRaises(OperationalError):
                repository.get_pdf_by_id(UUID(int=1))
            close.assert_called_once_with()
            self.assertIn("OperationalError", logs.output[0])
            self.assertNotIn("SELECT", logs.output[0])

    def test_ordem_por_ano_mes_e_desempate_consistente_entre_paginas(self):
        with self.engine.begin() as connection:
            for number, mes, ano in ((7, 3, 2026), (6, 12, 2025), (5, 1, 2026)):
                connection.exec_driver_sql(
                    "INSERT INTO contra_cheques VALUES (?, ?, ?, ?, ?, ?)",
                    (f"{number:032x}", 1, mes, ano, '{}', b'pdf-teste'),
                )
        esperado = [2, 7, 1, 5, 6, 4]
        resultados = repository.get_contra_cheque(1)
        self.assertEqual([model.contra_cheque_id.int for model in resultados], esperado)
        self.assertEqual(
            [(model.vigencia_ano, model.vigencia_mes) for model in resultados],
            [(2026, 3), (2026, 3), (2026, 2), (2026, 1), (2025, 12), (2025, 2)],
        )
        paginados = []
        for offset in (0, 2, 4):
            pagina, total = repository.listar_contra_cheques(colaborador_id=1, limit=2, offset=offset)
            self.assertEqual(total, 6)
            paginados.extend(model.contra_cheque_id.int for model in pagina)
        self.assertEqual(paginados, esperado)
        competencia = repository.get_contra_cheque_by_colaborador_e_vigencia_repo(1, 3, 2026)
        self.assertEqual([model.contra_cheque_id.int for model in competencia], [2, 7])

    def test_erro_real_do_banco_propagado_pelo_service_com_log_e_sessao_fechada(self):
        from modules.rh import service

        # Falha real e controlada apenas no SQLite em memória deste teste.
        with self.engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE contra_cheques")

        for method, args in (
            (service.get_contra_cheque, (1,)),
            (service.get_contra_cheque_by_colaborador_e_vigencia_service, (1, 2, 2026)),
        ):
            session = sessionmaker(bind=self.engine)()
            self.addCleanup(session.close)
            with (
                self.subTest(method=method.__name__),
                patch.object(repository, "SessionLocal", return_value=session),
                patch.object(session, "close", wraps=session.close) as close,
                self.assertLogs("contracheques_repository", level="ERROR") as logs,
            ):
                with self.assertRaises(OperationalError):
                    method(*args)
                close.assert_called_once_with()
                self.assertEqual(len(logs.records), 1)
                self.assertIn("OperationalError", logs.output[0])
                self.assertNotIn("SELECT", logs.output[0])

    def test_erro_inesperado_tambem_propaga_e_fecha_sessao(self):
        for method, args in (
            (repository.get_contra_cheque, (1,)),
            (repository.get_contra_cheque_by_colaborador_e_vigencia_repo, (1, 2, 2026)),
        ):
            session = sessionmaker(bind=self.engine)()
            self.addCleanup(session.close)
            error = RuntimeError("falha de teste")
            with (
                self.subTest(method=method.__name__),
                patch.object(repository, "SessionLocal", return_value=session),
                patch.object(session, "query", side_effect=error),
                patch.object(session, "close", wraps=session.close) as close,
            ):
                with self.assertRaises(RuntimeError) as caught:
                    method(*args)
                self.assertIs(caught.exception, error)
                close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
