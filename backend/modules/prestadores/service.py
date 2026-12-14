"""Regras de negócio de prestadores de serviço.

A rota recebe a requisição e delega; aqui ficam a validação da entrada, a
normalização (CPF sem máscara, texto sem espaços nas bordas), a checagem de
duplicidade e a serialização da resposta.

Os limites de texto espelham as colunas da tabela `prestador_servico`: validar
antes de gravar evita que o PostgreSQL rejeite o INSERT com erro genérico.
"""

from datetime import date, datetime
from uuid import UUID

from core import validadores
from modules.prestadores import repository as prestador_repository
from modules.prestadores.exceptions import (
    DadosInvalidos,
    ParametroInvalido,
    PrestadorDuplicado,
    PrestadorNaoEncontrado,
)

# Tamanho máximo de cada coluna textual (varchar) da tabela.
LIMITES_TEXTO = {
    "nome_prestador": 100,
    "telefone": 30,
    "endereco": 255,
    "chave_pix": 100,
    "nome_banco": 50,
    "conta_bancaria": 30,
}

# Campos que o cliente da API pode gravar. `prestador_id` e `criado_em` são
# definidos pelo banco e aceitos no corpo apenas para serem ignorados, de modo
# que um PATCH possa reenviar o objeto devolvido pelo GET de detalhe.
CAMPOS_EDITAVEIS = (
    "nome_prestador",
    "cpf",
    "telefone",
    "endereco",
    "chave_pix",
    "nome_banco",
    "conta_bancaria",
    "ativo",
)
CAMPOS_IGNORADOS = frozenset({"prestador_id", "criado_em"})

# Caracteres aceitos em telefone, antes de contar os dígitos.
_SEPARADORES_TELEFONE = " ()-.+/"


def _texto(valor, campo: str, erro=DadosInvalidos) -> str | None:
    """Normaliza um campo textual opcional: None, ou string dentro do limite."""
    limite = LIMITES_TEXTO[campo]
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise erro(f"'{campo}' deve ser texto")
    valor = valor.strip()
    if not valor:
        return None
    if len(valor) > limite:
        raise erro(f"'{campo}' excede {limite} caracteres")
    return valor


def _booleano(valor, campo: str, erro=DadosInvalidos) -> bool:
    """Aceita booleano JSON e as formas textuais equivalentes."""
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, str):
        texto = valor.strip().lower()
        if texto in {"true", "1", "sim"}:
            return True
        if texto in {"false", "0", "nao", "não"}:
            return False
    raise erro(f"'{campo}' deve ser true ou false")


def normalizar_cpf(cpf, erro=DadosInvalidos) -> str:
    """Aceita CPF com ou sem máscara e devolve os 11 dígitos validados.

    A coluna aceita apenas `^[0-9]{11}$` (CHECK `chk_cpf_prestador`), por isso a
    máscara é removida antes de gravar. A validação (incluindo os dígitos
    verificadores) está em `core.validadores`; aqui só traduzimos o ValueError
    para o erro de domínio deste módulo.
    """
    try:
        return validadores.normalizar_cpf(cpf)
    except ValueError as error:
        raise erro("'cpf' inválido") from error


def _telefone(valor) -> str | None:
    """Valida o telefone sem impor formato: só confere dígitos e caracteres."""
    texto = _texto(valor, "telefone")
    if texto is None:
        return None
    if any(c not in "0123456789" + _SEPARADORES_TELEFONE for c in texto):
        raise DadosInvalidos("'telefone' contém caracteres inválidos")
    digitos = sum(c.isdecimal() for c in texto)
    if not 8 <= digitos <= 15:
        raise DadosInvalidos("'telefone' deve ter entre 8 e 15 dígitos")
    return texto


def normalizar_id(prestador_id) -> UUID:
    """Converte o identificador recebido na URL em UUID."""
    if isinstance(prestador_id, UUID):
        return prestador_id
    try:
        return UUID(str(prestador_id))
    except (AttributeError, TypeError, ValueError) as error:
        raise ParametroInvalido("prestador_id deve ser um UUID") from error


def _serializar(valor):
    if isinstance(valor, (date, datetime)):
        return valor.isoformat()
    if isinstance(valor, UUID):
        return str(valor)
    return valor


def _detalhe(prestador) -> dict:
    """Serializa todas as colunas do registro, inclusive dados de pagamento."""
    return {
        coluna.name: _serializar(getattr(prestador, coluna.key))
        for coluna in prestador.__table__.columns
    }


# --- validação do corpo -----------------------------------------------------

def _validar_campos(payload, parcial: bool) -> dict:
    """Valida os campos editáveis presentes no corpo e devolve os valores.

    Com `parcial=False` (criação e PUT) o resultado contém todos os campos
    editáveis: os ausentes viram None e `ativo` ausente vira True, porque a
    semântica é de substituição completa do recurso.
    """
    if not isinstance(payload, dict):
        raise DadosInvalidos("Corpo da requisição deve ser um objeto JSON")

    desconhecidos = set(payload) - set(CAMPOS_EDITAVEIS) - CAMPOS_IGNORADOS
    if desconhecidos:
        raise DadosInvalidos(
            "Campo não editável ou inexistente: " + ", ".join(sorted(desconhecidos))
        )

    informados = [campo for campo in CAMPOS_EDITAVEIS if campo in payload]
    if parcial and not informados:
        raise DadosInvalidos(
            "Informe ao menos um campo para alterar: " + ", ".join(CAMPOS_EDITAVEIS)
        )

    dados: dict = {}
    for campo in CAMPOS_EDITAVEIS:
        if parcial and campo not in payload:
            continue
        valor = payload.get(campo)
        if campo == "cpf":
            dados[campo] = None if valor in (None, "") else normalizar_cpf(valor)
        elif campo == "telefone":
            dados[campo] = _telefone(valor)
        elif campo == "ativo":
            # A coluna é NOT NULL: ausência só tem significado de default na
            # substituição completa. Num PATCH, `null` explícito é erro.
            if valor is None:
                if parcial:
                    raise DadosInvalidos("'ativo' deve ser true ou false")
                dados[campo] = True
            else:
                dados[campo] = _booleano(valor, "ativo")
        elif campo == "nome_prestador":
            nome = _texto(valor, "nome_prestador")
            if nome is None:
                raise DadosInvalidos("Campo obrigatório: nome_prestador")
            dados[campo] = nome
        else:
            dados[campo] = _texto(valor, campo)
    return dados


# --- validação da query string ---------------------------------------------

def _inteiro(args, nome: str, padrao: int, minimo: int, maximo: int) -> int:
    texto = args.get(nome)
    if texto is None or texto == "":
        return padrao
    if not isinstance(texto, str) or not texto.isascii() or not texto.isdecimal() or len(texto) > 10:
        raise ParametroInvalido(f"{nome} deve ser um inteiro entre {minimo} e {maximo}")
    valor = int(texto)
    if not minimo <= valor <= maximo:
        raise ParametroInvalido(f"{nome} deve estar entre {minimo} e {maximo}")
    return valor


def validar_filtros(args) -> dict:
    """Lê e valida page, per_page, nome, cpf e ativo da query string."""
    permitidos = {"page", "per_page", "nome", "cpf", "ativo"}
    desconhecidos = set(args) - permitidos
    if desconhecidos:
        raise ParametroInvalido(
            "Parâmetro de consulta não reconhecido; use "
            + ", ".join(sorted(permitidos))
        )
    repetidos = [p for p in permitidos if len(args.getlist(p)) > 1]
    if repetidos:
        raise ParametroInvalido("Parâmetro repetido na consulta: " + ", ".join(repetidos))

    page = _inteiro(args, "page", 1, 1, 2147483647)
    per_page = _inteiro(args, "per_page", 20, 1, 100)
    nome = (args.get("nome") or "").strip() or None
    if nome is not None and len(nome) > LIMITES_TEXTO["nome_prestador"]:
        raise ParametroInvalido(
            f"nome excede {LIMITES_TEXTO['nome_prestador']} caracteres"
        )
    cpf = args.get("cpf")
    ativo = args.get("ativo")
    return {
        "page": page,
        "per_page": per_page,
        "nome": nome,
        "cpf": None if cpf in (None, "") else normalizar_cpf(cpf, ParametroInvalido),
        "ativo": None if ativo in (None, "") else _booleano(ativo, "ativo", ParametroInvalido),
    }


# --- operações --------------------------------------------------------------

def criar_prestador(payload) -> dict:
    """Cadastra um prestador de serviço."""
    dados = _validar_campos(payload, parcial=False)
    if dados["cpf"] and prestador_repository.cpf_em_uso(dados["cpf"]):
        raise PrestadorDuplicado()
    prestador = prestador_repository.criar(dados)
    return {
        "success": True,
        "data": _detalhe(prestador),
        "message": "Prestador de serviço criado com sucesso",
    }


def listar_prestadores(filtros: dict) -> dict:
    """Lista paginada com os campos de exibição, sem dados de pagamento."""
    page, per_page = filtros["page"], filtros["per_page"]
    registros, total = prestador_repository.listar(
        limit=per_page,
        offset=(page - 1) * per_page,
        nome=filtros["nome"],
        cpf=filtros["cpf"],
        ativo=filtros["ativo"],
    )
    data = [
        {
            "prestador_id": str(p.prestador_id),
            "nome_prestador": p.nome_prestador,
            "cpf": p.cpf,
            "telefone": p.telefone,
            "ativo": p.ativo,
            "criado_em": _serializar(p.criado_em),
        }
        for p in registros
    ]
    return {
        "success": True,
        "data": data,
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "pages": (total + per_page - 1) // per_page if per_page else 0,
        },
        "message": "Registros encontrados" if data else "Nenhum prestador encontrado",
    }


def obter_prestador(prestador_id) -> dict:
    """Detalhe completo, usado também para preencher a tela de edição."""
    identificador = normalizar_id(prestador_id)
    prestador = prestador_repository.obter_por_id(identificador)
    if prestador is None:
        raise PrestadorNaoEncontrado()
    return {
        "success": True,
        "data": _detalhe(prestador),
        "message": "Prestador de serviço encontrado",
    }


def atualizar_prestador(prestador_id, payload, parcial: bool = True) -> dict:
    """Edita um prestador. `parcial=False` substitui todos os campos editáveis."""
    identificador = normalizar_id(prestador_id)
    dados = _validar_campos(payload, parcial=parcial)
    if dados.get("cpf") and prestador_repository.cpf_em_uso(dados["cpf"], identificador):
        raise PrestadorDuplicado()
    prestador = prestador_repository.atualizar(identificador, dados)
    if prestador is None:
        raise PrestadorNaoEncontrado()
    return {
        "success": True,
        "data": _detalhe(prestador),
        "message": "Prestador de serviço atualizado com sucesso",
    }
