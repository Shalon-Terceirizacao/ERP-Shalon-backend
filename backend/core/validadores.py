"""Validadores de formato reutilizáveis, sem dependência de Flask ou do banco.

Levantam `ValueError`: quem chama traduz para o erro de domínio do seu módulo,
com o `code`/status HTTP que aquele módulo já usa.

`modules/colaboradores/service.py` mantém a própria cópia de `normalizar_cpf`
por ser código anterior e coberto por testes; consolidar as duas é uma
limpeza pendente, registrada no README.
"""


def normalizar_cpf(cpf) -> str:
    """Aceita CPF com ou sem máscara e devolve os 11 dígitos validados.

    Confere os dígitos verificadores: formato correto não basta, porque
    `11111111111` passaria em qualquer checagem só de formato.
    """
    if not isinstance(cpf, str) or not cpf.strip():
        raise ValueError("CPF inválido")
    texto = cpf.strip()
    if len(texto) > 14 or any(c not in "0123456789.-" for c in texto):
        raise ValueError("CPF inválido")
    digitos = texto.replace(".", "").replace("-", "")
    if len(digitos) != 11 or len(set(digitos)) == 1:
        raise ValueError("CPF inválido")
    for tamanho in (9, 10):
        soma = sum(int(d) * (tamanho + 1 - i) for i, d in enumerate(digitos[:tamanho]))
        verificador = (soma * 10) % 11 % 10
        if verificador != int(digitos[tamanho]):
            raise ValueError("CPF inválido")
    return digitos


def formatos_cpf(digitos: str) -> list[str]:
    """Os dois formatos em que o CPF pode estar gravado, para busca por igualdade.

    `colaboradores.cpf` não tem formato garantido — hoje os 6.967 registros
    estão mascarados, mas a coluna aceita os dois. Comparar por igualdade com
    ambas as formas usa índice; `replace()` em SQL faria varredura completa.
    """
    if len(digitos) != 11:
        raise ValueError("CPF inválido")
    mascarado = f"{digitos[:3]}.{digitos[3:6]}.{digitos[6:9]}-{digitos[9:]}"
    return [digitos, mascarado]
