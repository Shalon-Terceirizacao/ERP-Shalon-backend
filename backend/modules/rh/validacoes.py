"""Validação de filtros HTTP de contra-cheque, sem acesso ao banco."""

from typing import TypedDict

from werkzeug.datastructures import MultiDict

from modules.rh.exceptions import ParametroInvalido


class FiltrosContraCheque(TypedDict):
    colaborador_id: int | None
    mes: int | None
    ano: int | None
    limit: int
    offset: int


def _inteiro_opcional(
    parametros: MultiDict[str, str],
    nome: str, minimo: int, maximo: int, alias: str | None = None,
) -> int | None:
    nomes = (nome, alias) if alias else (nome,)
    valores = []
    for campo in nomes:
        if campo is None or campo not in parametros:
            continue
        if len(parametros.getlist(campo)) != 1:
            raise ParametroInvalido(f"Parâmetro repetido: {campo}")
        texto = parametros.get(campo, "")
        if not isinstance(texto, str) or not texto.isascii() or not texto.isdecimal() or len(texto) > 10:
            raise ParametroInvalido(f"{campo} deve ser um inteiro entre {minimo} e {maximo}")
        valor = int(texto)
        if not minimo <= valor <= maximo:
            raise ParametroInvalido(f"{campo} deve estar entre {minimo} e {maximo}")
        valores.append(valor)
    if len(set(valores)) > 1:
        raise ParametroInvalido(f"Valores conflitantes para {nome} e {alias}")
    return valores[0] if valores else None


def validar_parametros_contracheque(parametros: MultiDict[str, str]) -> FiltrosContraCheque:
    """Normaliza filtros opcionais; levanta ParametroInvalido com descrição do erro.

    Competência é recebida como mes/ano, com aliases vigencia_mes/vigencia_ano.
    Parâmetro ausente significa ausência de filtro; valor vazio é inválido.
    """
    permitidos = {"colaborador_id", "mes", "ano", "vigencia_mes", "vigencia_ano", "page", "per_page", "limit", "offset"}
    if set(parametros) - permitidos:
        raise ParametroInvalido("Parâmetro de consulta não reconhecido; use colaborador_id, mes, ano, limit/offset ou page/per_page")
    legado = "page" in parametros or "per_page" in parametros
    if legado and ("limit" in parametros or "offset" in parametros):
        raise ParametroInvalido("Use limit/offset ou page/per_page, sem misturar os formatos")
    if legado:
        page = _inteiro_opcional(parametros, "page", 1, 2147483647) or 1
        limit = _inteiro_opcional(parametros, "per_page", 1, 100) or 20
        offset = (page - 1) * limit
        if offset > 2147483647:
            raise ParametroInvalido("page/per_page excedem o offset máximo de 2147483647")
    else:
        limit = _inteiro_opcional(parametros, "limit", 1, 100) or 50
        offset = _inteiro_opcional(parametros, "offset", 0, 2147483647) or 0
    return {
        "colaborador_id": _inteiro_opcional(parametros, "colaborador_id", 1, 2147483647),
        "mes": _inteiro_opcional(parametros, "mes", 1, 12, "vigencia_mes"),
        "ano": _inteiro_opcional(parametros, "ano", 1900, 2100, "vigencia_ano"),
        "limit": limit,
        "offset": offset,
    }
