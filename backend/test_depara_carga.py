"""Testes do carregador do de-para (scripts/carregar_depara_departamento.py).

Cobre a leitura da planilha e a resolução do contrato — as partes puras, sem
banco.

POR QUE ESTES TESTES EXISTEM
    A primeira versão do script **relatava sucesso sem carregar a revisão**.
    Rodado com `--conferido-por` sobre uma planilha cuja coluna
    `CONTRATO_numero` estava vazia, ele recarregava as 60 sugestões
    automáticas, imprimia "Linhas gravadas: 60" e dava commit. Quem revisou a
    planilha e salvou em outro lugar via uma mensagem de sucesso e um banco
    inalterado.

    O mesmo valia para planilha salva pelo Excel em português, que usa ';':
    lida com ',', nenhuma coluna era encontrada e todas as linhas eram puladas
    em silêncio.
"""

import csv
import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

RAIZ = Path(__file__).resolve().parent

# O carregador é um script, não um módulo do pacote: importado pelo caminho.
_spec = importlib.util.spec_from_file_location(
    "carregar_depara", RAIZ / "scripts" / "carregar_depara_departamento.py"
)
carregador = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(carregador)

CAMPOS = [
    "departamento", "colaboradores", "status", "alerta", "orgao_identificado",
    "contrato_sugerido", "qtd_opcoes", "opcoes", "funcionarios_previstos",
    "origem", "texto_equivalente_no_depara_anterior",
    "CONTRATO_numero", "OBSERVACAO",
]

ORGAO_A = "PREFEITURA MUNICIPAL DE CARUARU - SECRETARIA DE EDUCAÇÃO"
ORGAO_B = "SECRETARIA DE EDUCAÇÃO E ESPORTES DO ESTADO DE SÃO PAULO"


def linha(**campos) -> dict:
    base = {campo: "" for campo in CAMPOS}
    base.update(campos)
    return base


def escrever(pasta: Path, linhas: list[dict], separador=",", campos=None) -> Path:
    caminho = pasta / "planilha.csv"
    with caminho.open("w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.DictWriter(
            arquivo, fieldnames=campos or CAMPOS, delimiter=separador
        )
        escritor.writeheader()
        escritor.writerows(linhas)
    return caminho


class LerPlanilhaTest(unittest.TestCase):
    def setUp(self):
        pasta = TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)

    def test_le_separador_virgula(self):
        caminho = escrever(self.pasta, [linha(departamento="ALEPE 077/2023")])
        lidas = carregador.ler_planilha(caminho)
        self.assertEqual(lidas[0]["departamento"], "ALEPE 077/2023")

    def test_le_separador_ponto_e_virgula(self):
        """O Excel em português salva assim. Era o caso que passava em branco."""
        caminho = escrever(
            self.pasta, [linha(departamento="ALEPE 077/2023")], separador=";"
        )
        lidas = carregador.ler_planilha(caminho)
        self.assertEqual(lidas[0]["departamento"], "ALEPE 077/2023")
        self.assertIn("CONTRATO_numero", lidas[0])

    def test_arquivo_sem_as_colunas_e_recusado(self):
        caminho = self.pasta / "outro.csv"
        caminho.write_text("nome,idade\nAna,30\n", encoding="utf-8")
        with self.assertRaises(carregador.PlanilhaInvalida) as ctx:
            carregador.ler_planilha(caminho)
        mensagem = str(ctx.exception)
        self.assertIn("CONTRATO_numero", mensagem)
        # A mensagem precisa ajudar a descobrir a causa.
        self.assertIn("Separador detectado", mensagem)
        self.assertIn("nome", mensagem)

    def test_planilha_sem_linhas_e_recusada(self):
        caminho = escrever(self.pasta, [])
        with self.assertRaises(carregador.PlanilhaInvalida):
            carregador.ler_planilha(caminho)

    def test_coluna_que_falta_aparece_na_mensagem(self):
        campos = [c for c in CAMPOS if c != "CONTRATO_numero"]
        caminho = escrever(
            self.pasta, [{c: "" for c in campos}], campos=campos
        )
        with self.assertRaises(carregador.PlanilhaInvalida) as ctx:
            carregador.ler_planilha(caminho)
        self.assertIn("CONTRATO_numero", str(ctx.exception))


class ResolverTest(unittest.TestCase):
    """A identidade do contrato é (órgão, número), nunca o número sozinho."""

    def setUp(self):
        self.a = uuid4()   # 010/2024 do órgão A
        self.b = uuid4()   # 010/2024 do órgão B — mesmo número!
        self.unico = uuid4()
        self.por_chave = {
            ("010/2024", carregador.normalizar(ORGAO_A)): self.a,
            ("010/2024", carregador.normalizar(ORGAO_B)): self.b,
            ("077/2023", carregador.normalizar(ORGAO_A)): self.unico,
        }
        self.por_numero = {"010/2024": [self.a, self.b], "077/2023": [self.unico]}

    def _resolver(self, dados):
        return carregador.resolver(dados, self.por_chave, self.por_numero)

    def test_resolvido_entra_como_nao_confirmado(self):
        contrato, confirmado, recusa = self._resolver(linha(
            status="RESOLVIDO", contrato_sugerido="077/2023",
            orgao_identificado=ORGAO_A,
        ))
        self.assertEqual(contrato, self.unico)
        self.assertFalse(confirmado)
        self.assertIsNone(recusa)

    def test_contrato_numero_preenchido_entra_como_confirmado(self):
        contrato, confirmado, recusa = self._resolver(linha(
            status="ESCOLHER", CONTRATO_numero="077/2023",
            ORGAO_CONFIRMADO=ORGAO_A, orgao_identificado=ORGAO_A,
        ))
        self.assertEqual(contrato, self.unico)
        self.assertTrue(confirmado)
        self.assertIsNone(recusa)

    def test_decisao_humana_vence_a_sugestao_do_script(self):
        """A planilha pode trazer sugestão e decisão diferentes."""
        contrato, confirmado, _ = self._resolver(linha(
            status="RESOLVIDO", contrato_sugerido="010/2024",
            CONTRATO_numero="077/2023", orgao_identificado=ORGAO_A,
        ))
        self.assertEqual(contrato, self.unico)
        self.assertTrue(confirmado)

    def test_numero_repetido_desempatado_pelo_orgao(self):
        for orgao, esperado in ((ORGAO_A, self.a), (ORGAO_B, self.b)):
            with self.subTest(orgao=orgao):
                contrato, _, recusa = self._resolver(linha(
                    status="RESOLVIDO", contrato_sugerido="010/2024",
                    orgao_identificado=orgao,
                ))
                self.assertEqual(contrato, esperado)
                self.assertIsNone(recusa)

    def test_numero_repetido_sem_orgao_e_recusado(self):
        """Adivinhar aqui ligaria colaboradores ao contrato de outro órgão."""
        contrato, _, recusa = self._resolver(linha(
            status="RESOLVIDO", contrato_sugerido="010/2024",
        ))
        self.assertIsNone(contrato)
        self.assertIn("não desempata", recusa)

    def test_numero_repetido_com_orgao_ambiguo_e_recusado(self):
        contrato, _, recusa = self._resolver(linha(
            status="RESOLVIDO", contrato_sugerido="010/2024",
            orgao_identificado=f"{ORGAO_A} | {ORGAO_B}",
        ))
        self.assertIsNone(contrato)
        self.assertIsNotNone(recusa)

    def test_contrato_inexistente_e_recusado(self):
        contrato, _, recusa = self._resolver(linha(
            status="RESOLVIDO", contrato_sugerido="999/2099",
        ))
        self.assertIsNone(contrato)
        self.assertIn("não existe", recusa)

    def test_escolher_sem_decisao_fica_de_fora_sem_recusa(self):
        """Não é erro: é linha que ainda espera uma pessoa."""
        contrato, _, recusa = self._resolver(linha(
            status="ESCOLHER", contrato_sugerido="", orgao_identificado=ORGAO_A,
        ))
        self.assertIsNone(contrato)
        self.assertIsNone(recusa)

    def test_conferir_nao_entra_automaticamente(self):
        """CONFERIR tem sinal contraditório: só entra por decisão humana."""
        contrato, _, recusa = self._resolver(linha(
            status="CONFERIR", contrato_sugerido="077/2023",
            orgao_identificado=ORGAO_A,
        ))
        self.assertIsNone(contrato)
        self.assertIsNone(recusa)

    def test_sem_candidato_nao_entra(self):
        contrato, _, recusa = self._resolver(linha(status="SEM_CANDIDATO"))
        self.assertIsNone(contrato)
        self.assertIsNone(recusa)

    def test_normalizar_ignora_acento_e_caixa(self):
        self.assertEqual(
            carregador.normalizar("Secretaria de Educação"),
            carregador.normalizar("SECRETARIA DE EDUCACAO"),
        )


if __name__ == "__main__":
    unittest.main()
