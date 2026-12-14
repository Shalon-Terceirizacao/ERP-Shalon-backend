from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from modules.colaboradores import repository as colaborador_repository
from modules.colaboradores.exceptions import (
    ColaboradorNaoEncontrado,
    ContaSemVinculo,
    ParametroInvalido,
)


def normalizar_cpf(cpf: str | None) -> str:
    """Aceita CPF com ou sem máscara e retorna os 11 dígitos validados."""
    if not isinstance(cpf, str) or not cpf.strip():
        raise ParametroInvalido("Parâmetro obrigatório: cpf")
    texto = cpf.strip()
    if len(texto) > 14 or any(c not in "0123456789.-" for c in texto):
        raise ParametroInvalido("CPF inválido")
    digitos = texto.replace(".", "").replace("-", "")
    if len(digitos) != 11 or len(set(digitos)) == 1:
        raise ParametroInvalido("CPF inválido")
    for tamanho in (9, 10):
        soma = sum(int(d) * (tamanho + 1 - i) for i, d in enumerate(digitos[:tamanho]))
        verificador = (soma * 10) % 11 % 10
        if verificador != int(digitos[tamanho]):
            raise ParametroInvalido("CPF inválido")
    return digitos


def _serializar(valor):
    if isinstance(valor, (date, datetime)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        # String preserva a precisão de numeric(12, 2).
        return str(valor)
    return valor


def contar_colaboradores() -> dict:
    total = colaborador_repository.contar_colaboradores()
    return {
        "success": True,
        "data": {"total": total},
        "message": "Total de colaboradores obtido com sucesso",
    }


def _detalhe_completo(colaborador) -> dict:
    """Serializa todas as colunas do registro (usado em busca por CPF e por id)."""
    return {
        coluna.name: _serializar(getattr(colaborador, coluna.key))
        for coluna in colaborador.__table__.columns
    }


def _calcular_idade(nascimento: date | None, hoje: date) -> int | None:
    if nascimento is None:
        return None
    return hoje.year - nascimento.year - (
        (hoje.month, hoje.day) < (nascimento.month, nascimento.day)
    )


# A tabela `colaboradores` não possui coluna booleana de atividade: o vínculo é
# derivado da data de demissão e da coluna textual `situacao`.
_SITUACOES_INATIVAS = frozenset({"inativo", "desligado", "demitido", "rescindido"})


def _esta_ativo(situacao: str | None, data_demissao: date | None) -> bool:
    """Colaborador ativo: sem data de demissão e sem situação de desligamento."""
    if data_demissao is not None:
        return False
    return (situacao or "").strip().lower() not in _SITUACOES_INATIVAS


def buscar_por_cpf(cpf: str | None) -> dict:
    digitos = normalizar_cpf(cpf)
    mascarado = f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}"
    colaborador = colaborador_repository.obter_por_cpf([digitos, mascarado])
    if colaborador is None:
        raise ColaboradorNaoEncontrado()
    return {"success": True, "data": _detalhe_completo(colaborador), "message": "Colaborador encontrado"}


def obter_por_id(colaborador_id: int) -> dict:
    """Detalhe completo de um colaborador (destino do 'ver mais')."""
    colaborador = colaborador_repository.obter_por_id(colaborador_id)
    if colaborador is None:
        raise ColaboradorNaoEncontrado()
    return {"success": True, "data": _detalhe_completo(colaborador), "message": "Colaborador encontrado"}


# Mesmo limite da coluna `departamento` no banco.
DEPARTAMENTO_MAX = 100


def validar_departamento(valor) -> str | None:
    """Normaliza o filtro de departamento: None, ou texto dentro do limite."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ParametroInvalido("departamento deve ser texto")
    valor = valor.strip()
    if not valor:
        return None
    if len(valor) > DEPARTAMENTO_MAX:
        raise ParametroInvalido(
            f"departamento excede {DEPARTAMENTO_MAX} caracteres"
        )
    return valor


def listar_departamentos() -> dict:
    """Departamentos existentes e quantos colaboradores em cada um."""
    registros = colaborador_repository.listar_departamentos()
    data = [{"departamento": nome, "total": total} for nome, total in registros]
    return {
        "success": True,
        "data": data,
        "message": "Registros encontrados" if data else "Nenhum departamento encontrado",
    }


def _validar_paginacao(args) -> tuple[int, int]:
    """Lê page/per_page da query string (page>=1, 1<=per_page<=100)."""
    def inteiro(nome, padrao, minimo, maximo):
        texto = args.get(nome)
        if texto is None or texto == "":
            return padrao
        if not texto.isascii() or not texto.isdecimal() or len(texto) > 10:
            raise ParametroInvalido(f"{nome} deve ser um inteiro entre {minimo} e {maximo}")
        valor = int(texto)
        if not minimo <= valor <= maximo:
            raise ParametroInvalido(f"{nome} deve estar entre {minimo} e {maximo}")
        return valor
    return inteiro("page", 1, 1, 2147483647), inteiro("per_page", 20, 1, 100)


def listar_colaboradores(
    page: int,
    per_page: int,
    nome: str | None = None,
    departamento: str | None = None,
) -> dict:
    """Lista paginada com os campos de exibição e a idade calculada."""
    offset = (page - 1) * per_page
    registros, total = colaborador_repository.listar_colaboradores(
        per_page, offset, nome, departamento
    )
    hoje = date.today()
    data = [
        {
            "colaborador_id": c.colaborador_id,
            "nome": c.nome,
            "cpf": c.cpf,
            "telefone": c.telefone,
            "idade": _calcular_idade(c.data_nascimento, hoje),
            "departamento": c.departamento,
            "centro_de_custo": c.centro_de_custo,
            "tipo_contrato": c.tipo_contrato,
            "cargo": c.cargo,
            "data_admissao": _serializar(c.data_admissao),
            "data_demissao": _serializar(c.data_demissao),
            "situacao": c.situacao,
            "ativo": _esta_ativo(c.situacao, c.data_demissao),
        }
        for c in registros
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
        "message": "Registros encontrados" if data else "Nenhum colaborador encontrado",
    }


# --- Perfil do próprio colaborador (app mobile) -----------------------------

# Campos devolvidos por GET /colaboradores/me, agrupados como a tela do app.
# Fora da lista, de propósito: salario_base, beneficios, banco, agencia, conta,
# tipo_conta, pix_chave, observacoes, cargo_id, data_ultima_avaliacao,
# data_exame_medico, validade_cnh e os campos de auditoria.
CAMPOS_PERFIL = (
    "nome", "cpf", "rg", "data_nascimento", "sexo", "estado_civil", "nacionalidade",
    "email", "telefone",
    "cep", "logradouro", "numero", "complemento", "bairro", "cidade", "estado",
    "cargo", "departamento", "centro_de_custo", "tipo_contrato",
    "carga_horaria_semanal",
    "data_admissao", "data_demissao", "situacao",
    "contato_emergencia_nome", "contato_emergencia_telefone",
    "contato_emergencia_parentesco",
)


def obter_perfil_proprio(conta_id: str) -> dict:
    """Dados pessoais do colaborador dono da conta autenticada.

    A identidade vem do token (conta_id) e é resolvida pelo vínculo em
    `conta_colaborador`; o cliente não informa colaborador_id, então não há
    como consultar o perfil de outra pessoa alterando um parâmetro.
    """
    try:
        identidade = UUID(str(conta_id))
    except (ValueError, TypeError, AttributeError) as error:
        # `sub` do token fora do formato de conta_id: trata como sem vínculo,
        # sem revelar o motivo (mesma postura de modules/rh/service.py).
        raise ContaSemVinculo() from error

    colaborador_id = colaborador_repository.obter_colaborador_da_conta(identidade)
    if colaborador_id is None:
        raise ContaSemVinculo()

    colaborador = colaborador_repository.obter_perfil(colaborador_id)
    if colaborador is None:
        # Vínculo apontando para colaborador removido: a FK tem ON DELETE
        # CASCADE, então isso indica inconsistência, não entrada do usuário.
        raise ColaboradorNaoEncontrado()

    perfil = {"colaborador_id": colaborador_id}
    perfil.update({
        campo: _serializar(getattr(colaborador, campo)) for campo in CAMPOS_PERFIL
    })
    perfil["idade"] = _calcular_idade(colaborador.data_nascimento, date.today())
    perfil["ativo"] = _esta_ativo(colaborador.situacao, colaborador.data_demissao)
    return {
        "success": True,
        "data": perfil,
        "message": "Perfil do colaborador",
    }
