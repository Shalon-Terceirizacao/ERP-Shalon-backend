"""Rotas de contratos.

    GET  /api/v1/contratos                        lista (paginada, filtrada)
    GET  /api/v1/contratos/divergencias           painel: o que exige ação
    GET  /api/v1/contratos/faturamento            totais e quebras
    GET  /api/v1/contratos/{id}                   contrato + resumo + itens
    GET  /api/v1/contratos/{id}/divergencias      as regras desse contrato
    GET  /api/v1/contratos/{id}/colaboradores     efetivo (via de-para)
    POST/PATCH  .../{id}/termos[/{termo_id}]      termo aditivo (prorroga)
    POST /api/v1/contratos                        cria contrato
    POST /api/v1/contratos/contrato               mesma operação, caminho legado

Autenticação: Bearer JWT, perfis `admin` e `gerencia`, em TODAS as rotas,
inclusive o POST — contrato expõe valor de faturamento e composição de postos,
e criar contrato é ato de cadastro.

Situação, valores e divergências NÃO são colunas: são calculados a cada
leitura por `modules.contratos.regras`. Corrigido o cadastro, a divergência
desaparece sozinha.

A rota apenas recebe, delega ao service e devolve HTTP; validação e regras
ficam no service.
"""

from flasgger import swag_from
from flask import Blueprint, g, jsonify, request

from core.auth import require_auth
from core.logger import LoggerInfos
from modules.contratos import service as contrato_service
from modules.contratos.exceptions import ErroContrato, ParametroInvalido

logger = LoggerInfos("contratos_routes")

bp = Blueprint("contratos", __name__)

_AUTH_LEITURA = ("admin", "gerencia")
# Criar contrato é ato de cadastro, mesmos perfis que já enxergam o módulo.
_AUTH_ESCRITA = ("admin", "gerencia")

_PARAM_PAGE = {
    "name": "page", "in": "query", "type": "integer", "required": False,
    "default": 1,
}
_PARAM_PER_PAGE = {
    "name": "per_page", "in": "query", "type": "integer", "required": False,
    "default": 20, "description": "Máximo 100.",
}
_FILTROS_COMUNS = [
    {"name": "status", "in": "query", "type": "string", "required": False,
     "enum": ["ATIVO", "ENCERRADO", "SUSPENSO", "CANCELADO"]},
    {"name": "uf", "in": "query", "type": "string", "required": False,
     "description": "Sigla de duas letras do órgão.", "example": "PE"},
    {"name": "esfera", "in": "query", "type": "string", "required": False,
     "enum": ["FEDERAL", "ESTADUAL", "MUNICIPAL", "PRIVADO"]},
    {"name": "orgao_id", "in": "query", "type": "integer", "required": False},
]
_PARAM_ID = {
    "name": "contrato_id", "in": "path", "type": "string", "format": "uuid",
    "required": True,
}


@bp.errorhandler(ErroContrato)
def tratar_erro_contrato(error: ErroContrato):
    """Erro de domínio: a mensagem é pública por construção."""
    return jsonify({
        "error": {"code": error.code, "message": str(error)}
    }), error.status_code


@bp.errorhandler(Exception)
def tratar_erro_inesperado(error: Exception):
    """Nunca devolve stack trace: o diagnóstico vai para o log."""
    logger.error("Erro inesperado em contratos (%s).", type(error).__name__,
                 exc_info=True)
    return jsonify({
        "error": {"code": "INTERNAL_ERROR", "message": "Erro interno do servidor"}
    }), 500


DOC_LISTAR = {
    "tags": ["Contratos"],
    "summary": "Listar contratos",
    "description": (
        "Lista paginada. `situacao`, `valor_mensal`, `postos` e "
        "`funcionarios` são CALCULADOS: o valor é a soma dos itens (salvo "
        "`valor_global_mensal` preenchido) e a vigência vem do último termo "
        "aditivo.\n\nUm parâmetro não reconhecido é recusado com 400, em vez "
        "de ignorado — filtro com nome errado devolveria a lista inteira."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        _PARAM_PAGE, _PARAM_PER_PAGE,
        {"name": "ordenar", "in": "query", "type": "string", "required": False,
         "enum": ["vencimento", "valor", "numero"], "default": "vencimento"},
        {"name": "situacao", "in": "query", "type": "string", "required": False,
         "enum": ["VIGENTE", "EM RENOVAÇÃO", "RENOVADO", "EM FINALIZAÇÃO",
                  "ENCERRADO"],
         "description": "Situação calculada, não a coluna `situacao_manual`."},
        *_FILTROS_COMUNS,
        {"name": "lei", "in": "query", "type": "string", "required": False,
         "example": "14.133/21"},
        {"name": "numero", "in": "query", "type": "string", "required": False,
         "description": "Busca parcial no número do contrato."},
        {"name": "vencendo_em", "in": "query", "type": "integer",
         "required": False,
         "description": "Vigência termina nos próximos N dias e ainda não venceu."},
    ],
    "responses": {
        "200": {"description": "Lista de contratos com paginação."},
        "400": {"description": "Parâmetro inválido ou não reconhecido."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "500": {"description": "Erro interno."},
    },
}


@bp.get("")
@bp.get("/")
@require_auth(*_AUTH_LEITURA)
@swag_from(DOC_LISTAR)
def listar_contratos():
    resultado = contrato_service.listar_contratos(request.args)
    return jsonify(resultado), 200


DOC_PAINEL = {
    "tags": ["Contratos"],
    "summary": "Painel de divergências",
    "description": (
        "Contratos que exigem ação, dos mais críticos para os menos: mais "
        "ERRO primeiro, depois mais AVISO.\n\nERRO afeta valores ou prazos; "
        "AVISO é conferir. Nada disso está gravado — some quando o cadastro "
        "é corrigido."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        _PARAM_PAGE, _PARAM_PER_PAGE,
        {"name": "nivel", "in": "query", "type": "string", "required": False,
         "enum": ["ERRO", "AVISO"]},
        *_FILTROS_COMUNS,
    ],
    "responses": {
        "200": {"description": "Contratos com divergência, com resumo geral."},
        "400": {"description": "Parâmetro inválido ou não reconhecido."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "500": {"description": "Erro interno."},
    },
}


# Registrada antes da rota por id para deixar explícito que `divergencias` e
# `faturamento` são recursos, não identificadores. O Werkzeug já prefere regra
# estática a variável, então a ordem é documentação, não necessidade.
@bp.get("/divergencias")
@require_auth(*_AUTH_LEITURA)
@swag_from(DOC_PAINEL)
def painel_divergencias():
    resultado = contrato_service.painel_divergencias(request.args)
    return jsonify(resultado), 200


DOC_FATURAMENTO = {
    "tags": ["Contratos"],
    "summary": "Faturamento consolidado",
    "description": (
        "Soma de valor mensal/anual, postos e funcionários, com quebras por "
        "UF, lei e âmbito. Calculado no banco por `vw_contratos_valores`. "
        "Valores em texto com dois decimais."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        {"name": "situacao", "in": "query", "type": "string", "required": False,
         "enum": ["VIGENTE", "EM RENOVAÇÃO", "RENOVADO", "EM FINALIZAÇÃO",
                  "ENCERRADO"]},
        *_FILTROS_COMUNS,
        {"name": "lei", "in": "query", "type": "string", "required": False},
    ],
    "responses": {
        "200": {"description": "Totais e quebras."},
        "400": {"description": "Parâmetro inválido ou não reconhecido."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "500": {"description": "Erro interno."},
    },
}


@bp.get("/faturamento")
@require_auth(*_AUTH_LEITURA)
@swag_from(DOC_FATURAMENTO)
def faturamento():
    resultado = contrato_service.faturamento(request.args)
    return jsonify(resultado), 200


DOC_OBTER = {
    "tags": ["Contratos"],
    "summary": "Obter contrato",
    "description": (
        "O contrato com `resumo` (situação, valores, limites da lei), os "
        "itens, os termos aditivos, as repactuações, os contatos e as "
        "divergências — tudo numa chamada, para a tela não precisar de "
        "várias."
    ),
    "security": [{"Bearer": []}],
    "parameters": [_PARAM_ID],
    "responses": {
        "200": {"description": "Contrato encontrado."},
        "400": {"description": "contrato_id não é um UUID."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Contrato não encontrado."},
        "500": {"description": "Erro interno."},
    },
}


@bp.get("/<contrato_id>")
@require_auth(*_AUTH_LEITURA)
@swag_from(DOC_OBTER)
def obter_contrato(contrato_id: str):
    resultado = contrato_service.obter_contrato(contrato_id)
    return jsonify(resultado), 200


DOC_DIVERGENCIAS = {
    "tags": ["Contratos"],
    "summary": "Divergências de um contrato",
    "description": (
        "As regras de conferência aplicadas a este contrato, com a aba do "
        "cadastro onde corrigir cada uma. `nota_id` presente indica "
        "observação registrada na carga inicial, não regra calculada."
    ),
    "security": [{"Bearer": []}],
    "parameters": [_PARAM_ID],
    "responses": {
        "200": {"description": "Divergências do contrato (lista pode ser vazia)."},
        "400": {"description": "contrato_id não é um UUID."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Contrato não encontrado."},
        "500": {"description": "Erro interno."},
    },
}


@bp.get("/<contrato_id>/divergencias")
@require_auth(*_AUTH_LEITURA)
@swag_from(DOC_DIVERGENCIAS)
def divergencias_do_contrato(contrato_id: str):
    resultado = contrato_service.divergencias_do_contrato(contrato_id)
    return jsonify(resultado), 200


DOC_EFETIVO = {
    "tags": ["Contratos"],
    "summary": "Colaboradores do contrato",
    "description": (
        "Quem trabalha neste contrato.\n\n"
        "**O vínculo não é o real.** `alocacoes` e `postos_trabalho` estão "
        "vazias; este resultado vem de `departamento_contrato`, o de-para do "
        "texto livre `colaboradores.departamento`, derivado por script e na "
        "maior parte ainda não conferido por pessoa.\n\n"
        "A resposta traz `mapeamento` (quais departamentos produziram a lista "
        "e se foram conferidos) e `cobertura` (quantos colaboradores o de-para "
        "alcança no total). **Não apresente esta lista como efetivo completo "
        "sem mostrar esses dois blocos.**\n\n"
        "Não devolve CPF, salário nem dados bancários."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        _PARAM_ID, _PARAM_PAGE, _PARAM_PER_PAGE,
        {"name": "ativos", "in": "query", "type": "boolean", "required": False,
         "default": True,
         "description": "false inclui quem já foi demitido."},
    ],
    "responses": {
        "200": {"description": "Efetivo do contrato, com mapeamento e cobertura."},
        "400": {"description": "contrato_id não é um UUID, ou parâmetro inválido."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Contrato não encontrado."},
        "500": {"description": "Erro interno."},
    },
}


@bp.get("/<contrato_id>/colaboradores")
@require_auth(*_AUTH_LEITURA)
@swag_from(DOC_EFETIVO)
def colaboradores_do_contrato(contrato_id: str):
    resultado = contrato_service.colaboradores_do_contrato(contrato_id, request.args)
    return jsonify(resultado), 200


DOC_CRIAR_CONTRATO = {
    "tags": ["Contratos"],
    "summary": "Criar contrato",
    "description": (
        "Cria um contrato vinculado a um órgão. O cliente faturado é derivado "
        "do órgão, não enviado pelo cliente da API.\n\n"
        "A vigência enviada aqui é a vigência ORIGINAL do contrato. "
        "Prorrogações são cadastradas como termos aditivos."
    ),
    "security": [{"Bearer": []}],
    "parameters": [
        {
            "name": "body",
            "in": "body",
            "required": True,
            "schema": {
                "type": "object",
                "required": ["orgao_id", "numero_contrato", "lei", "data_inicio"],
                "properties": {
                    "orgao_id": {"type": "integer", "example": 12},
                    "numero_contrato": {"type": "string", "example": "077/2023"},
                    "lei": {
                        "type": "string",
                        "example": "14.133/21",
                        "description": "Código da lei cadastrada em `leis`.",
                    },
                    "data_inicio": {
                        "type": "string", "format": "date", "example": "2026-01-15",
                    },
                    "data_fim": {
                        "type": "string", "format": "date", "example": "2027-01-14",
                    },
                    "limite_vigencia": {
                        "type": "string", "format": "date", "example": "2031-01-14",
                    },
                    "objeto": {"type": "string"},
                    "descricao": {"type": "string"},
                    "contrato_analit": {"type": "string", "example": "ALEPE 077/2023"},
                    "processo_licitatorio": {"type": "string"},
                    "cidade_servico": {"type": "string", "example": "RECIFE"},
                    "endereco_servico": {"type": "string"},
                    "cct_faturada": {"type": "string", "example": "2026"},
                    "ordem_servico": {"type": "string"},
                    "status_contrato": {
                        "type": "string",
                        "enum": ["ATIVO", "ENCERRADO", "SUSPENSO", "CANCELADO"],
                        "example": "ATIVO",
                    },
                    "situacao_manual": {
                        "type": "string",
                        "enum": ["EM RENOVAÇÃO", "RENOVADO", "EM FINALIZAÇÃO",
                                 "ENCERRADO"],
                        "description": (
                            "ENCERRADO registra o contrato que terminou antes "
                            "do fim do período (rescisão)."
                        ),
                    },
                    "assinado": {"type": "boolean", "example": False},
                    "valor_mensal": {"type": "number", "example": 50000.00},
                    "valor_anual": {"type": "number", "example": 600000.00},
                    "apolice_seguro_garantia_numero": {"type": "string"},
                    "apolice_seguro_garantia_vigencia": {"type": "string"},
                    "observacoes": {"type": "string"},
                },
            },
        }
    ],
    "responses": {
        "201": {"description": "Contrato criado."},
        "400": {"description": "Dados inválidos ou campos obrigatórios ausentes."},
        "401": {"description": "Token ausente ou inválido."},
        "403": {"description": "Perfil sem permissão."},
        "404": {"description": "Órgão informado não existe."},
        "409": {"description": "Já existe contrato com este número para o órgão."},
        "500": {"description": "Erro interno."},
    },
}


@bp.post("")
@bp.post("/")
@bp.post("/contrato")
@require_auth(*_AUTH_ESCRITA)
@swag_from(DOC_CRIAR_CONTRATO)
def create_contrato():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({
            "error": {"code": "INVALID_PAYLOAD", "message": "Corpo JSON ausente ou inválido"}
        }), 400

    contrato = contrato_service.create_contrato(data)
    return jsonify({
        "data": contrato,
        "message": "Contrato criado com sucesso",
    }), 201


# ===========================================================================
# ESCRITA
#
# Perfis `admin` e `gerencia`, os mesmos da leitura. A identidade de quem grava
# vem do token (`g.user_id`), nunca do corpo da requisição — AGENTS.md §16.
#
# Status: 201 cria, 200 altera, 204 exclui.
# ===========================================================================

_PARAM_ITEM = {"name": "item_id", "in": "path", "type": "integer", "required": True}


def _usuario() -> str | None:
    """Quem está gravando, pelo token. Guardado como identificador da conta."""
    return getattr(g, "user_id", None)


def _json() -> dict:
    corpo = request.get_json(silent=True)
    if corpo is None:
        raise ParametroInvalido("Corpo JSON ausente ou inválido")
    return corpo


def _doc(summary: str, description: str, parametros: list, respostas: dict) -> dict:
    """Monta a documentação Swagger, com as respostas comuns a toda escrita."""
    return {
        "tags": ["Contratos"],
        "summary": summary,
        "description": description,
        "security": [{"Bearer": []}],
        "parameters": parametros,
        "responses": {
            "400": {"description": "Corpo ausente, campo inválido ou não aceito."},
            "401": {"description": "Token ausente ou inválido."},
            "403": {"description": "Perfil sem permissão."},
            "404": {"description": "Contrato ou registro não encontrado."},
            "500": {"description": "Erro interno."},
            **respostas,
        },
    }


def _corpo_param(propriedades: dict, obrigatorios: list | None = None) -> dict:
    schema = {"type": "object", "properties": propriedades}
    if obrigatorios:
        schema["required"] = obrigatorios
    return {"name": "body", "in": "body", "required": True, "schema": schema}


# --- contrato ---------------------------------------------------------------

@bp.patch("/<contrato_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Editar contrato",
    "Altera só os campos enviados. Dois efeitos automáticos, iguais aos do "
    "sistema de origem:\n\n"
    "1. `limite_vigencia` enviado vazio (ou nulo) é **calculado pela lei** do "
    "contrato: início + prazo − 1 dia.\n"
    "2. Alteração de `limite_vigencia`, `situacao_manual`, `data_inicio` ou "
    "`data_fim` **registra um evento** na linha do tempo, na mesma transação.\n\n"
    "`orgao_id` não é editável: trocar o órgão muda a chave natural "
    "(órgão + número) e o cliente faturado — é outro contrato.",
    [
        _PARAM_ID,
        _corpo_param({
            "numero_contrato": {"type": "string", "example": "077/2023"},
            "contrato_analit": {"type": "string"},
            "lei": {"type": "string", "example": "14.133/21"},
            "sindicato": {"type": "string", "example": "SEAC-PE"},
            "data_inicio": {"type": "string", "format": "date"},
            "data_fim": {"type": "string", "format": "date"},
            "limite_vigencia": {
                "type": "string", "format": "date",
                "description": "Vazio ou nulo: calculado pela lei.",
            },
            "situacao_manual": {
                "type": "string",
                "enum": ["EM RENOVAÇÃO", "RENOVADO", "EM FINALIZAÇÃO", "ENCERRADO"],
            },
            "status_contrato": {
                "type": "string",
                "enum": ["ATIVO", "ENCERRADO", "SUSPENSO", "CANCELADO"],
            },
            "valor_global_mensal": {
                "type": "number",
                "description": "Só quando o valor NÃO é a soma das funções.",
            },
            "cidade_servico": {"type": "string"},
            "endereco_servico": {"type": "string"},
            "cct_faturada": {"type": "string"},
            "processo_licitatorio": {"type": "string"},
            "ordem_servico": {"type": "string"},
            "objeto": {"type": "string"},
            "descricao": {"type": "string"},
            "observacao_vigencia": {"type": "string"},
            "observacoes": {"type": "string"},
            "assinado": {"type": "boolean"},
        }),
    ],
    {"200": {"description": "Contrato atualizado."},
     "409": {"description": "Número já usado por outro contrato do órgão."}},
))
def atualizar_contrato(contrato_id: str):
    resultado = contrato_service.atualizar_contrato(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 200


# --- itens (as funções do contrato) -----------------------------------------

_PROPS_ITEM = {
    "tipo_cobranca": {"type": "string", "enum": ["POSTO", "HORA"],
                      "default": "POSTO"},
    "funcao": {"type": "string", "example": "VIGILANTE",
               "description": "Nome da função, da lista de referência."},
    "complemento": {"type": "string"},
    "jornada": {"type": "string", "example": "12X36"},
    "turno": {"type": "string", "enum": ["DIURNO", "NOTURNO"]},
    "postos": {"type": "integer", "description": "Obrigatório em POSTO."},
    "funcionarios": {"type": "integer",
                     "description": "Omitido em POSTO, assume o valor de postos."},
    "horas_mes": {"type": "number", "description": "Obrigatório em HORA."},
    "valor_unitario": {"type": "number",
                       "description": "POSTO: R$/posto/mês · HORA: R$/hora."},
    "ordem": {"type": "integer"},
}

_DESC_ITEM = (
    "A composição do contrato por função. **O valor do contrato é a soma "
    "destes itens** (salvo `valor_global_mensal` preenchido), então é por aqui "
    "que se corrige valor, postos e funcionários.\n\n"
    "POSTO cobra por posto/mês e não aceita `horas_mes`; HORA cobra por hora e "
    "não aceita `postos`/`funcionarios`. O banco tem CHECK para essa coerência."
)


@bp.post("/<contrato_id>/itens")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Incluir função no contrato", _DESC_ITEM,
    [_PARAM_ID, _corpo_param(_PROPS_ITEM, ["funcao"])],
    {"201": {"description": "Função incluída."}},
))
def criar_item(contrato_id: str):
    resultado = contrato_service.criar_item(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 201


@bp.patch("/<contrato_id>/itens/<item_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Editar função do contrato", _DESC_ITEM,
    [_PARAM_ID, _PARAM_ITEM, _corpo_param(_PROPS_ITEM)],
    {"200": {"description": "Função atualizada."}},
))
def atualizar_item(contrato_id: str, item_id: str):
    resultado = contrato_service.atualizar_item(
        contrato_id, item_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 200


@bp.delete("/<contrato_id>/itens/<item_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Excluir função do contrato",
    "Remove a função e registra o que foi removido na linha do tempo. "
    "Muda o valor do contrato.",
    [_PARAM_ID, _PARAM_ITEM],
    {"204": {"description": "Função excluída."}},
))
def excluir_item(contrato_id: str, item_id: str):
    contrato_service.excluir_item(contrato_id, item_id, usuario=_usuario())
    return "", 204


# --- contatos ---------------------------------------------------------------

_PROPS_CONTATO = {
    "nome": {"type": "string", "example": "Maria Souza"},
    "papel": {"type": "string", "enum": ["GESTOR", "FISCAL", "OUTRO"],
              "default": "GESTOR"},
    "telefone": {"type": "string"},
    "email": {"type": "string"},
    "ativo": {"type": "boolean", "default": True},
}

_DESC_CONTATO = (
    "Gestor ou fiscal do contrato. É a divergência mais comum da base: "
    "**63 dos 93 contratos** estão sem gestor/fiscal cadastrado, e o aviso "
    "desaparece ao cadastrar um ativo com papel GESTOR ou FISCAL."
)


@bp.post("/<contrato_id>/contatos")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Cadastrar gestor/fiscal", _DESC_CONTATO,
    [_PARAM_ID, _corpo_param(_PROPS_CONTATO, ["nome"])],
    {"201": {"description": "Contato cadastrado."}},
))
def criar_contato(contrato_id: str):
    resultado = contrato_service.criar_contato(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 201


@bp.patch("/<contrato_id>/contatos/<contato_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Editar gestor/fiscal", _DESC_CONTATO,
    [_PARAM_ID,
     {"name": "contato_id", "in": "path", "type": "integer", "required": True},
     _corpo_param(_PROPS_CONTATO)],
    {"200": {"description": "Contato atualizado."}},
))
def atualizar_contato(contrato_id: str, contato_id: str):
    resultado = contrato_service.atualizar_contato(
        contrato_id, contato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 200


# --- repactuações -----------------------------------------------------------

_PROPS_REPAC = {
    "ano_cct": {"type": "integer", "example": 2026},
    "status": {"type": "string",
               "enum": ["CONCEDIDO", "PENDENTE", "INICIADO PELA CCT VIGENTE",
                        "SOLICITAR", "NÃO REAJUSTA", "SEM CCT"]},
    "data_protocolo": {"type": "string", "format": "date"},
    "observacao": {"type": "string"},
}

_DESC_REPAC = (
    "Uma repactuação por contrato e ano de CCT. Registrar a do ano corrente "
    "resolve o aviso \"sem registro de repactuação da CCT {ano}\".\n\n"
    "Status `SEM CCT` ou `NÃO REAJUSTA` em **todas** as repactuações do "
    "contrato também suprime o aviso de sindicato não informado."
)


@bp.post("/<contrato_id>/repactuacoes")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Registrar repactuação", _DESC_REPAC,
    [_PARAM_ID, _corpo_param(_PROPS_REPAC, ["ano_cct", "status"])],
    {"201": {"description": "Repactuação registrada."},
     "409": {"description": "Já existe repactuação para este ano."}},
))
def criar_repactuacao(contrato_id: str):
    resultado = contrato_service.criar_repactuacao(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 201


@bp.patch("/<contrato_id>/repactuacoes/<repactuacao_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Editar repactuação", _DESC_REPAC,
    [_PARAM_ID,
     {"name": "repactuacao_id", "in": "path", "type": "integer",
      "required": True},
     _corpo_param(_PROPS_REPAC)],
    {"200": {"description": "Repactuação atualizada."},
     "409": {"description": "O ano informado já tem repactuação."}},
))
def atualizar_repactuacao(contrato_id: str, repactuacao_id: str):
    resultado = contrato_service.atualizar_repactuacao(
        contrato_id, repactuacao_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 200


# --- eventos ----------------------------------------------------------------

@bp.post("/<contrato_id>/eventos")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Lançar evento na linha do tempo",
    "Contato, protocolo, ofício, reunião, notificação ou observação. Os "
    "eventos que o próprio sistema registra (alteração de prazo, termo que "
    "prorrogou) vêm marcados como automáticos e não entram por aqui.",
    [
        _PARAM_ID,
        _corpo_param({
            "data": {"type": "string", "format": "date",
                     "description": "Omitida, assume hoje."},
            "tipo": {"type": "string",
                     "enum": ["CONTATO", "PROTOCOLO", "OFÍCIO", "REUNIÃO",
                              "NOTIFICAÇÃO", "OBSERVAÇÃO"]},
            "descricao": {"type": "string", "example": "Protocolo nº 123 entregue."},
            "contato": {"type": "string", "description": "Contato no órgão."},
            "proximo_passo": {"type": "string"},
            "data_retorno": {"type": "string", "format": "date"},
        }, ["tipo", "descricao"]),
    ],
    {"201": {"description": "Evento registrado."}},
))
def criar_evento(contrato_id: str):
    resultado = contrato_service.criar_evento(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 201


# --- avisos conferidos ------------------------------------------------------

_DESC_AVISO = (
    "AVISO calculado que alguém deu por certo.\n\n"
    "A identidade é o **texto** do aviso, não um id de regra: se o dado mudar, "
    "o texto muda e o aviso reaparece sozinho. Por isso o texto enviado tem de "
    "ser um AVISO que as regras produzem agora (422 se não for).\n\n"
    "**ERRO nunca se dá por conferido** — afeta valor ou prazo e precisa de "
    "correção no cadastro."
)


@bp.get("/<contrato_id>/avisos-conferidos")
@require_auth(*_AUTH_LEITURA)
@swag_from(_doc(
    "Listar avisos conferidos", _DESC_AVISO, [_PARAM_ID],
    {"200": {"description": "Avisos dados por conferidos."}},
))
def listar_avisos_conferidos(contrato_id: str):
    return jsonify(contrato_service.listar_avisos_conferidos(contrato_id)), 200


@bp.post("/<contrato_id>/avisos-conferidos")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Dar aviso por conferido", _DESC_AVISO,
    [_PARAM_ID,
     _corpo_param({"texto": {
         "type": "string",
         "description": "O texto exato do AVISO, como a API o devolveu.",
         "example": "Sindicato não informado.",
     }}, ["texto"])],
    {"201": {"description": "Aviso dado por conferido (repetir não é erro)."},
     "422": {"description": "Texto não é um AVISO atual, ou é um ERRO."}},
))
def conferir_aviso(contrato_id: str):
    resultado = contrato_service.conferir_aviso(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 201


@bp.delete("/<contrato_id>/avisos-conferidos/<aviso_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Desfazer conferência de aviso",
    "O aviso volta a aparecer nas divergências do contrato.",
    [_PARAM_ID,
     {"name": "aviso_id", "in": "path", "type": "integer", "required": True}],
    {"204": {"description": "Conferência desfeita."}},
))
def desconferir_aviso(contrato_id: str, aviso_id: str):
    contrato_service.desconferir_aviso(contrato_id, aviso_id)
    return "", 204


@bp.patch("/<contrato_id>/notas/<nota_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Conferir nota da carga inicial",
    "As notas são o que a carga encontrou de estranho em cada contrato. "
    "Conferida, a nota sai das divergências. Diferente do aviso calculado, a "
    "nota é um registro gravado e some em definitivo quando marcada.",
    [_PARAM_ID,
     {"name": "nota_id", "in": "path", "type": "integer", "required": True},
     _corpo_param({"conferida": {"type": "boolean"}}, ["conferida"])],
    {"200": {"description": "Nota conferida (ou conferência desfeita)."}},
))
def conferir_nota(contrato_id: str, nota_id: str):
    resultado = contrato_service.conferir_nota(
        contrato_id, nota_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 200


# --- listas de referência ---------------------------------------------------

_PARAM_TIPO = {
    "name": "tipo", "in": "path", "type": "string", "required": True,
    "enum": ["funcoes", "complementos", "jornadas", "leis", "sindicatos"],
}

_DESC_REFERENCIA = (
    "As listas que alimentam os itens e o regime do contrato. Nomes são "
    "gravados em MAIÚSCULAS, para a mesma função não entrar duas vezes com "
    "grafias diferentes — foi o que a carga inicial teve de padronizar.\n\n"
    "Campos por lista: `funcoes`/`complementos` → nome, ativo · `jornadas` → "
    "nome, ativo, revezamento (12x36) · `leis` → codigo, nome, prazo_meses, "
    "excepcional_meses · `sindicatos` → nome, data_base (mês 1-12)."
)


@bp.get("/referencias")
@require_auth(*_AUTH_LEITURA)
@swag_from(_doc(
    "Listar as tabelas de referência", _DESC_REFERENCIA, [],
    {"200": {"description": "Todas as listas."}},
))
def listar_referencias():
    return jsonify(contrato_service.listar_referencias()), 200


@bp.post("/referencias/<tipo>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Criar registro em lista de referência", _DESC_REFERENCIA,
    [_PARAM_TIPO, _corpo_param({
        "nome": {"type": "string", "example": "VIGILANTE"},
        "codigo": {"type": "string", "example": "14.133/21",
                   "description": "Só em `leis`."},
        "ativo": {"type": "boolean"},
        "revezamento": {"type": "boolean", "description": "Só em `jornadas`."},
        "prazo_meses": {"type": "integer", "description": "Só em `leis`."},
        "excepcional_meses": {"type": "integer", "description": "Só em `leis`."},
        "data_base": {"type": "integer", "description": "Só em `sindicatos`."},
    })],
    {"201": {"description": "Registro criado."},
     "409": {"description": "Nome (ou código) já existe na lista."}},
))
def criar_referencia(tipo: str):
    resultado = contrato_service.criar_referencia(tipo, _json())
    return jsonify(resultado), 201


@bp.patch("/referencias/<tipo>/<registro_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Editar registro de lista de referência", _DESC_REFERENCIA,
    [_PARAM_TIPO,
     {"name": "registro_id", "in": "path", "type": "integer", "required": True},
     _corpo_param({"nome": {"type": "string"}, "ativo": {"type": "boolean"}})],
    {"200": {"description": "Registro atualizado."},
     "409": {"description": "Nome (ou código) já existe na lista."}},
))
def atualizar_referencia(tipo: str, registro_id: str):
    resultado = contrato_service.atualizar_referencia(tipo, registro_id, _json())
    return jsonify(resultado), 200


# --- termos aditivos --------------------------------------------------------

_PROPS_TERMO = {
    "tipo": {"type": "string", "enum": ["ADITIVO", "APOSTILAMENTO"],
             "description": "Que instrumento é."},
    "objeto": {"type": "string",
               "enum": ["PRORROGACAO", "PRORROGACAO_EXCEPCIONAL", "REPACTUACAO",
                        "REAJUSTE", "ACRESCIMO", "SUPRESSAO", "RETIFICACAO",
                        "OUTRO"],
               "description": "Para que serve."},
    "vigencia_inicio": {"type": "string", "format": "date",
                        "description": "Obrigatório nas prorrogações."},
    "vigencia_fim": {"type": "string", "format": "date",
                     "description": "Obrigatório nas prorrogações."},
    "sequencia": {"type": "integer",
                  "description": "Omitida, assume a próxima do contrato."},
    "numero": {"type": "string"},
    "data_assinatura": {"type": "string", "format": "date"},
    "valor_mensal": {"type": "number"},
    "valor_anual": {"type": "number"},
    "percentual_reajuste": {"type": "number"},
    "justificativa": {"type": "string"},
    "observacao": {"type": "string"},
    "assinado": {"type": "boolean"},
}

_DESC_TERMO = (
    "O termo tem duas dimensões: `tipo` é o instrumento (aditivo ou "
    "apostilamento) e `objeto` é para que serve.\n\n"
    "**O período é opcional** e só é exigido quando o objeto prorroga. Termo "
    "de repactuação, acréscimo ou supressão não mexe na vigência e vai sem "
    "período.\n\n"
    "**Gravar uma prorrogação move a vigência do contrato**, sem precisar "
    "editá-lo: a vigência atual é derivada do termo com maior `vigencia_fim`. "
    "`PRORROGACAO_EXCEPCIONAL` também **alarga o limite de vigência** quando o "
    "novo término passa dele — só alarga, nunca encurta — e isso resolve o "
    "aviso \"limite maior que o prazo da lei: registrar o termo que a "
    "autorizou\".\n\n"
    "Períodos de termos do mesmo contrato não podem se sobrepor (409): a "
    "prorrogação começa depois do fim do período anterior."
)


@bp.post("/<contrato_id>/termos")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Registrar termo aditivo", _DESC_TERMO,
    [_PARAM_ID, _corpo_param(_PROPS_TERMO, ["tipo", "objeto"])],
    {"201": {"description": "Termo registrado."},
     "409": {"description": "Período sobreposto ou sequência repetida."}},
))
def criar_termo(contrato_id: str):
    resultado = contrato_service.criar_termo(
        contrato_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 201


@bp.patch("/<contrato_id>/termos/<termo_id>")
@require_auth(*_AUTH_ESCRITA)
@swag_from(_doc(
    "Editar termo aditivo", _DESC_TERMO,
    [_PARAM_ID,
     {"name": "termo_id", "in": "path", "type": "integer", "required": True},
     _corpo_param(_PROPS_TERMO)],
    {"200": {"description": "Termo atualizado."},
     "409": {"description": "Período sobreposto ou sequência repetida."}},
))
def atualizar_termo(contrato_id: str, termo_id: str):
    resultado = contrato_service.atualizar_termo(
        contrato_id, termo_id, _json(), usuario=_usuario()
    )
    return jsonify(resultado), 200
