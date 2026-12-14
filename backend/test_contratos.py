"""Testes do módulo de contratos: validação do service e contrato HTTP da rota.

Não acessa banco: o repository é substituído por mocks.
"""

import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import jwt

with patch("core.logger.configure_logging"):
    from core.config import Config
    from modules.contratos import service
    from modules.contratos.exceptions import (
        ContratoDuplicado,
        OrgaoNaoEncontrado,
        ParametroInvalido,
    )

CLIENTE_ID = uuid4()
ORGAO = SimpleNamespace(orgao_id=12, cliente_id=CLIENTE_ID)
LEI = SimpleNamespace(lei_id=2, codigo="14.133/21")

PAYLOAD_MINIMO = {
    "orgao_id": 12,
    "numero_contrato": "077/2023",
    "lei": "14.133/21",
    "data_inicio": "2026-01-15",
}


def _patch_repo(orgao=ORGAO, lei=LEI, duplicado=False):
    """Substitui os três acessos ao banco usados pelo validar()."""
    return (
        patch.object(service.contrato_repository, "obter_orgao", return_value=orgao),
        patch.object(
            service.contrato_repository, "obter_lei_por_codigo", return_value=lei
        ),
        patch.object(
            service.contrato_repository, "numero_ja_usado", return_value=duplicado
        ),
    )


class ValidacaoContratoTest(unittest.TestCase):
    def _validar(self, payload, **kwargs):
        p1, p2, p3 = _patch_repo(**kwargs)
        with p1, p2, p3:
            return service.validar(payload)

    # --- sucesso -----------------------------------------------------------
    def test_payload_minimo_resolve_orgao_cliente_e_lei(self):
        resultado = self._validar(PAYLOAD_MINIMO)
        self.assertEqual(resultado["orgao_id"], 12)
        self.assertEqual(resultado["cliente_id"], CLIENTE_ID)
        self.assertEqual(resultado["lei_id"], 2)
        self.assertEqual(resultado["data_inicio"], date(2026, 1, 15))
        self.assertEqual(resultado["status_contrato"], "ATIVO")
        self.assertIsNone(resultado["data_fim"])

    def test_cliente_id_vem_do_orgao_e_nao_do_payload(self):
        """Identidade do cliente não pode ser escolhida por quem chama a API."""
        intruso = uuid4()
        resultado = self._validar({**PAYLOAD_MINIMO, "cliente_id": str(intruso)})
        self.assertEqual(resultado["cliente_id"], CLIENTE_ID)
        self.assertNotEqual(resultado["cliente_id"], intruso)

    def test_valores_convertidos_para_decimal(self):
        resultado = self._validar(
            {**PAYLOAD_MINIMO, "valor_mensal": "1234.56", "valor_anual": 14814.72}
        )
        self.assertEqual(resultado["valor_mensal"], Decimal("1234.56"))
        self.assertEqual(resultado["valor_anual"], Decimal("14814.72"))

    def test_campos_opcionais_vazios_viram_none(self):
        resultado = self._validar(
            {**PAYLOAD_MINIMO, "cidade_servico": "   ", "cct_faturada": ""}
        )
        self.assertIsNone(resultado["cidade_servico"])
        self.assertIsNone(resultado["cct_faturada"])

    def test_status_e_normalizado_para_maiusculas(self):
        resultado = self._validar({**PAYLOAD_MINIMO, "status_contrato": "suspenso"})
        self.assertEqual(resultado["status_contrato"], "SUSPENSO")

    # --- obrigatórios ------------------------------------------------------
    def test_campos_obrigatorios_ausentes(self):
        for campo in ("orgao_id", "numero_contrato", "lei", "data_inicio"):
            payload = {k: v for k, v in PAYLOAD_MINIMO.items() if k != campo}
            with self.subTest(campo=campo):
                with self.assertRaises(ParametroInvalido) as ctx:
                    self._validar(payload)
                self.assertIn(campo, str(ctx.exception))

    def test_corpo_nao_e_objeto(self):
        with self.assertRaises(ParametroInvalido):
            self._validar(["não", "é", "objeto"])

    # --- relacionamentos ---------------------------------------------------
    def test_orgao_inexistente(self):
        with self.assertRaises(OrgaoNaoEncontrado) as ctx:
            self._validar(PAYLOAD_MINIMO, orgao=None)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_lei_inexistente(self):
        with self.assertRaises(ParametroInvalido):
            self._validar(PAYLOAD_MINIMO, lei=None)

    def test_numero_duplicado_no_mesmo_orgao(self):
        with self.assertRaises(ContratoDuplicado) as ctx:
            self._validar(PAYLOAD_MINIMO, duplicado=True)
        self.assertEqual(ctx.exception.status_code, 409)

    # --- datas e valores ---------------------------------------------------
    def test_data_em_formato_invalido(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "data_inicio": "15/01/2026"})

    def test_data_fim_anterior_ao_inicio(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "data_fim": "2025-01-14"})

    def test_limite_vigencia_anterior_ao_inicio(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "limite_vigencia": "2025-01-14"})

    def test_valor_negativo(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "valor_mensal": -1})

    def test_valor_nao_numerico(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "valor_mensal": "muito"})

    def test_orgao_id_nao_inteiro(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "orgao_id": "doze"})

    # --- vocabulários e limites -------------------------------------------
    def test_status_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "status_contrato": "VIGENTE"})

    def test_situacao_manual_fora_do_vocabulario(self):
        with self.assertRaises(ParametroInvalido):
            self._validar({**PAYLOAD_MINIMO, "situacao_manual": "QUASE RENOVADO"})

    def test_texto_excede_limite_da_coluna(self):
        # O limite vem do service, que o deriva da coluna: a 005 alargou
        # numero_contrato para 60 e um valor fixo aqui voltaria a divergir.
        limite = service.LIMITES_TEXTO["numero_contrato"]
        with self.assertRaises(ParametroInvalido) as ctx:
            self._validar({**PAYLOAD_MINIMO, "numero_contrato": "X" * (limite + 1)})
        self.assertIn(str(limite), str(ctx.exception))

    def test_texto_no_limite_exato_e_aceito(self):
        limite = service.LIMITES_TEXTO["numero_contrato"]
        resultado = self._validar({**PAYLOAD_MINIMO, "numero_contrato": "X" * limite})
        self.assertEqual(len(resultado["numero_contrato"]), limite)

    def test_limite_do_numero_acompanha_a_coluna(self):
        """A 005 alargou numero_contrato; o service precisa aceitar o formato
        da Prefeitura do Recife ('4801.4024/2024') e números longos."""
        self.assertGreaterEqual(
            service.LIMITES_TEXTO["numero_contrato"], 60
        )

    def test_encerrado_e_situacao_manual_valida(self):
        """ENCERRADO entrou no vocabulário na 005 (rescisão antes da data)."""
        resultado = self._validar({**PAYLOAD_MINIMO, "situacao_manual": "ENCERRADO"})
        self.assertEqual(resultado["situacao_manual"], "ENCERRADO")


class RotaContratoTest(unittest.TestCase):
    """Verifica status HTTP e formato do envelope, sem tocar o banco."""

    SEGREDO = "chave-exclusiva-dos-testes-nao-usar-em-producao"

    @classmethod
    def setUpClass(cls):
        with patch("core.logger.configure_logging"):
            import app as app_module
            cls.app = app_module.create_app()
        cls.app.config["TESTING"] = True

    def setUp(self):
        # `decode_token` lê a chave a cada requisição, então trocá-la aqui vale
        # para a aplicação já criada.
        config = patch.object(Config, "JWT_SECRET_KEY", self.SEGREDO)
        config.start()
        self.addCleanup(config.stop)

    def headers(self, role="admin"):
        token = jwt.encode({
            "sub": str(uuid4()), "role": role,
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }, self.SEGREDO, algorithm="HS256")
        return {"Authorization": f"Bearer {token}"}

    def _post(self, payload, json_bruto=None, headers=None):
        cliente = self.app.test_client()
        cabecalhos = self.headers() if headers is None else headers
        if json_bruto is not None:
            return cliente.post(
                "/api/v1/contratos", data=json_bruto,
                content_type="application/json", headers=cabecalhos,
            )
        return cliente.post("/api/v1/contratos", json=payload, headers=cabecalhos)

    # --- autenticação da criação ------------------------------------------
    def test_criacao_sem_token_da_401(self):
        """A criação era PÚBLICA: qualquer um com a URL cadastrava contrato."""
        with patch.object(service, "create_contrato") as criar:
            resposta = self._post(PAYLOAD_MINIMO, headers={})
        self.assertEqual(resposta.status_code, 401)
        self.assertEqual(resposta.get_json()["error"]["code"], "TOKEN_MISSING")
        criar.assert_not_called()

    def test_criacao_com_token_adulterado_da_401(self):
        with patch.object(service, "create_contrato") as criar:
            resposta = self._post(
                PAYLOAD_MINIMO, headers={"Authorization": "Bearer nao.e.um.jwt"}
            )
        self.assertEqual(resposta.status_code, 401)
        criar.assert_not_called()

    def test_colaborador_nao_cria_contrato(self):
        with patch.object(service, "create_contrato") as criar:
            resposta = self._post(PAYLOAD_MINIMO, headers=self.headers("colaborador"))
        self.assertEqual(resposta.status_code, 403)
        self.assertEqual(resposta.get_json()["error"]["code"], "FORBIDDEN")
        criar.assert_not_called()

    def test_usuario_comum_nao_cria_contrato(self):
        with patch.object(service, "create_contrato") as criar:
            resposta = self._post(PAYLOAD_MINIMO, headers=self.headers("usuario"))
        self.assertEqual(resposta.status_code, 403)
        criar.assert_not_called()

    def test_gerencia_cria_contrato(self):
        with patch.object(
            service, "create_contrato", return_value={"contrato_id": "abc"}
        ):
            resposta = self._post(PAYLOAD_MINIMO, headers=self.headers("gerencia"))
        self.assertEqual(resposta.status_code, 201)

    def test_caminho_legado_tambem_exige_token(self):
        with patch.object(service, "create_contrato") as criar:
            resposta = self.app.test_client().post(
                "/api/v1/contratos/contrato", json=PAYLOAD_MINIMO
            )
        self.assertEqual(resposta.status_code, 401)
        criar.assert_not_called()

    def test_criacao_retorna_201_com_envelope_data(self):
        with patch.object(
            service, "create_contrato", return_value={"contrato_id": "abc"}
        ):
            resposta = self._post(PAYLOAD_MINIMO)
        self.assertEqual(resposta.status_code, 201)
        corpo = resposta.get_json()
        self.assertEqual(corpo["data"]["contrato_id"], "abc")
        self.assertIn("message", corpo)

    def test_corpo_json_invalido_retorna_400(self):
        resposta = self._post(None, json_bruto="{isso não é json")
        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_erro_de_dominio_preserva_status_e_codigo(self):
        with patch.object(service, "create_contrato", side_effect=ContratoDuplicado()):
            resposta = self._post(PAYLOAD_MINIMO)
        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(resposta.get_json()["error"]["code"], "CONFLICT")

    def test_orgao_inexistente_retorna_404(self):
        with patch.object(service, "create_contrato", side_effect=OrgaoNaoEncontrado()):
            resposta = self._post(PAYLOAD_MINIMO)
        self.assertEqual(resposta.status_code, 404)
        self.assertEqual(resposta.get_json()["error"]["code"], "ORGAO_NOT_FOUND")

    def test_erro_inesperado_nao_vaza_detalhe(self):
        with patch.object(
            service, "create_contrato", side_effect=RuntimeError("senha=abc123")
        ):
            resposta = self._post(PAYLOAD_MINIMO)
        self.assertEqual(resposta.status_code, 500)
        corpo = resposta.get_json()
        self.assertEqual(corpo["error"]["message"], "Erro interno do servidor")
        self.assertNotIn("abc123", resposta.get_data(as_text=True))

    def test_caminho_legado_continua_funcionando(self):
        with patch.object(
            service, "create_contrato", return_value={"contrato_id": "abc"}
        ):
            resposta = self.app.test_client().post(
                "/api/v1/contratos/contrato", json=PAYLOAD_MINIMO,
                headers=self.headers(),
            )
        self.assertEqual(resposta.status_code, 201)


if __name__ == "__main__":
    unittest.main(verbosity=2)
