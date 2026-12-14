"""Limites e normalização dos filtros, sem Flask app ou banco de dados."""

import unittest

from werkzeug.datastructures import MultiDict

from modules.rh.validacoes import validar_parametros_contracheque


class ParametrosContraChequeTest(unittest.TestCase):
    def test_parametros_opcionais(self):
        self.assertEqual(validar_parametros_contracheque(MultiDict()), {
            "colaborador_id": None, "mes": None, "ano": None, "limit": 50, "offset": 0,
        })

    def test_limites_inclusivos(self):
        for campo, valores in (
            ("colaborador_id", (1, 2147483647)), ("mes", (1, 12)),
            ("ano", (1900, 2100)), ("per_page", (1, 100)),
        ):
            for valor in valores:
                with self.subTest(campo=campo, valor=valor):
                    filtros = validar_parametros_contracheque(MultiDict({campo: str(valor)}))
                    self.assertEqual(filtros["limit" if campo == "per_page" else campo], valor)

    def test_erro_descritivo_para_intervalo_ou_formato_invalido(self):
        for campo, valores in (
            ("colaborador_id", ("0", "-1", "2147483648", "1.5", "abc", "", " 1", "True")),
            ("mes", ("0", "13", "2.5", "", "１２")),
            ("ano", ("1899", "2101", "0", "2026.0", "26", "", "9" * 100)),
            ("vigencia_ano", ("1899", "2101")),
        ):
            for valor in valores:
                with self.subTest(campo=campo, valor=valor), self.assertRaisesRegex(ValueError, campo):
                    validar_parametros_contracheque(MultiDict({campo: valor}))

    def test_aliases_compativeis(self):
        filtros = validar_parametros_contracheque(MultiDict({
            "mes": "02", "vigencia_mes": "2", "ano": "2026", "vigencia_ano": "2026",
        }))
        self.assertEqual((filtros["mes"], filtros["ano"]), (2, 2026))

    def test_limit_offset_normalizados_e_compatibilidade(self):
        for parametros, limit, offset in (
            ({}, 50, 0), ({"offset": "0"}, 50, 0),
            ({"limit": "2", "offset": "3"}, 2, 3),
            ({"page": "2"}, 20, 20), ({"per_page": "5"}, 5, 0),
        ):
            with self.subTest(parametros=parametros):
                filtros = validar_parametros_contracheque(MultiDict(parametros))
                self.assertEqual((filtros["limit"], filtros["offset"]), (limit, offset))

    def test_aliases_conflitantes_e_repeticoes(self):
        for parametros in (
            MultiDict([("mes", "2"), ("mes", "3")]),
            MultiDict({"mes": "2", "vigencia_mes": "3"}),
            MultiDict({"ano": "2026", "vigencia_ano": "2025"}),
        ):
            with self.assertRaises(ValueError):
                validar_parametros_contracheque(parametros)

    def test_competencia_textual_nao_e_interpretada_implicitamente(self):
        for valor in ("02/2026", "2026-02"):
            with self.assertRaisesRegex(ValueError, "use colaborador_id, mes, ano"):
                validar_parametros_contracheque(MultiDict({"competencia": valor}))


if __name__ == "__main__":
    unittest.main()
