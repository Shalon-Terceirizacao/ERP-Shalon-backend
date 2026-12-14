"""Regras de negócio de contratos.

A rota não conhece detalhes do banco: o service valida a entrada, chama o
repository e monta a resposta.

**Nada do que esta camada devolve como situação, valor ou divergência está
gravado.** Tudo é calculado na leitura por `modules.contratos.regras`, a partir
dos dados atuais — quando a equipe corrige o contrato, a divergência desaparece
sozinha. Para listar e paginar, o mesmo cálculo é feito em SQL pelas views
`vw_contratos_valores` e `vw_contratos_vigencia`; os testes comparam as duas
implementações.

Valores monetários saem como texto (`"42036074.66"`), não como número: float
não representa centavos com exatidão e esta API trafega faturamento.
"""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from core.models.contratos import (
    ESFERAS,
    OBJETOS_QUE_PRORROGAM,
    OBJETOS_TERMO,
    SITUACOES_MANUAIS,
    STATUS_CONTRATO,
    TIPOS_ITEM,
    TIPOS_TERMO,
    TURNOS,
)
from modules.contratos import regras
from modules.contratos import repository as contrato_repository
from modules.contratos.exceptions import (
    AvisoNaoCalculado,
    ContratoDuplicado,
    ContratoNaoEncontrado,
    ErroNaoEhAviso,
    OrgaoNaoEncontrado,
    ParametroInvalido,
    PeriodoSobreposto,
    ReferenciaDuplicada,
    RegistroNaoEncontrado,
    RepactuacaoDuplicada,
    SequenciaDuplicada,
)

CAMPOS_OBRIGATORIOS = ("orgao_id", "numero_contrato", "lei", "data_inicio")

# Vocabulários do model, para não divergirem do CHECK do banco.
STATUS_PERMITIDOS = set(STATUS_CONTRATO)
SITUACOES_PERMITIDAS = set(SITUACOES_MANUAIS)

# A situação calculada: as marcações manuais mais VIGENTE, que é o estado de
# quem não tem marcação e está dentro do período.
SITUACOES_CALCULADAS = SITUACOES_PERMITIDAS | {"VIGENTE"}

LIMITES_TEXTO = {
    # Alargados pela 005 junto com as colunas.
    "numero_contrato": 60,
    "contrato_analit": 60,
    "processo_licitatorio": 150,
    "cidade_servico": 60,
    "endereco_servico": 150,
    "cct_faturada": 10,
    "ordem_servico": 50,
    # A coluna é TEXT; o limite aqui é sanidade de entrada, não restrição do
    # banco.
    "observacao_vigencia": 300,
}

# Query params aceitos em cada rota de leitura. Um parâmetro desconhecido é
# recusado em vez de ignorado: filtro com nome errado devolveria a lista
# inteira como se o filtro tivesse sido aplicado.
PARAMS_LISTAGEM = {
    "page", "per_page", "ordenar", "situacao", "status", "uf", "esfera",
    "lei", "orgao_id", "numero", "vencendo_em",
}
PARAMS_PAINEL = {"page", "per_page", "nivel", "status", "uf", "esfera", "orgao_id"}
PARAMS_FATURAMENTO = {"situacao", "status", "uf", "esfera", "lei", "orgao_id"}
PARAMS_EFETIVO = {"page", "per_page", "ativos"}

PER_PAGE_PADRAO = 20
PER_PAGE_MAX = 100


# --- conversões de entrada --------------------------------------------------

def _texto(valor, campo: str, limite: int) -> str | None:
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ParametroInvalido(f"'{campo}' deve ser texto")
    valor = valor.strip()
    if not valor:
        return None
    if len(valor) > limite:
        raise ParametroInvalido(f"'{campo}' excede {limite} caracteres")
    return valor


def _data(valor, campo: str) -> date | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, date):
        return valor
    try:
        return datetime.strptime(str(valor), "%Y-%m-%d").date()
    except (TypeError, ValueError) as erro:
        raise ParametroInvalido(f"'{campo}' deve estar no formato YYYY-MM-DD") from erro


def _decimal(valor, campo: str) -> Decimal | None:
    if valor is None or valor == "":
        return None
    try:
        convertido = Decimal(str(valor))
    except (InvalidOperation, TypeError) as erro:
        raise ParametroInvalido(f"'{campo}' deve ser numérico") from erro
    if convertido < 0:
        raise ParametroInvalido(f"'{campo}' não pode ser negativo")
    return convertido


def _inteiro(valor, campo: str) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError) as erro:
        raise ParametroInvalido(f"'{campo}' deve ser um inteiro") from erro


def normalizar_id(contrato_id) -> UUID:
    """Converte o identificador recebido na URL em UUID."""
    if isinstance(contrato_id, UUID):
        return contrato_id
    try:
        return UUID(str(contrato_id))
    except (AttributeError, TypeError, ValueError) as erro:
        raise ParametroInvalido("contrato_id deve ser um UUID") from erro


# --- serialização de saída --------------------------------------------------

# Campos monetários: saem sempre com dois decimais. Itens do tipo HORA geram
# escala 4 (horas_mes com 2 casas x valor_unitario com 2 casas), e sem isto o
# mesmo valor apareceria como "147649.92" na listagem e "147649.9200" no
# faturamento. O arredondamento é só de apresentação — a view e as regras
# continuam somando com a escala cheia.
CAMPOS_DINHEIRO = frozenset({
    "mensal", "anual", "soma_itens", "valor_mensal", "valor_anual",
    "valor_unitario", "valor_global_mensal",
})

CENTAVO = Decimal("0.01")


def _dinheiro(valor):
    """Decimal monetário como texto com dois decimais."""
    if valor is None:
        return None
    if not isinstance(valor, Decimal):
        valor = Decimal(str(valor))
    return str(valor.quantize(CENTAVO, rounding=ROUND_HALF_UP))


def _valor(valor):
    """Serializa para JSON. Decimal vira texto: centavo não cabe em float."""
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, (date, datetime)):
        return valor.isoformat()
    if isinstance(valor, UUID):
        return str(valor)
    return valor


def _dict(valores: dict) -> dict:
    return {
        chave: _dinheiro(valor) if chave in CAMPOS_DINHEIRO else _valor(valor)
        for chave, valor in valores.items()
    }


# --- validação dos filtros --------------------------------------------------

def _recusar_desconhecidos(args, permitidos: set) -> None:
    sobrando = sorted(set(args.keys()) - permitidos)
    if sobrando:
        raise ParametroInvalido(
            "Parâmetros não reconhecidos: " + ", ".join(sobrando)
        )


def _inteiro_query(args, nome: str, padrao, minimo: int, maximo: int):
    texto = args.get(nome)
    if texto is None or texto == "":
        return padrao
    texto = str(texto)
    if not texto.isascii() or not texto.isdecimal() or len(texto) > 10:
        raise ParametroInvalido(
            f"{nome} deve ser um inteiro entre {minimo} e {maximo}"
        )
    valor = int(texto)
    if not minimo <= valor <= maximo:
        raise ParametroInvalido(f"{nome} deve estar entre {minimo} e {maximo}")
    return valor


def _validar_paginacao(args) -> tuple[int, int]:
    return (
        _inteiro_query(args, "page", 1, 1, 2147483647),
        _inteiro_query(args, "per_page", PER_PAGE_PADRAO, 1, PER_PAGE_MAX),
    )


def _vocabulario(args, nome: str, permitidos: set) -> str | None:
    valor = (args.get(nome) or "").strip()
    if not valor:
        return None
    if valor not in permitidos:
        raise ParametroInvalido(
            f"'{nome}' deve ser um de: " + ", ".join(sorted(permitidos))
        )
    return valor


def _validar_filtros(args) -> dict:
    """Filtros comuns às rotas de leitura, já validados."""
    uf = (args.get("uf") or "").strip().upper()
    if uf and (len(uf) != 2 or not uf.isalpha()):
        raise ParametroInvalido("'uf' deve ter duas letras")

    return {
        "situacao": _vocabulario(args, "situacao", SITUACOES_CALCULADAS),
        "status": _vocabulario(args, "status", STATUS_PERMITIDOS),
        "esfera": _vocabulario(args, "esfera", set(ESFERAS)),
        "uf": uf or None,
        "lei": _texto(args.get("lei"), "lei", 20),
        "orgao_id": (
            _inteiro_query(args, "orgao_id", None, 1, 2147483647)
            if args.get("orgao_id")
            else None
        ),
        "numero": _texto(args.get("numero"), "numero", LIMITES_TEXTO["numero_contrato"]),
        "vencendo_em": (
            _inteiro_query(args, "vencendo_em", None, 0, 3650)
            if args.get("vencendo_em") not in (None, "")
            else None
        ),
    }


def _paginacao(page: int, per_page: int, total: int) -> dict:
    return {
        "page": page,
        "per_page": per_page,
        "total": total,
        "pages": (total + per_page - 1) // per_page if per_page else 0,
    }


# --- leitura ----------------------------------------------------------------

def _linha_listagem(linha: dict) -> dict:
    """Uma linha da listagem, com o órgão aninhado."""
    return {
        "contrato_id": _valor(linha["contrato_id"]),
        "numero_contrato": linha["numero_contrato"],
        "contrato_analit": linha["contrato_analit"],
        "situacao": linha["situacao"],
        "status_contrato": linha["status_contrato"],
        "assinado": linha["assinado"],
        "lei": linha["lei"],
        "orgao": {
            "orgao_id": linha["orgao_id"],
            "nome": linha["orgao_nome"],
            "uf": linha["uf"],
            "cidade": linha["orgao_cidade"],
            "esfera": linha["esfera"],
        },
        "cidade_servico": linha["cidade_servico"],
        "vigencia_inicio": _valor(linha["vigencia_inicio"]),
        "vigencia_fim": _valor(linha["vigencia_fim"]),
        "origem_vigencia": linha["origem_vigencia"],
        "dias_para_vencer": linha["dias_para_vencer"],
        "limite_vigencia": _valor(linha["limite_vigencia"]),
        "valor_mensal": _dinheiro(linha["valor_mensal"]),
        "valor_anual": _dinheiro(linha["valor_anual"]),
        "postos": linha["postos"],
        "funcionarios": linha["funcionarios"],
        "qtd_itens": linha["qtd_itens"],
    }


def listar_contratos(args, dia: date | None = None) -> dict:
    """Listagem paginada. Situação e valores vêm calculados do banco."""
    _recusar_desconhecidos(args, PARAMS_LISTAGEM)
    page, per_page = _validar_paginacao(args)
    ordenar = (args.get("ordenar") or "vencimento").strip()
    if ordenar not in contrato_repository.ORDENACOES:
        raise ParametroInvalido(
            "'ordenar' deve ser um de: "
            + ", ".join(sorted(contrato_repository.ORDENACOES))
        )

    linhas, total = contrato_repository.listar(
        _validar_filtros(args),
        limite=per_page,
        offset=(page - 1) * per_page,
        ordenar=ordenar,
        dia=dia or date.today(),
    )
    data = [_linha_listagem(linha) for linha in linhas]
    return {
        "data": data,
        "pagination": _paginacao(page, per_page, total),
        "message": "Registros encontrados" if data else "Nenhum contrato encontrado",
    }


def _item(item) -> dict:
    return {
        "item_id": item.item_id,
        "tipo_cobranca": item.tipo_cobranca,
        "funcao": getattr(item.funcao, "nome", None),
        "complemento": getattr(item.complemento, "nome", None),
        "jornada": getattr(item.jornada, "nome", None),
        "turno": item.turno,
        "postos": item.postos,
        "funcionarios": item.funcionarios,
        "horas_mes": _valor(item.horas_mes),
        "valor_unitario": _dinheiro(item.valor_unitario),
        "valor_mensal": _dinheiro(item.valor_mensal),
        "ordem": item.ordem,
    }


def _termo(termo) -> dict:
    return {
        "termo_id": termo.termo_id,
        "sequencia": termo.sequencia,
        # `tipo` é o instrumento (ADITIVO/APOSTILAMENTO); `objeto` é para que
        # serve. Ver migration 008.
        "tipo": termo.tipo,
        "objeto": termo.objeto,
        "numero": termo.numero,
        "data_assinatura": _valor(termo.data_assinatura),
        # Nulos nos termos que não mexem na vigência.
        "vigencia_inicio": _valor(termo.vigencia_inicio),
        "vigencia_fim": _valor(termo.vigencia_fim),
        "valor_mensal": _dinheiro(termo.valor_mensal),
        "assinado": termo.assinado,
        "historico_incompleto": termo.historico_incompleto,
    }


def _detalhe(contrato, conferidos: frozenset, dia: date) -> dict:
    """O contrato com tudo o que a tela precisa, num cálculo só."""
    resumo = regras.resumo(contrato, dia)
    divergencias = regras.divergencias(contrato, dia, conferidos)
    orgao = contrato.orgao
    return {
        "contrato_id": _valor(contrato.contrato_id),
        "numero_contrato": contrato.numero_contrato,
        "contrato_analit": contrato.contrato_analit,
        "objeto": contrato.objeto,
        "descricao": contrato.descricao,
        "processo_licitatorio": contrato.processo_licitatorio,
        "ordem_servico": contrato.ordem_servico,
        "status_contrato": contrato.status_contrato,
        "situacao_manual": contrato.situacao_manual,
        "assinado": contrato.assinado,
        "lei": getattr(contrato.lei, "codigo", None),
        "sindicato": getattr(contrato.sindicato, "nome", None),
        "cct_faturada": contrato.cct_faturada,
        "orgao": {
            "orgao_id": getattr(orgao, "orgao_id", None),
            "nome": getattr(orgao, "nome", None),
            "uf": getattr(orgao, "uf", None),
            "cidade": getattr(orgao, "cidade", None),
            "esfera": getattr(orgao, "esfera", None),
            "cnpj": getattr(getattr(orgao, "cliente", None), "cnpj", None),
        },
        "cidade_servico": contrato.cidade_servico,
        "endereco_servico": contrato.endereco_servico,
        "vigencia_original_inicio": _valor(contrato.data_inicio),
        "vigencia_original_fim": _valor(contrato.data_fim),
        "limite_vigencia": _valor(contrato.limite_vigencia),
        "observacao_vigencia": contrato.observacao_vigencia,
        "observacoes": contrato.observacoes,
        # Calculado, nunca gravado. Ver o cabeçalho do módulo.
        "resumo": _dict(resumo),
        "divergencias": [d.to_dict() for d in divergencias],
        "contagem_divergencias": regras.contagem(divergencias),
        "itens": [_item(i) for i in contrato.itens],
        "termos": [_termo(t) for t in contrato.termos],
        "repactuacoes": [
            {
                "repactuacao_id": r.repactuacao_id,
                "ano_cct": r.ano_cct,
                "status": r.status,
            }
            for r in contrato.repactuacoes
        ],
        "contatos": [
            {
                "contato_id": c.contato_id,
                "nome": c.nome,
                "papel": c.papel,
                "email": c.email,
                "telefone": c.telefone,
                "ativo": c.ativo,
            }
            for c in contrato.contatos
        ],
    }


def obter_contrato(contrato_id, dia: date | None = None) -> dict:
    """Um contrato com resumo, itens e divergências. 404 se não existir."""
    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_para_regras(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()
    conferidos = contrato_repository.avisos_conferidos(identidade)
    return {
        "data": _detalhe(contrato, conferidos, dia or date.today()),
        "message": "Contrato encontrado",
    }


def divergencias_do_contrato(contrato_id, dia: date | None = None) -> dict:
    """As divergências de um contrato. 404 se não existir."""
    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_para_regras(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()
    dia = dia or date.today()
    divergencias = regras.divergencias(
        contrato, dia, contrato_repository.avisos_conferidos(identidade)
    )
    return {
        "data": {
            "contrato_id": _valor(contrato.contrato_id),
            "numero_contrato": contrato.numero_contrato,
            "orgao": getattr(contrato.orgao, "nome", None),
            "contagem": regras.contagem(divergencias),
            "divergencias": [d.to_dict() for d in divergencias],
        },
        "message": (
            "Divergências encontradas" if divergencias else "Nenhuma divergência"
        ),
    }


def painel_divergencias(args, dia: date | None = None) -> dict:
    """Contratos que exigem ação, dos mais críticos para os menos.

    Calcula as regras de todos os contratos filtrados e pagina em memória: o
    nível das divergências não existe no banco para ser filtrado em SQL. Ver
    `repository.listar_para_regras`.
    """
    _recusar_desconhecidos(args, PARAMS_PAINEL)
    page, per_page = _validar_paginacao(args)
    nivel = _vocabulario(args, "nivel", {"ERRO", "AVISO"})
    dia = dia or date.today()

    filtros = _validar_filtros(
        {k: v for k, v in args.items() if k in {"status", "uf", "esfera", "orgao_id"}}
    )
    contratos = contrato_repository.listar_para_regras(filtros)
    conferidos = contrato_repository.avisos_conferidos_em_lote(
        c.contrato_id for c in contratos
    )

    linhas = []
    for contrato in contratos:
        divergencias = regras.divergencias(
            contrato, dia, conferidos.get(contrato.contrato_id, frozenset())
        )
        if nivel:
            divergencias = [d for d in divergencias if d.nivel == nivel]
        if not divergencias:
            continue
        contagem = regras.contagem(divergencias)
        linhas.append({
            "contrato_id": _valor(contrato.contrato_id),
            "numero_contrato": contrato.numero_contrato,
            "orgao": getattr(contrato.orgao, "nome", None),
            "uf": getattr(contrato.orgao, "uf", None),
            "situacao": regras.situacao(contrato, dia),
            "valor_mensal": _dinheiro(regras.mensal(contrato)),
            "contagem": contagem,
            "divergencias": [d.to_dict() for d in divergencias],
        })

    # Mais erros primeiro, depois mais avisos: a ordem em que se trabalha a fila.
    linhas.sort(
        key=lambda linha: (
            -linha["contagem"]["erros"],
            -linha["contagem"]["avisos"],
            linha["numero_contrato"],
        )
    )
    total = len(linhas)
    inicio = (page - 1) * per_page
    pagina = linhas[inicio:inicio + per_page]
    return {
        "data": pagina,
        "pagination": _paginacao(page, per_page, total),
        "resumo": {
            "contratos_avaliados": len(contratos),
            "contratos_com_divergencia": total,
            "erros": sum(linha["contagem"]["erros"] for linha in linhas),
            "avisos": sum(linha["contagem"]["avisos"] for linha in linhas),
        },
        "message": (
            "Contratos com divergência" if pagina else "Nenhuma divergência encontrada"
        ),
    }


def faturamento(args, dia: date | None = None) -> dict:
    """Totais de faturamento e as quebras por UF, lei e âmbito."""
    _recusar_desconhecidos(args, PARAMS_FATURAMENTO)
    agregado = contrato_repository.agregar_faturamento(
        _validar_filtros(args), dia or date.today()
    )
    return {
        "data": {
            "total": _dict(agregado["total"]),
            "por_uf": [_dict(linha) for linha in agregado["por_uf"]],
            "por_lei": [_dict(linha) for linha in agregado["por_lei"]],
            "por_esfera": [_dict(linha) for linha in agregado["por_esfera"]],
        },
        "message": "Faturamento calculado",
    }


def _booleano(args, nome: str, padrao: bool) -> bool:
    valor = (args.get(nome) or "").strip().lower()
    if not valor:
        return padrao
    if valor in ("true", "1", "sim"):
        return True
    if valor in ("false", "0", "nao", "não"):
        return False
    raise ParametroInvalido(f"'{nome}' deve ser true ou false")


def colaboradores_do_contrato(contrato_id, args) -> dict:
    """Quem trabalha neste contrato, pelo de-para de departamento.

    **O vínculo não é o real.** `alocacoes` e `postos_trabalho` estão vazias;
    este resultado vem de `departamento_contrato`, o de-para do texto livre
    `colaboradores.departamento`, derivado por script e ainda não conferido por
    pessoa na maior parte.

    Por isso a resposta carrega `mapeamento` e `cobertura` junto dos dados: um
    mapeamento de 36% não pode circular como se fosse o efetivo completo, e
    quem consome precisa ver isso sem ter de ir procurar.
    """
    _recusar_desconhecidos(args, PARAMS_EFETIVO)
    page, per_page = _validar_paginacao(args)
    apenas_ativos = _booleano(args, "ativos", True)

    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_contrato_resumido(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()

    departamentos = contrato_repository.departamentos_do_contrato(identidade)
    registros, total = contrato_repository.listar_colaboradores_do_contrato(
        identidade,
        limite=per_page,
        offset=(page - 1) * per_page,
        apenas_ativos=apenas_ativos,
    )
    cobertura = contrato_repository.cobertura_do_depara()
    todos_confirmados = bool(departamentos) and all(
        d["confirmado"] for d in departamentos
    )

    if not departamentos:
        aviso = (
            "Nenhum departamento mapeado para este contrato: o efetivo não "
            "pode ser determinado. Revise o de-para "
            "(temp_files/depara_departamento_contrato_v2.csv)."
        )
    elif todos_confirmados:
        aviso = None
    else:
        aviso = (
            "Vínculo derivado do texto do departamento por script, ainda não "
            "conferido por pessoa. Pode incluir ou omitir colaboradores."
        )

    return {
        "data": [
            {
                "colaborador_id": c.colaborador_id,
                "nome": c.nome,
                "cargo": c.cargo,
                "departamento": c.departamento,
                "data_admissao": _valor(c.data_admissao),
                "situacao": c.situacao,
                "ativo": c.data_demissao is None,
            }
            for c in registros
        ],
        "pagination": _paginacao(page, per_page, total),
        "contrato": _dict(contrato),
        "mapeamento": {
            "via": "departamento_contrato",
            "departamentos": departamentos,
            "confirmado": todos_confirmados,
            "aviso": aviso,
        },
        "cobertura": cobertura,
        "message": (
            "Colaboradores encontrados" if registros
            else "Nenhum colaborador para este contrato"
        ),
    }


# --- escrita ----------------------------------------------------------------

def validar(data: dict) -> dict:
    """Valida o payload e resolve órgão, cliente e lei. Levanta ErroContrato."""
    if not isinstance(data, dict):
        raise ParametroInvalido("Corpo da requisição deve ser um objeto JSON")

    faltando = [c for c in CAMPOS_OBRIGATORIOS if data.get(c) in (None, "")]
    if faltando:
        raise ParametroInvalido(
            "Campos obrigatórios ausentes: " + ", ".join(faltando)
        )

    orgao_id = _inteiro(data["orgao_id"], "orgao_id")
    orgao = contrato_repository.obter_orgao(orgao_id)
    if orgao is None:
        raise OrgaoNaoEncontrado()

    lei = contrato_repository.obter_lei_por_codigo(str(data["lei"]).strip())
    if lei is None:
        raise ParametroInvalido(
            "'lei' não corresponde a nenhuma lei cadastrada "
            "(ex.: '8.666/93', '14.133/21', 'PRIVADO')"
        )

    numero_contrato = _texto(
        data["numero_contrato"], "numero_contrato", LIMITES_TEXTO["numero_contrato"]
    )
    if contrato_repository.numero_ja_usado(orgao_id, numero_contrato):
        raise ContratoDuplicado()

    data_inicio = _data(data["data_inicio"], "data_inicio")
    data_fim = _data(data.get("data_fim"), "data_fim")
    limite_vigencia = _data(data.get("limite_vigencia"), "limite_vigencia")

    if data_fim and data_fim < data_inicio:
        raise ParametroInvalido("'data_fim' não pode ser anterior a 'data_inicio'")
    if limite_vigencia and limite_vigencia < data_inicio:
        raise ParametroInvalido(
            "'limite_vigencia' não pode ser anterior a 'data_inicio'"
        )

    status = str(data.get("status_contrato") or "ATIVO").upper()
    if status not in STATUS_PERMITIDOS:
        raise ParametroInvalido(
            "'status_contrato' deve ser um de: " + ", ".join(sorted(STATUS_PERMITIDOS))
        )

    situacao = data.get("situacao_manual")
    if situacao not in (None, "") and situacao not in SITUACOES_PERMITIDAS:
        raise ParametroInvalido(
            "'situacao_manual' deve ser um de: " + ", ".join(sorted(SITUACOES_PERMITIDAS))
        )

    return {
        "orgao_id": orgao_id,
        "cliente_id": orgao.cliente_id,
        "lei_id": lei.lei_id,
        "numero_contrato": numero_contrato,
        "data_inicio": data_inicio,
        "data_fim": data_fim,
        "limite_vigencia": limite_vigencia,
        "status_contrato": status,
        "situacao_manual": situacao or None,
        "descricao": data.get("descricao"),
        "objeto": data.get("objeto"),
        "observacoes": data.get("observacoes"),
        "assinado": bool(data.get("assinado", False)),
        "valor_mensal": _decimal(data.get("valor_mensal"), "valor_mensal"),
        "valor_anual": _decimal(data.get("valor_anual"), "valor_anual"),
        "apolice_seguro_garantia_numero": data.get("apolice_seguro_garantia_numero"),
        "apolice_seguro_garantia_vigencia": data.get(
            "apolice_seguro_garantia_vigencia"
        ),
        **{
            campo: _texto(data.get(campo), campo, limite)
            for campo, limite in LIMITES_TEXTO.items()
            if campo != "numero_contrato"
        },
    }


def create_contrato(contrato_data: dict) -> dict:
    """Valida e cria um contrato. @return dict com contrato_id."""
    return contrato_repository.create_contrato(validar(contrato_data))


# ===========================================================================
# ESCRITA
#
# As validações abaixo são a tradução dos `Form.clean()` do sistema de origem
# (temp_files/gestao-integrada-v1/contratos/forms.py). Onde o integrado
# preenche um campo por conveniência (funcionários = postos, limite de vigência
# pela lei), aqui é feito igual — e registrado em evento quando muda vigência,
# porque é o que dá rastro ao contrato.
#
# `usuario` é o `sub` do JWT (o conta_id). Guardamos o identificador, não o
# nome nem o e-mail: é estável, não duplica dado pessoal em coluna de texto, e
# resolver para nome é uma junção que a tela faz quando precisa.
# ===========================================================================

TIPOS_EVENTO = (
    "CONTATO", "PROTOCOLO", "OFÍCIO", "REUNIÃO", "NOTIFICAÇÃO", "OBSERVAÇÃO",
)
PAPEIS_CONTATO = ("GESTOR", "FISCAL", "OUTRO")
STATUS_REPACTUACAO = (
    "CONCEDIDO", "PENDENTE", "INICIADO PELA CCT VIGENTE", "SOLICITAR",
    "NÃO REAJUSTA", "SEM CCT",
)

# Campos do contrato cuja alteração vira evento na linha do tempo. São os que
# mudam prazo ou situação — o que alguém vai querer saber quem mexeu e quando.
CAMPOS_COM_EVENTO = {
    "situacao_manual": "Status de renovação",
    "limite_vigencia": "Limite de vigência",
    "data_inicio": "Início do contrato",
    "data_fim": "Término da vigência original",
}

# O que o PATCH do contrato aceita. `orgao_id` e `cliente_id` ficam de fora de
# propósito: trocar o órgão muda a chave natural e o cliente faturado — é outro
# contrato, não uma edição deste.
CAMPOS_PATCH_CONTRATO = {
    "numero_contrato", "contrato_analit", "processo_licitatorio", "ordem_servico",
    "objeto", "descricao", "lei", "sindicato", "cct_faturada", "data_inicio",
    "data_fim", "limite_vigencia", "cidade_servico", "endereco_servico",
    "status_contrato", "situacao_manual", "observacao_vigencia", "observacoes",
    "assinado", "valor_global_mensal",
}


def _corpo(data) -> dict:
    if not isinstance(data, dict):
        raise ParametroInvalido("Corpo da requisição deve ser um objeto JSON")
    return data


def _recusar_campos_desconhecidos(data: dict, permitidos: set, onde: str) -> None:
    sobrando = sorted(set(data) - permitidos)
    if sobrando:
        raise ParametroInvalido(
            f"Campos não aceitos em {onde}: " + ", ".join(sobrando)
        )


def _booleano_campo(valor, campo: str) -> bool:
    if isinstance(valor, bool):
        return valor
    raise ParametroInvalido(f"'{campo}' deve ser true ou false")


def _inteiro_positivo(valor, campo: str, minimo=0):
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ParametroInvalido(f"'{campo}' deve ser um número inteiro")
    if valor < minimo:
        raise ParametroInvalido(f"'{campo}' não pode ser menor que {minimo}")
    return valor


def _evento_de_sistema(texto: str, usuario: str | None, dia: date) -> dict:
    """Evento que o sistema registra sozinho, não alguém digitando."""
    return {
        "data": dia,
        "tipo": "SISTEMA",
        "descricao": texto,
        "automatico": True,
        "registrado_por": usuario,
    }


# --- contrato ---------------------------------------------------------------

def _validar_patch_contrato(data: dict, contrato) -> dict:
    """Só os campos enviados, validados. Chave ausente não mexe na coluna."""
    _recusar_campos_desconhecidos(data, CAMPOS_PATCH_CONTRATO, "contrato")
    if not data:
        raise ParametroInvalido("Nenhum campo para alterar")

    campos: dict = {}

    for campo in ("contrato_analit", "processo_licitatorio", "ordem_servico",
                  "cidade_servico", "endereco_servico", "cct_faturada",
                  "observacao_vigencia", "numero_contrato"):
        if campo in data:
            campos[campo] = _texto(data[campo], campo, LIMITES_TEXTO.get(campo, 300))

    for campo in ("objeto", "descricao", "observacoes"):
        if campo in data:
            valor = data[campo]
            if valor is not None and not isinstance(valor, str):
                raise ParametroInvalido(f"'{campo}' deve ser texto")
            campos[campo] = (valor or "").strip() or None

    for campo in ("data_inicio", "data_fim", "limite_vigencia"):
        if campo in data:
            campos[campo] = _data(data[campo], campo)

    if "valor_global_mensal" in data:
        campos["valor_global_mensal"] = _decimal(
            data["valor_global_mensal"], "valor_global_mensal"
        )
    if "assinado" in data:
        campos["assinado"] = _booleano_campo(data["assinado"], "assinado")

    if "status_contrato" in data:
        valor = str(data["status_contrato"] or "").upper()
        if valor not in STATUS_PERMITIDOS:
            raise ParametroInvalido(
                "'status_contrato' deve ser um de: "
                + ", ".join(sorted(STATUS_PERMITIDOS))
            )
        campos["status_contrato"] = valor

    if "situacao_manual" in data:
        valor = data["situacao_manual"]
        if valor in (None, ""):
            campos["situacao_manual"] = None
        elif valor not in SITUACOES_PERMITIDAS:
            raise ParametroInvalido(
                "'situacao_manual' deve ser um de: "
                + ", ".join(sorted(SITUACOES_PERMITIDAS))
            )
        else:
            campos["situacao_manual"] = valor

    if "lei" in data:
        lei = contrato_repository.obter_lei_por_codigo(str(data["lei"] or "").strip())
        if lei is None:
            raise ParametroInvalido(
                "'lei' não corresponde a nenhuma lei cadastrada"
            )
        campos["lei_id"] = lei.lei_id
    if "sindicato" in data:
        if data["sindicato"] in (None, ""):
            campos["sindicato_id"] = None
        else:
            referencias = contrato_repository.listar_referencias()["sindicatos"]
            achado = next(
                (s for s in referencias
                 if s["nome"].upper() == str(data["sindicato"]).strip().upper()),
                None,
            )
            if achado is None:
                raise ParametroInvalido(
                    "'sindicato' não corresponde a nenhum sindicato cadastrado"
                )
            campos["sindicato_id"] = achado["sindicato_id"]

    # Coerência das datas, considerando o que NÃO está sendo alterado.
    inicio = campos.get("data_inicio", contrato.data_inicio)
    fim = campos.get("data_fim", contrato.data_fim)
    limite = campos.get("limite_vigencia", contrato.limite_vigencia)
    if inicio is None:
        raise ParametroInvalido("'data_inicio' não pode ficar vazia")
    if fim and fim < inicio:
        raise ParametroInvalido("'data_fim' não pode ser anterior a 'data_inicio'")
    if limite and limite < inicio:
        raise ParametroInvalido(
            "'limite_vigencia' não pode ser anterior a 'data_inicio'"
        )

    if "numero_contrato" in campos:
        if not campos["numero_contrato"]:
            raise ParametroInvalido("'numero_contrato' não pode ficar vazio")
        if contrato_repository.numero_usado_por_outro(
            contrato.orgao_id, campos["numero_contrato"], contrato.contrato_id
        ):
            raise ContratoDuplicado()

    return campos


def atualizar_contrato(contrato_id, data, usuario=None, dia: date | None = None) -> dict:
    """Edita o contrato, preenche o limite pela lei e registra o que mudou.

    Dois efeitos colaterais, iguais aos do sistema de origem:

    1. **Limite de vigência em branco é calculado pela lei.** O formulário de lá
       diz "deixe em branco para o sistema calcular ao salvar". Sem isso, o
       contrato nasceria com o ERRO "limite de vigência não informado" que a
       própria lei já responde.
    2. **Alteração de prazo ou situação vira evento**, na mesma transação. Um
       contrato cujo limite mudou sem registro de quem mudou não é auditável.
    """
    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_para_regras(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()

    dia = dia or date.today()
    campos = _validar_patch_contrato(_corpo(data), contrato)

    # Efeito 1: limite em branco, calculado pela lei do contrato (já com a lei
    # nova, se ela estiver sendo trocada nesta mesma chamada).
    limite_pedido = campos.get("limite_vigencia", contrato.limite_vigencia)
    if limite_pedido is None:
        # Com a lei e a data que vão VALER depois desta edição, não as atuais:
        # trocar a lei e limpar o limite na mesma chamada tem de calcular pelo
        # prazo da lei nova.
        prazo = (
            _prazo_da_lei(campos["lei_id"])
            if "lei_id" in campos
            else (contrato.lei.prazo_meses if contrato.lei else None)
        )
        calculado = regras.limite_legal_de(
            campos.get("data_inicio", contrato.data_inicio), prazo
        )
        if calculado is not None:
            campos["limite_vigencia"] = calculado

    # Efeito 2: eventos do que mudou de fato.
    eventos = []
    for campo, rotulo in CAMPOS_COM_EVENTO.items():
        if campo not in campos:
            continue
        antes, depois = getattr(contrato, campo), campos[campo]
        if antes == depois:
            continue
        eventos.append(_evento_de_sistema(
            f"{rotulo} alterado: {_rotulo_valor(antes)} → {_rotulo_valor(depois)}.",
            usuario, dia,
        ))

    atualizado = contrato_repository.atualizar_contrato(identidade, campos, eventos)
    if atualizado is None:
        raise ContratoNaoEncontrado()
    return {
        "data": _dict(atualizado),
        "message": "Contrato atualizado",
    }


def _prazo_da_lei(lei_id: int) -> int | None:
    return next(
        (
            lei["prazo_meses"]
            for lei in contrato_repository.listar_referencias()["leis"]
            if lei["lei_id"] == lei_id
        ),
        None,
    )


def _rotulo_valor(valor) -> str:
    """Como o valor aparece no texto do evento."""
    if valor is None or valor == "":
        return "automático"
    if isinstance(valor, (date, datetime)):
        return valor.strftime("%d/%m/%Y")
    return str(valor)


def _referencia_por_nome(tipo: str, nome, campo: str, obrigatorio: bool):
    """Resolve o nome de uma lista de referência para o seu id.

    A API recebe o NOME, como já faz com `lei` no POST do contrato: as listas
    são pequenas, os nomes são únicos, e o cliente não precisa carregar ids.
    Nome que não existe é recusado com a mesma orientação do sistema de origem
    — cadastre em Tabelas de referência — em vez de criado na hora, que
    encheria a lista de grafias novas a cada digitação errada.
    """
    if nome in (None, ""):
        if obrigatorio:
            raise ParametroInvalido(f"'{campo}' é obrigatório")
        return None
    if not isinstance(nome, str):
        raise ParametroInvalido(f"'{campo}' deve ser texto")
    alvo = nome.strip().upper()
    _, coluna_id, _ = contrato_repository.REFERENCIAS[tipo]
    achado = next(
        (
            linha
            for linha in contrato_repository.listar_referencias()[tipo]
            if (linha.get("nome") or "").upper() == alvo
        ),
        None,
    )
    if achado is None:
        raise ParametroInvalido(
            f"'{campo}' não existe: \"{nome}\". Cadastre em "
            f"/api/v1/contratos/referencias/{tipo} antes de usar."
        )
    return achado[coluna_id]


def _contrato_ou_404(contrato_id) -> UUID:
    identidade = normalizar_id(contrato_id)
    if not contrato_repository.contrato_existe(identidade):
        raise ContratoNaoEncontrado()
    return identidade


# --- itens ------------------------------------------------------------------

CAMPOS_ITEM = {
    "tipo_cobranca", "funcao", "complemento", "jornada", "turno", "postos",
    "funcionarios", "horas_mes", "valor_unitario", "ordem",
}


def _validar_item(data: dict, parcial: bool, atual: dict | None = None) -> dict:
    """Valida o item. Tradução de `ItemForm.clean()` do sistema de origem.

    POSTO cobra por posto/mês e não tem horas; HORA cobra por hora e não tem
    postos. O banco tem CHECK para essa coerência (migration 005), então
    zerar o campo do outro tipo não é cosmético: sem isso o INSERT é recusado.
    """
    _recusar_campos_desconhecidos(data, CAMPOS_ITEM, "item")
    base = atual or {}
    campos: dict = {}

    tipo = data.get("tipo_cobranca", base.get("tipo_cobranca") or "POSTO")
    tipo = str(tipo).upper()
    if tipo not in TIPOS_ITEM:
        raise ParametroInvalido(
            "'tipo_cobranca' deve ser um de: " + ", ".join(TIPOS_ITEM)
        )
    campos["tipo_cobranca"] = tipo

    # A função é obrigatória; o integrado recusa item sem função.
    if "funcao" in data or not parcial:
        campos["funcao_id"] = _referencia_por_nome(
            "funcoes", data.get("funcao"), "funcao", obrigatorio=True
        )
    if "complemento" in data:
        campos["complemento_id"] = _referencia_por_nome(
            "complementos", data["complemento"], "complemento", obrigatorio=False
        )
    if "jornada" in data:
        campos["jornada_id"] = _referencia_por_nome(
            "jornadas", data["jornada"], "jornada", obrigatorio=False
        )

    if "turno" in data:
        valor = data["turno"]
        if valor in (None, ""):
            campos["turno"] = None
        else:
            if str(valor).upper() not in TURNOS:
                raise ParametroInvalido(
                    "'turno' deve ser um de: " + ", ".join(TURNOS)
                )
            campos["turno"] = str(valor).upper()

    if "valor_unitario" in data:
        campos["valor_unitario"] = _decimal(
            data["valor_unitario"], "valor_unitario"
        )
    if "ordem" in data:
        campos["ordem"] = _inteiro_positivo(data["ordem"], "ordem") or 0

    postos = _inteiro_positivo(
        data.get("postos", base.get("postos")), "postos"
    )
    funcionarios = _inteiro_positivo(
        data.get("funcionarios", base.get("funcionarios")), "funcionarios"
    )
    horas = (
        _decimal(data["horas_mes"], "horas_mes")
        if "horas_mes" in data
        else base.get("horas_mes")
    )

    if tipo == "POSTO":
        if not postos:
            raise ParametroInvalido("'postos' é obrigatório e maior que zero para POSTO")
        # O integrado assume funcionários = postos quando não informado.
        campos["postos"] = postos
        campos["funcionarios"] = postos if funcionarios is None else funcionarios
        campos["horas_mes"] = None
    else:
        if not horas:
            raise ParametroInvalido("'horas_mes' é obrigatório e maior que zero para HORA")
        campos["horas_mes"] = horas
        campos["postos"] = None
        campos["funcionarios"] = None

    return campos


def _item_para_evento(item: dict, funcoes: list[dict]) -> str:
    nome = next(
        (f["nome"] for f in funcoes if f["funcao_id"] == item.get("funcao_id")),
        "sem nome",
    )
    if item.get("tipo_cobranca") == "POSTO":
        return f"{nome} ({item.get('postos')} posto(s))"
    return f"{nome} ({item.get('horas_mes')} h/mês)"


def criar_item(contrato_id, data, usuario=None, dia: date | None = None) -> dict:
    """Acrescenta uma função ao contrato. É o que corrige o valor do contrato."""
    identidade = _contrato_ou_404(contrato_id)
    campos = _validar_item(_corpo(data), parcial=False)
    item = contrato_repository.criar_item(identidade, campos)
    contrato_repository.criar_evento(identidade, _evento_de_sistema(
        "Função incluída: "
        + _item_para_evento(item, contrato_repository.listar_referencias()["funcoes"]),
        usuario, dia or date.today(),
    ))
    return {"data": _dict(item), "message": "Função incluída"}


def atualizar_item(contrato_id, item_id, data, usuario=None,
                   dia: date | None = None) -> dict:
    identidade = _contrato_ou_404(contrato_id)
    atual = contrato_repository.obter_item(identidade, _inteiro(item_id, "item_id"))
    if atual is None:
        raise RegistroNaoEncontrado()
    campos = _validar_item(_corpo(data), parcial=True, atual=atual)
    item = contrato_repository.atualizar_item(
        identidade, atual["item_id"], campos
    )
    if item is None:
        raise RegistroNaoEncontrado()
    funcoes = contrato_repository.listar_referencias()["funcoes"]
    contrato_repository.criar_evento(identidade, _evento_de_sistema(
        f"Função alterada: {_item_para_evento(atual, funcoes)} → "
        f"{_item_para_evento(item, funcoes)}.",
        usuario, dia or date.today(),
    ))
    return {"data": _dict(item), "message": "Função atualizada"}


def excluir_item(contrato_id, item_id, usuario=None, dia: date | None = None) -> None:
    identidade = _contrato_ou_404(contrato_id)
    antes = contrato_repository.excluir_item(
        identidade, _inteiro(item_id, "item_id")
    )
    if antes is None:
        raise RegistroNaoEncontrado()
    contrato_repository.criar_evento(identidade, _evento_de_sistema(
        "Função excluída: "
        + _item_para_evento(antes, contrato_repository.listar_referencias()["funcoes"]),
        usuario, dia or date.today(),
    ))


# --- contatos ---------------------------------------------------------------

CAMPOS_CONTATO = {"nome", "papel", "telefone", "email", "ativo"}


def _validar_contato(data: dict, parcial: bool) -> dict:
    _recusar_campos_desconhecidos(data, CAMPOS_CONTATO, "contato")
    campos: dict = {}
    if "nome" in data or not parcial:
        nome = _texto(data.get("nome"), "nome", 80)
        if not nome:
            raise ParametroInvalido("'nome' é obrigatório")
        campos["nome"] = nome
    if "papel" in data or not parcial:
        papel = str(data.get("papel") or "GESTOR").upper()
        if papel not in PAPEIS_CONTATO:
            raise ParametroInvalido(
                "'papel' deve ser um de: " + ", ".join(PAPEIS_CONTATO)
            )
        campos["papel"] = papel
    if "telefone" in data:
        campos["telefone"] = _texto(data["telefone"], "telefone", 40)
    if "email" in data:
        campos["email"] = _texto(data["email"], "email", 120)
    if "ativo" in data:
        campos["ativo"] = _booleano_campo(data["ativo"], "ativo")
    return campos


def criar_contato(contrato_id, data, usuario=None, dia: date | None = None) -> dict:
    """Cadastra gestor ou fiscal. Resolve o aviso mais comum da base."""
    identidade = _contrato_ou_404(contrato_id)
    campos = _validar_contato(_corpo(data), parcial=False)
    contato = contrato_repository.criar_contato(identidade, campos)
    contrato_repository.criar_evento(identidade, _evento_de_sistema(
        f"{contato['papel'].capitalize()} cadastrado: {contato['nome']}.",
        usuario, dia or date.today(),
    ))
    return {"data": _dict(contato), "message": "Contato cadastrado"}


def atualizar_contato(contrato_id, contato_id, data, usuario=None,
                      dia: date | None = None) -> dict:
    identidade = _contrato_ou_404(contrato_id)
    campos = _validar_contato(_corpo(data), parcial=True)
    if not campos:
        raise ParametroInvalido("Nenhum campo para alterar")
    contato = contrato_repository.atualizar_contato(
        identidade, _inteiro(contato_id, "contato_id"), campos
    )
    if contato is None:
        raise RegistroNaoEncontrado()
    return {"data": _dict(contato), "message": "Contato atualizado"}


# --- repactuações -----------------------------------------------------------

CAMPOS_REPACTUACAO = {"ano_cct", "status", "data_protocolo", "observacao"}


def _validar_repactuacao(data: dict, parcial: bool) -> dict:
    _recusar_campos_desconhecidos(data, CAMPOS_REPACTUACAO, "repactuação")
    campos: dict = {}
    if "ano_cct" in data or not parcial:
        ano = _inteiro_positivo(data.get("ano_cct"), "ano_cct", minimo=1900)
        if ano is None or ano > 2200:
            raise ParametroInvalido("'ano_cct' deve ser um ano entre 1900 e 2200")
        campos["ano_cct"] = ano
    if "status" in data or not parcial:
        status = str(data.get("status") or "").upper()
        if status not in STATUS_REPACTUACAO:
            raise ParametroInvalido(
                "'status' deve ser um de: " + ", ".join(STATUS_REPACTUACAO)
            )
        campos["status"] = status
    if "data_protocolo" in data:
        campos["data_protocolo"] = _data(data["data_protocolo"], "data_protocolo")
    if "observacao" in data:
        valor = data["observacao"]
        if valor is not None and not isinstance(valor, str):
            raise ParametroInvalido("'observacao' deve ser texto")
        campos["observacao"] = (valor or "").strip() or None
    return campos


def criar_repactuacao(contrato_id, data, usuario=None,
                      dia: date | None = None) -> dict:
    """Registra a repactuação do ano. Resolve o aviso de CCT do ano corrente."""
    identidade = _contrato_ou_404(contrato_id)
    campos = _validar_repactuacao(_corpo(data), parcial=False)
    if contrato_repository.ano_de_cct_usado(identidade, campos["ano_cct"]):
        raise RepactuacaoDuplicada()
    try:
        repactuacao = contrato_repository.criar_repactuacao(identidade, campos)
    except IntegrityError as erro:
        # O UNIQUE do banco é a última palavra: duas requisições no mesmo ano
        # passam a checagem acima e uma delas chega aqui.
        raise RepactuacaoDuplicada() from erro
    contrato_repository.criar_evento(identidade, _evento_de_sistema(
        f"Repactuação {repactuacao['ano_cct']} registrada: "
        f"{repactuacao['status']}.",
        usuario, dia or date.today(),
    ))
    return {"data": _dict(repactuacao), "message": "Repactuação registrada"}


def atualizar_repactuacao(contrato_id, repactuacao_id, data, usuario=None,
                          dia: date | None = None) -> dict:
    identidade = _contrato_ou_404(contrato_id)
    numero = _inteiro(repactuacao_id, "repactuacao_id")
    campos = _validar_repactuacao(_corpo(data), parcial=True)
    if not campos:
        raise ParametroInvalido("Nenhum campo para alterar")
    if "ano_cct" in campos and contrato_repository.ano_de_cct_usado(
        identidade, campos["ano_cct"], repactuacao_id=numero
    ):
        raise RepactuacaoDuplicada()
    try:
        repactuacao = contrato_repository.atualizar_repactuacao(
            identidade, numero, campos
        )
    except IntegrityError as erro:
        raise RepactuacaoDuplicada() from erro
    if repactuacao is None:
        raise RegistroNaoEncontrado()
    return {"data": _dict(repactuacao), "message": "Repactuação atualizada"}


# --- eventos ----------------------------------------------------------------

CAMPOS_EVENTO = {
    "data", "tipo", "descricao", "contato", "proximo_passo", "data_retorno",
}


def criar_evento(contrato_id, data, usuario=None, dia: date | None = None) -> dict:
    """Lança um registro na linha do tempo do contrato."""
    identidade = _contrato_ou_404(contrato_id)
    corpo = _corpo(data)
    _recusar_campos_desconhecidos(corpo, CAMPOS_EVENTO, "evento")

    tipo = str(corpo.get("tipo") or "").upper()
    if tipo not in TIPOS_EVENTO:
        raise ParametroInvalido(
            "'tipo' deve ser um de: " + ", ".join(TIPOS_EVENTO)
        )
    descricao = corpo.get("descricao")
    if not isinstance(descricao, str) or not descricao.strip():
        raise ParametroInvalido("'descricao' é obrigatória")

    evento = contrato_repository.criar_evento(identidade, {
        "data": _data(corpo.get("data"), "data") or (dia or date.today()),
        "tipo": tipo,
        "descricao": descricao.strip(),
        "contato": _texto(corpo.get("contato"), "contato", 150),
        "proximo_passo": _texto(corpo.get("proximo_passo"), "proximo_passo", 300),
        "data_retorno": _data(corpo.get("data_retorno"), "data_retorno"),
        # Lançado por pessoa, não pelo sistema.
        "automatico": False,
        "registrado_por": usuario,
    })
    return {"data": _dict(evento), "message": "Evento registrado"}


# --- avisos conferidos ------------------------------------------------------

def conferir_aviso(contrato_id, data, usuario=None, dia: date | None = None) -> dict:
    """Dá um AVISO por conferido.

    O texto enviado tem de ser um AVISO que as regras produzem AGORA. Aceitar
    qualquer texto deixaria lixo na tabela e o aviso real continuaria na tela —
    e é assim que a identidade por texto funciona: mudando o dado, muda o
    texto, e o conferido deixa de casar.

    ERRO nunca se dá por conferido: afeta valor ou prazo e precisa de correção.
    """
    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_para_regras(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()

    corpo = _corpo(data)
    _recusar_campos_desconhecidos(corpo, {"texto"}, "aviso")
    texto = corpo.get("texto")
    if not isinstance(texto, str) or not texto.strip():
        raise ParametroInvalido("'texto' é obrigatório")
    texto = texto.strip()

    calculadas = regras.calcular(contrato, dia or date.today())
    if any(d.texto == texto and d.nivel == "ERRO" for d in calculadas):
        raise ErroNaoEhAviso()
    if not any(d.texto == texto and d.nivel == "AVISO" for d in calculadas):
        raise AvisoNaoCalculado()

    aviso = contrato_repository.conferir_aviso(identidade, texto, usuario)
    return {"data": _dict(aviso), "message": "Aviso dado por conferido"}


def desconferir_aviso(contrato_id, aviso_id) -> None:
    identidade = _contrato_ou_404(contrato_id)
    if not contrato_repository.desconferir_aviso(
        identidade, _inteiro(aviso_id, "aviso_id")
    ):
        raise RegistroNaoEncontrado()


def listar_avisos_conferidos(contrato_id) -> dict:
    identidade = _contrato_ou_404(contrato_id)
    avisos = contrato_repository.listar_avisos_conferidos(identidade)
    return {
        "data": [_dict(a) for a in avisos],
        "message": "Avisos conferidos" if avisos else "Nenhum aviso conferido",
    }


def conferir_nota(contrato_id, nota_id, data, usuario=None) -> dict:
    """Marca (ou desmarca) a nota da carga inicial como conferida."""
    identidade = _contrato_ou_404(contrato_id)
    corpo = _corpo(data)
    _recusar_campos_desconhecidos(corpo, {"conferida"}, "nota")
    if "conferida" not in corpo:
        raise ParametroInvalido("'conferida' é obrigatório")
    conferida = _booleano_campo(corpo["conferida"], "conferida")
    nota = contrato_repository.conferir_nota(
        identidade,
        _inteiro(nota_id, "nota_id"),
        conferida,
        # Desfazer a conferência apaga quem conferiu: o registro de autoria só
        # faz sentido enquanto a conferência vale. Quem decide é esta camada; o
        # repository só grava.
        usuario if conferida else None,
    )
    if nota is None:
        raise RegistroNaoEncontrado()
    return {
        "data": _dict(nota),
        "message": "Nota conferida" if conferida else "Conferência desfeita",
    }


# --- listas de referência ---------------------------------------------------

# Campos graváveis e seus limites, por lista.
REFERENCIA_CAMPOS = {
    "funcoes": {"nome": 100, "ativo": None},
    "complementos": {"nome": 60, "ativo": None},
    "jornadas": {"nome": 40, "ativo": None, "revezamento": None},
    "leis": {"codigo": 15, "nome": 60, "prazo_meses": None,
             "excepcional_meses": None},
    "sindicatos": {"nome": 40, "data_base": None},
}


def _tipo_de_referencia(tipo: str) -> str:
    if tipo not in REFERENCIA_CAMPOS:
        raise RegistroNaoEncontrado(
            "Lista de referência inexistente. Disponíveis: "
            + ", ".join(sorted(REFERENCIA_CAMPOS))
        )
    return tipo


def _validar_referencia(tipo: str, data: dict, parcial: bool) -> dict:
    definicao = REFERENCIA_CAMPOS[tipo]
    _recusar_campos_desconhecidos(data, set(definicao), f"referência {tipo}")
    campos: dict = {}

    for campo in ("nome", "codigo"):
        if campo not in definicao:
            continue
        if campo in data or not parcial:
            valor = _texto(data.get(campo), campo, definicao[campo])
            if not valor:
                raise ParametroInvalido(f"'{campo}' é obrigatório")
            # O integrado grava as listas de referência em MAIÚSCULAS, para a
            # mesma função não entrar duas vezes com grafias diferentes.
            campos[campo] = valor.upper()

    for campo in ("ativo", "revezamento"):
        if campo in definicao and campo in data:
            campos[campo] = _booleano_campo(data[campo], campo)

    if "prazo_meses" in definicao and "prazo_meses" in data:
        campos["prazo_meses"] = _inteiro_positivo(
            data["prazo_meses"], "prazo_meses", minimo=1
        )
    if "excepcional_meses" in definicao and "excepcional_meses" in data:
        campos["excepcional_meses"] = (
            _inteiro_positivo(data["excepcional_meses"], "excepcional_meses") or 0
        )
    if "data_base" in definicao and "data_base" in data:
        mes = data["data_base"]
        if mes in (None, ""):
            campos["data_base"] = None
        else:
            mes = _inteiro_positivo(mes, "data_base", minimo=1)
            if mes > 12:
                raise ParametroInvalido("'data_base' deve ser um mês de 1 a 12")
            campos["data_base"] = mes
    return campos


def listar_referencias() -> dict:
    """As listas que alimentam os itens e o regime do contrato."""
    dados = contrato_repository.listar_referencias()
    return {
        "data": {tipo: [_dict(linha) for linha in linhas]
                 for tipo, linhas in dados.items()},
        "message": "Listas de referência",
    }


def criar_referencia(tipo, data) -> dict:
    tipo = _tipo_de_referencia(str(tipo))
    campos = _validar_referencia(tipo, _corpo(data), parcial=False)
    chave = "codigo" if "codigo" in campos else "nome"
    if contrato_repository.referencia_duplicada(tipo, chave, campos[chave]):
        raise ReferenciaDuplicada()
    try:
        registro = contrato_repository.criar_referencia(tipo, campos)
    except IntegrityError as erro:
        raise ReferenciaDuplicada() from erro
    return {"data": _dict(registro), "message": "Registro criado"}


def atualizar_referencia(tipo, registro_id, data) -> dict:
    tipo = _tipo_de_referencia(str(tipo))
    numero = _inteiro(registro_id, "id")
    campos = _validar_referencia(tipo, _corpo(data), parcial=True)
    if not campos:
        raise ParametroInvalido("Nenhum campo para alterar")
    for chave in ("codigo", "nome"):
        if chave in campos and contrato_repository.referencia_duplicada(
            tipo, chave, campos[chave], registro_id=numero
        ):
            raise ReferenciaDuplicada()
    try:
        registro = contrato_repository.atualizar_referencia(tipo, numero, campos)
    except IntegrityError as erro:
        raise ReferenciaDuplicada() from erro
    if registro is None:
        raise RegistroNaoEncontrado()
    return {"data": _dict(registro), "message": "Registro atualizado"}


# --- termos aditivos --------------------------------------------------------

CAMPOS_TERMO = {
    "tipo", "objeto", "sequencia", "numero", "data_assinatura",
    "vigencia_inicio", "vigencia_fim", "valor_mensal", "valor_anual",
    "percentual_reajuste", "justificativa", "observacao", "assinado",
}


def _validar_termo(data: dict, parcial: bool, atual: dict | None = None) -> dict:
    """Valida o termo. Tradução de `TermoForm.clean()` do sistema de origem.

    O período é OPCIONAL e só é exigido quando o objeto prorroga — é a regra de
    lá ("Prorrogação: informe o início e o término do novo período"). Termo de
    repactuação, acréscimo ou supressão não mexe na vigência e vai sem período.
    """
    _recusar_campos_desconhecidos(data, CAMPOS_TERMO, "termo")
    base = atual or {}
    campos: dict = {}

    if "tipo" in data or not parcial:
        tipo = str(data.get("tipo") or "").upper()
        if tipo not in TIPOS_TERMO:
            raise ParametroInvalido(
                "'tipo' deve ser um de: " + ", ".join(TIPOS_TERMO)
            )
        campos["tipo"] = tipo
    if "objeto" in data or not parcial:
        objeto = str(data.get("objeto") or "").upper()
        if objeto not in OBJETOS_TERMO:
            raise ParametroInvalido(
                "'objeto' deve ser um de: " + ", ".join(OBJETOS_TERMO)
            )
        campos["objeto"] = objeto

    if "numero" in data:
        campos["numero"] = _texto(data["numero"], "numero", 30)
    if "data_assinatura" in data:
        campos["data_assinatura"] = _data(
            data["data_assinatura"], "data_assinatura"
        )
    for campo in ("valor_mensal", "valor_anual", "percentual_reajuste"):
        if campo in data:
            campos[campo] = _decimal(data[campo], campo)
    for campo in ("justificativa", "observacao"):
        if campo in data:
            valor = data[campo]
            if valor is not None and not isinstance(valor, str):
                raise ParametroInvalido(f"'{campo}' deve ser texto")
            campos[campo] = (valor or "").strip() or None
    if "assinado" in data:
        campos["assinado"] = _booleano_campo(data["assinado"], "assinado")

    # Período: os dois, ou nenhum. Meio período não diz nada, e o banco tem
    # CHECK para isso (migration 009).
    if "vigencia_inicio" in data or "vigencia_fim" in data:
        inicio = (
            _data(data["vigencia_inicio"], "vigencia_inicio")
            if "vigencia_inicio" in data
            else base.get("vigencia_inicio")
        )
        fim = (
            _data(data["vigencia_fim"], "vigencia_fim")
            if "vigencia_fim" in data
            else base.get("vigencia_fim")
        )
        if (inicio is None) != (fim is None):
            raise ParametroInvalido(
                "informe 'vigencia_inicio' e 'vigencia_fim' juntos, ou nenhum"
            )
        if inicio and fim and fim < inicio:
            raise ParametroInvalido(
                "'vigencia_fim' não pode ser anterior a 'vigencia_inicio'"
            )
        campos["vigencia_inicio"] = inicio
        campos["vigencia_fim"] = fim

    objeto_final = campos.get("objeto", base.get("objeto"))
    fim_final = campos.get("vigencia_fim", base.get("vigencia_fim"))
    if objeto_final in OBJETOS_QUE_PRORROGAM and fim_final is None:
        raise ParametroInvalido(
            "Prorrogação exige 'vigencia_inicio' e 'vigencia_fim': são o novo "
            "período de vigência do contrato."
        )

    return campos


def _conflito_de_termo(erro: IntegrityError):
    """Traduz a restrição violada do banco no erro de domínio correspondente.

    O nome da restrição vem na mensagem do PostgreSQL e é o que distingue
    sobreposição de período de sequência repetida — as duas chegam aqui como
    IntegrityError.
    """
    texto = str(getattr(erro, "orig", erro))
    if "excl_termo_periodo" in texto:
        return PeriodoSobreposto()
    if "uq_termo_contrato_sequencia" in texto:
        return SequenciaDuplicada()
    return None


def _efeitos_do_termo(contrato, campos: dict, dia: date,
                      usuario: str | None) -> tuple[date | None, list[dict]]:
    """(limite de vigência a gravar, eventos) do termo sendo gravado.

    **O período vigente se move sozinho.** Diferente do sistema de origem, que
    copia as datas do termo para colunas do contrato, aqui a vigência atual é
    DERIVADA do termo com maior `vigencia_fim`
    (`regras.periodo_atual`/`vw_contratos_vigencia`). Gravar o termo já é o
    efeito — não há o que copiar, e por isso não há como as duas versões
    discordarem.

    O que ainda precisa de escrita é o **limite de vigência** da prorrogação
    excepcional: ela autoriza passar do teto da lei, então o teto gravado
    acompanha. Só alarga, nunca encurta.
    """
    objeto = campos.get("objeto")
    fim = campos.get("vigencia_fim")
    inicio = campos.get("vigencia_inicio")

    partes = [f"Termo registrado: {campos.get('tipo', 'ADITIVO')} — {objeto}."]
    limite_novo = None

    if objeto in OBJETOS_QUE_PRORROGAM and fim is not None:
        partes.append(
            f" Vigência passa a {_rotulo_valor(inicio)} – {_rotulo_valor(fim)}."
        )
        if objeto == "PRORROGACAO_EXCEPCIONAL" and (
            contrato.limite_vigencia is None or fim > contrato.limite_vigencia
        ):
            limite_novo = fim
            partes.append(f" Limite de vigência passa a {_rotulo_valor(fim)}.")

    evento = _evento_de_sistema("".join(partes), usuario, dia)
    # O tipo distingue, na linha do tempo, o que veio de um termo do que veio
    # de uma edição de campo.
    evento["tipo"] = "TERMO"
    return limite_novo, [evento]


def criar_termo(contrato_id, data, usuario=None, dia: date | None = None) -> dict:
    """Registra um termo. Prorrogação move a vigência do contrato.

    Ver `_efeitos_do_termo` para o que acontece ao gravar.
    """
    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_para_regras(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()

    dia = dia or date.today()
    corpo = _corpo(data)
    campos = _validar_termo(corpo, parcial=False)

    if "sequencia" in corpo and corpo["sequencia"] is not None:
        sequencia = _inteiro_positivo(corpo["sequencia"], "sequencia", minimo=1)
        if sequencia is None:
            raise ParametroInvalido("'sequencia' deve ser maior que zero")
        if contrato_repository.sequencia_usada(identidade, sequencia):
            raise SequenciaDuplicada()
    else:
        sequencia = contrato_repository.proxima_sequencia(identidade)
    campos["sequencia"] = sequencia

    limite_novo, eventos = _efeitos_do_termo(contrato, campos, dia, usuario)
    try:
        termo = contrato_repository.gravar_termo(
            identidade, campos, None, limite_novo, eventos
        )
    except IntegrityError as erro:
        conflito = _conflito_de_termo(erro)
        if conflito is None:
            raise
        raise conflito from erro
    return {"data": _dict(termo), "message": "Termo registrado"}


def atualizar_termo(contrato_id, termo_id, data, usuario=None,
                    dia: date | None = None) -> dict:
    """Edita um termo. Mexer no período move a vigência do contrato."""
    identidade = normalizar_id(contrato_id)
    contrato = contrato_repository.obter_para_regras(identidade)
    if contrato is None:
        raise ContratoNaoEncontrado()

    numero = _inteiro(termo_id, "termo_id")
    atual = contrato_repository.obter_termo(identidade, numero)
    if atual is None:
        raise RegistroNaoEncontrado()

    dia = dia or date.today()
    corpo = _corpo(data)
    campos = _validar_termo(corpo, parcial=True, atual=atual)
    if "sequencia" in corpo and corpo["sequencia"] is not None:
        sequencia = _inteiro_positivo(corpo["sequencia"], "sequencia", minimo=1)
        if contrato_repository.sequencia_usada(
            identidade, sequencia, termo_id=numero
        ):
            raise SequenciaDuplicada()
        campos["sequencia"] = sequencia
    if not campos:
        raise ParametroInvalido("Nenhum campo para alterar")

    # Os efeitos olham o termo COMO VAI FICAR, não só o que foi enviado.
    limite_novo, eventos = _efeitos_do_termo(
        contrato, {**atual, **campos}, dia, usuario
    )
    try:
        termo = contrato_repository.gravar_termo(
            identidade, campos, numero, limite_novo, eventos
        )
    except IntegrityError as erro:
        conflito = _conflito_de_termo(erro)
        if conflito is None:
            raise
        raise conflito from erro
    if termo is None:
        raise RegistroNaoEncontrado()
    return {"data": _dict(termo), "message": "Termo atualizado"}
