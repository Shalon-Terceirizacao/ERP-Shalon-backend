"""Testes de scripts/criar_usuario.py.

POR QUE ESTES TESTES EXISTEM
    O script cria credencial de acesso, e três coisas nele são fáceis de
    quebrar sem ninguém perceber:

    1. os limites de tamanho vêm do banco, não do código. Se a leitura
       devolvesse vazio, o script passaria a aceitar texto maior que a coluna e
       só quebraria no INSERT, depois de pedir a senha;
    2. o perfil `financeiro` (tipo_id 4) não corresponde a papel nenhum no JWT.
       Criar conta com ele produz usuário que faz login e não acessa nada;
    3. a senha não pode virar argumento de linha de comando, senão vai para o
       histórico do shell e para a lista de processos.
"""

import importlib.util
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent

_spec = importlib.util.spec_from_file_location(
    "criar_usuario", RAIZ / "scripts" / "criar_usuario.py"
)
criar_usuario = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(criar_usuario)

PERFIS = [
    {"tipo_id": 1, "nome_tipo": "admin", "nivel": 0},
    {"tipo_id": 2, "nome_tipo": "rh", "nivel": 2},
    {"tipo_id": 3, "nome_tipo": "operacional", "nivel": 3},
    {"tipo_id": 4, "nome_tipo": "financeiro", "nivel": 4},
    {"tipo_id": 5, "nome_tipo": "colaborador", "nivel": 5},
]

LIMITES = {
    "conta.login": 30,
    "conta.email": 35,
    "conta.email_recup": 50,
    "usuarios.nome_usuario": 50,
}


class ValidacaoDeTextoTest(unittest.TestCase):

    def test_recusa_texto_acima_do_limite_da_coluna(self):
        with self.assertRaises(criar_usuario.DadosInvalidos) as ctx:
            criar_usuario.validar_texto("x" * 31, "--nome", 30)
        self.assertIn("31", str(ctx.exception))
        self.assertIn("30", str(ctx.exception))

    def test_aceita_texto_exatamente_no_limite(self):
        self.assertEqual(criar_usuario.validar_texto("x" * 30, "--nome", 30), "x" * 30)

    def test_recusa_vazio_e_so_espaco(self):
        for valor in ("", "   "):
            with self.subTest(valor=valor):
                with self.assertRaises(criar_usuario.DadosInvalidos):
                    criar_usuario.validar_texto(valor, "--nome", 30)

    def test_recusa_email_sem_arroba(self):
        with self.assertRaises(criar_usuario.DadosInvalidos):
            criar_usuario.validar_email("maria.shalon.com.br", "--email", 35)


class ValidacaoDeSenhaTest(unittest.TestCase):

    def test_recusa_senha_curta(self):
        with self.assertRaises(criar_usuario.DadosInvalidos):
            criar_usuario.validar_senha("x" * (criar_usuario.SENHA_MIN - 1))

    def test_recusa_senha_acima_do_limite_do_bcrypt(self):
        """Acima de 72 bytes o bcrypt trunca em silêncio: melhor recusar."""
        with self.assertRaises(criar_usuario.DadosInvalidos):
            criar_usuario.validar_senha("x" * 73)

    def test_limite_e_em_bytes_nao_em_caracteres(self):
        """24 acentos = 48 bytes: cabe. 37 acentos = 74 bytes: não cabe."""
        criar_usuario.validar_senha("á" * 24)
        with self.assertRaises(criar_usuario.DadosInvalidos):
            criar_usuario.validar_senha("á" * 37)


class PerfilTest(unittest.TestCase):

    def test_resolve_sem_diferenciar_caixa(self):
        self.assertEqual(
            criar_usuario.resolver_perfil("ADMIN", PERFIS)["tipo_id"], 1)

    def test_perfil_inexistente_lista_os_disponiveis(self):
        with self.assertRaises(criar_usuario.DadosInvalidos) as ctx:
            criar_usuario.resolver_perfil("gerencia", PERFIS)
        # "gerencia" é nome de PAPEL no JWT, não de perfil: erro fácil de cometer.
        self.assertIn("admin", str(ctx.exception))
        self.assertIn("operacional", str(ctx.exception))

    def test_financeiro_nao_vira_papel_nenhum(self):
        self.assertIsNone(criar_usuario.papel_no_token(4))

    def test_demais_perfis_viram_papel(self):
        for tipo_id in (1, 2, 3, 5):
            with self.subTest(tipo_id=tipo_id):
                self.assertIsNotNone(criar_usuario.papel_no_token(tipo_id))


class SenhaPorStdinTest(unittest.TestCase):

    def test_remove_apenas_o_newline_final(self):
        with patch.object(sys, "stdin", io.StringIO("senha com espaco \n")):
            self.assertEqual(criar_usuario.obter_senha(True), "senha com espaco ")

    def test_sem_newline_mantem_tudo(self):
        with patch.object(sys, "stdin", io.StringIO("senha")):
            self.assertEqual(criar_usuario.obter_senha(True), "senha")


class InterfaceDeLinhaDeComandoTest(unittest.TestCase):
    """A senha não pode ser aceita por argumento."""

    def test_nao_existe_opcao_de_senha_na_linha_de_comando(self):
        fonte = (RAIZ / "scripts" / "criar_usuario.py").read_text(encoding="utf-8")
        for proibido in ('"--senha"', "'--senha'", '"--password"', "'--password'"):
            self.assertNotIn(proibido, fonte)
        self.assertIn('"--senha-stdin"', fonte)


class MainTest(unittest.TestCase):
    """Fluxo completo com o repositório trocado por dublê."""

    def setUp(self):
        self.gravadas = []

        def criar(**kwargs):
            self.gravadas.append(kwargs)
            return "11111111-2222-3333-4444-555555555555"

        self.patches = [
            patch.object(criar_usuario.user_repository, "listar_perfis",
                         return_value=PERFIS),
            patch.object(criar_usuario.user_repository, "limites_de_texto",
                         return_value=LIMITES),
            patch.object(criar_usuario.user_repository, "contas_com_email",
                         return_value=[]),
            patch.object(criar_usuario.user_repository, "criar_conta_administrativa",
                         side_effect=criar),
        ]
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def _rodar(self, args, senha="SenhaValida123"):
        with patch.object(sys, "stdin", io.StringIO(senha)), \
             patch("sys.stdout", new_callable=io.StringIO) as saida, \
             patch("sys.stderr", new_callable=io.StringIO) as erro:
            codigo = criar_usuario.main(args + ["--senha-stdin"])
        return codigo, saida.getvalue(), erro.getvalue()

    BASE = ["--nome", "Maria Silva", "--email", "maria@shalon.com.br",
            "--perfil", "admin"]

    def test_cria_conta_e_grava_uma_vez(self):
        codigo, saida, _ = self._rodar(self.BASE)
        self.assertEqual(codigo, 0)
        self.assertEqual(len(self.gravadas), 1)
        gravada = self.gravadas[0]
        self.assertEqual(gravada["login"], "Maria Silva")
        self.assertEqual(gravada["email"], "maria@shalon.com.br")
        self.assertEqual(gravada["tipo_id"], 1)
        self.assertIn("11111111", saida)

    def test_grava_hash_bcrypt_e_nunca_a_senha(self):
        self._rodar(self.BASE)
        hash_gravado = self.gravadas[0]["senha_hash"]
        self.assertTrue(hash_gravado.startswith("$2"))
        self.assertNotIn("SenhaValida123", hash_gravado)

    def test_a_senha_nao_aparece_na_saida(self):
        _, saida, erro = self._rodar(self.BASE)
        self.assertNotIn("SenhaValida123", saida + erro)

    def test_email_de_recuperacao_cai_no_email_quando_omitido(self):
        self._rodar(self.BASE)
        self.assertEqual(
            self.gravadas[0]["email_recup"], "maria@shalon.com.br")

    def test_dry_run_nao_grava(self):
        codigo, saida, _ = self._rodar(self.BASE + ["--dry-run"])
        self.assertEqual(codigo, 0)
        self.assertEqual(self.gravadas, [])
        self.assertIn("dry-run", saida)

    def test_duplicata_de_email_recusa_antes_de_gravar(self):
        with patch.object(criar_usuario.user_repository, "contas_com_email",
                          return_value=[{"conta_id": "x", "login": "joao"}]):
            codigo, _, erro = self._rodar(self.BASE)
        self.assertEqual(codigo, 2)
        self.assertEqual(self.gravadas, [])
        self.assertIn("já existe", erro)

    def test_perfil_sem_papel_recusa_por_padrao(self):
        codigo, _, erro = self._rodar(
            ["--nome", "X", "--email", "x@shalon.com.br", "--perfil", "financeiro"])
        self.assertEqual(codigo, 2)
        self.assertEqual(self.gravadas, [])
        self.assertIn("financeiro", erro)

    def test_perfil_sem_papel_passa_quando_forcado(self):
        codigo, _, _ = self._rodar(
            ["--nome", "X", "--email", "x@shalon.com.br", "--perfil", "financeiro",
             "--forcar-perfil-sem-papel"])
        self.assertEqual(codigo, 0)
        self.assertEqual(self.gravadas[0]["tipo_id"], 4)

    def test_falha_do_banco_devolve_1_sem_vazar_detalhe(self):
        with patch.object(criar_usuario.user_repository,
                          "criar_conta_administrativa",
                          side_effect=RuntimeError("connection to server at 10.0.0.1 failed")):
            codigo, _, erro = self._rodar(self.BASE)
        self.assertEqual(codigo, 1)
        self.assertIn("RuntimeError", erro)
        self.assertNotIn("10.0.0.1", erro)

    def test_nome_acima_do_limite_da_coluna_login(self):
        codigo, _, erro = self._rodar(
            ["--nome", "x" * 31, "--email", "x@shalon.com.br", "--perfil", "admin"])
        self.assertEqual(codigo, 2)
        self.assertEqual(self.gravadas, [])
        self.assertIn("30", erro)

    def test_listar_perfis_nao_exige_os_demais_argumentos(self):
        with patch("sys.stdout", new_callable=io.StringIO) as saida:
            codigo = criar_usuario.main(["--listar-perfis"])
        self.assertEqual(codigo, 0)
        self.assertIn("financeiro", saida.getvalue())
        self.assertIn("não acessa rota nenhuma", saida.getvalue())


if __name__ == "__main__":
    unittest.main()
