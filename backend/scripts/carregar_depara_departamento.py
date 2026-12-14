"""Carrega o de-para `departamento` -> contrato na tabela do banco.

Lê a planilha produzida por `scripts/gerar_depara_departamento.py` e grava em
`departamento_contrato` (migration 007), em uma transação.

O QUE ENTRA
    status RESOLVIDO          -> confirmado = FALSE, usando `contrato_sugerido`
    coluna CONTRATO_numero    -> confirmado = TRUE, exige --conferido-por

    status CONFERIR não entra: são as linhas em que algo no texto contradiz o
    contrato achado (UF de outro estado, número que não existe). Entram quando
    alguém decidir, pela coluna CONTRATO_numero.

    status ESCOLHER e SEM_CANDIDATO não entram: não há contrato definido.

A IDENTIDADE DO CONTRATO É (ÓRGÃO, NÚMERO)
    Número sozinho repete — 9 dos 93 contratos compartilham número com outro.
    A resolução usa também `orgao_identificado`/`ORGAO_CONFIRMADO`; número
    ambíguo sem órgão é recusado em vez de adivinhado.

NUNCA REBAIXA UMA LINHA CONFIRMADA
    Rodar de novo atualiza apenas linhas com confirmado = FALSE. Uma linha que
    alguém conferiu no banco não é sobrescrita por sugestão de script, nem
    perde o `conferido_por`.

RECUSA EM VEZ DE FINGIR
    - cabeçalho sem as colunas esperadas (ou arquivo que não é a planilha):
      aborta dizendo qual separador detectou e quais colunas leu;
    - `--conferido-por` sem nenhuma linha com CONTRATO_numero preenchido:
      aborta, porque isso quase sempre significa que a revisão foi salva em
      outro arquivo;
    - linhas preenchidas sem `--conferido-por`: aborta, o banco exige autor.

Uso:
    python scripts/carregar_depara_departamento.py --dry-run
    python scripts/carregar_depara_departamento.py
    python scripts/carregar_depara_departamento.py --conferido-por "nome@shalon"
"""

from __future__ import annotations

import argparse
import csv
import sys
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from core.db import SessionLocal  # noqa: E402

PLANILHA = RAIZ / "temp_files" / "depara_departamento_contrato_v2.csv"

# Só estes status entram sem decisão humana.
STATUS_AUTOMATICO = ("RESOLVIDO",)


def normalizar(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore")
    return " ".join(base.decode("ascii").upper().split())


# Sem estas colunas o arquivo não é a planilha esperada, e ler assim mesmo
# faria o script pular todas as linhas e relatar sucesso.
COLUNAS_EXIGIDAS = ("departamento", "status", "contrato_sugerido", "CONTRATO_numero")


class PlanilhaInvalida(Exception):
    """O arquivo não tem a forma da planilha de de-para."""


def ler_planilha(caminho: Path) -> list[dict]:
    """Linhas da planilha, aceitando separador ',' ou ';'.

    O Excel em português salva CSV com ';'. Lido com ',', o arquivo inteiro cai
    num único campo, nenhuma coluna é encontrada e TODAS as linhas seriam
    puladas em silêncio — o script relatava "60 linhas gravadas" e commit,
    porque recarregava as sugestões automáticas, e a revisão da pessoa não
    entrava. Por isso o separador é detectado e o cabeçalho é conferido.
    """
    with caminho.open(encoding="utf-8-sig", newline="") as arquivo:
        cabecalho = arquivo.readline()
        arquivo.seek(0)
        separador = ";" if cabecalho.count(";") > cabecalho.count(",") else ","
        linhas = list(csv.DictReader(arquivo, delimiter=separador))

    if not linhas:
        raise PlanilhaInvalida(f"{caminho} não tem nenhuma linha de dados.")
    faltando = [c for c in COLUNAS_EXIGIDAS if c not in linhas[0]]
    if faltando:
        raise PlanilhaInvalida(
            f"{caminho} não tem as colunas {', '.join(faltando)}.\n"
            f"Separador detectado: '{separador}'. Colunas lidas: "
            f"{', '.join(list(linhas[0])[:6])}...\n"
            "Gere a planilha com scripts/gerar_depara_departamento.py e "
            "preserve o cabeçalho ao salvar."
        )
    return linhas


def carregar_contratos(sessao) -> tuple[dict, dict]:
    """({(numero, orgao_normalizado): id}, {numero: [ids]}) dos contratos."""
    por_chave: dict = {}
    por_numero: dict = {}
    linhas = sessao.execute(text("""
        SELECT c.numero_contrato, o.nome, c.contrato_id
          FROM public.contratos c
          JOIN public.orgaos o ON o.orgao_id = c.orgao_id
    """)).all()
    for numero, orgao, contrato_id in linhas:
        por_chave[(numero, normalizar(orgao))] = contrato_id
        por_numero.setdefault(numero, []).append(contrato_id)
    return por_chave, por_numero


def departamentos_do_banco(sessao) -> dict[str, int]:
    """{departamento: quantos colaboradores} — a verdade a ser coberta."""
    return dict(sessao.execute(text("""
        SELECT departamento, count(*)
          FROM public.colaboradores
         WHERE departamento IS NOT NULL AND btrim(departamento) <> ''
         GROUP BY departamento
    """)).all())


def resolver(linha: dict, por_chave: dict, por_numero: dict) -> tuple:
    """(contrato_id, confirmado, motivo_da_recusa)."""
    confirmado_numero = (linha.get("CONTRATO_numero") or "").strip()
    if confirmado_numero:
        numero, confirmado = confirmado_numero, True
        orgao = (linha.get("ORGAO_CONFIRMADO") or "").strip() \
            or (linha.get("orgao_identificado") or "").strip()
    elif linha.get("status") in STATUS_AUTOMATICO:
        numero, confirmado = (linha.get("contrato_sugerido") or "").strip(), False
        orgao = (linha.get("orgao_identificado") or "").strip()
    else:
        return None, False, None  # fora do escopo desta carga, sem recusa

    if not numero:
        return None, confirmado, "sem número de contrato"

    candidatos = por_numero.get(numero)
    if not candidatos:
        return None, confirmado, f"contrato {numero} não existe no banco"
    if len(candidatos) == 1:
        return candidatos[0], confirmado, None

    # Número repetido: só o órgão desempata, e um único órgão precisa casar.
    # `orgao_identificado` pode trazer vários separados por ' | ' quando a
    # geração empatou; nesse caso não há desempate.
    nomes = [normalizar(n) for n in orgao.split("|") if n.strip()]
    achados = {
        por_chave[(numero, nome)] for nome in nomes if (numero, nome) in por_chave
    }
    if len(achados) == 1:
        return achados.pop(), confirmado, None
    return (
        None, confirmado,
        f"número {numero} em {len(candidatos)} contratos e o órgão não desempata",
    )


SQL_UPSERT = text("""
    INSERT INTO public.departamento_contrato
        (departamento, contrato_id, confirmado, origem, conferido_por,
         conferido_em, observacao)
    VALUES
        (:departamento, :contrato_id, :confirmado, :origem, :conferido_por,
         CASE WHEN :confirmado THEN now() ELSE NULL END, :observacao)
    ON CONFLICT (departamento) DO UPDATE SET
        contrato_id   = EXCLUDED.contrato_id,
        confirmado    = EXCLUDED.confirmado,
        origem        = EXCLUDED.origem,
        conferido_por = EXCLUDED.conferido_por,
        conferido_em  = EXCLUDED.conferido_em,
        observacao    = EXCLUDED.observacao,
        atualizado_em = now()
    -- Sugestão de script não rebaixa o que uma pessoa conferiu.
    WHERE public.departamento_contrato.confirmado IS FALSE
""")


def main() -> int:
    analisador = argparse.ArgumentParser(description=__doc__)
    analisador.add_argument("--planilha", type=Path, default=PLANILHA)
    analisador.add_argument("--dry-run", action="store_true")
    analisador.add_argument(
        "--conferido-por",
        help="Quem confere as linhas com CONTRATO_numero preenchido. "
             "Obrigatório se houver alguma; o banco recusa confirmação sem autor.",
    )
    argumentos = analisador.parse_args()

    if not argumentos.planilha.exists():
        print(f"Planilha não encontrada: {argumentos.planilha}", file=sys.stderr)
        print("Gere com scripts/gerar_depara_departamento.py", file=sys.stderr)
        return 1

    try:
        linhas = ler_planilha(argumentos.planilha)
    except PlanilhaInvalida as erro:
        print(f"Planilha inválida: {erro}", file=sys.stderr)
        return 1

    # Quantas linhas a pessoa realmente decidiu. Conferido ANTES de tocar o
    # banco, porque `--conferido-por` sem nenhuma decisão quase sempre
    # significa que a revisão foi salva em outro arquivo.
    decididas = sum(
        1 for linha in linhas if (linha.get("CONTRATO_numero") or "").strip()
    )
    if argumentos.conferido_por and not decididas:
        print(
            f"Nada a confirmar: nenhuma das {len(linhas)} linhas de\n"
            f"  {argumentos.planilha}\n"
            "tem a coluna CONTRATO_numero preenchida.\n\n"
            "--conferido-por só se aplica a linhas decididas por pessoa. Se você\n"
            "revisou a planilha, verifique se salvou NESTE arquivo e nesta coluna\n"
            "(as linhas ESCOLHER e CONFERIR são as que esperam decisão).\n\n"
            "Nada foi gravado.",
            file=sys.stderr,
        )
        return 1
    if decididas and not argumentos.conferido_por:
        print(
            f"{decididas} linha(s) com CONTRATO_numero preenchido exigem "
            "--conferido-por \"seu@email\".\nNada foi gravado.",
            file=sys.stderr,
        )
        return 1

    sessao = SessionLocal()
    try:
        por_chave, por_numero = carregar_contratos(sessao)
        if not por_numero:
            print("Nenhum contrato no banco. Rode scripts/carga_contratos.py "
                  "antes desta carga.", file=sys.stderr)
            return 1

        no_banco = departamentos_do_banco(sessao)
        gravar, recusadas, fora_do_cadastro = [], [], []
        for linha in linhas:
            departamento = (linha.get("departamento") or "").strip()
            contrato_id, confirmado, recusa = resolver(linha, por_chave, por_numero)
            if recusa:
                recusadas.append((departamento, recusa))
                continue
            if contrato_id is None:
                continue
            if departamento not in no_banco:
                # A planilha pode ter sido gerada antes de uma mudança no
                # cadastro; gravar chave que não casa com ninguém é lixo.
                fora_do_cadastro.append(departamento)
                continue
            if confirmado and not argumentos.conferido_por:
                recusadas.append((
                    departamento,
                    "confirmada na planilha mas --conferido-por não foi informado",
                ))
                continue
            gravar.append({
                "departamento": departamento,
                "contrato_id": contrato_id,
                "confirmado": confirmado,
                "origem": (linha.get("origem") or "")[:60] or None,
                "conferido_por": argumentos.conferido_por if confirmado else None,
                "observacao": (linha.get("OBSERVACAO") or "").strip() or None,
            })

        if recusadas:
            print(f"RECUSADAS ({len(recusadas)}):")
            for departamento, motivo in recusadas:
                print(f"   {departamento[:46]:46} {motivo}")
            print()
        if fora_do_cadastro:
            print(f"Departamentos da planilha que não existem mais no cadastro "
                  f"({len(fora_do_cadastro)}): "
                  f"{', '.join(fora_do_cadastro[:5])}"
                  f"{'...' if len(fora_do_cadastro) > 5 else ''}\n")

        for parametros in gravar:
            sessao.execute(SQL_UPSERT, parametros)

        # Cobertura medida DENTRO da transação, para o número relatado ser o
        # que o banco vai ter — não o que a planilha prometia.
        total_colaboradores = sum(no_banco.values())
        cobertos, confirmados = sessao.execute(text("""
            SELECT
                COALESCE(SUM(n.quantos), 0),
                COALESCE(SUM(CASE WHEN d.confirmado THEN n.quantos ELSE 0 END), 0)
              FROM public.departamento_contrato d
              JOIN (SELECT departamento, count(*) AS quantos
                      FROM public.colaboradores
                     WHERE departamento IS NOT NULL AND btrim(departamento) <> ''
                     GROUP BY departamento) n
                ON n.departamento = d.departamento
        """)).one()
        vinculados = sessao.execute(text(
            "SELECT count(DISTINCT contrato_id) FROM public.departamento_contrato"
        )).scalar()

        automaticas = sum(1 for g in gravar if not g["confirmado"])
        print(f"Linhas gravadas:        {len(gravar)}"
              f"  ({decididas and len(gravar) - automaticas or 0} por decisão "
              f"humana, {automaticas} por sugestão do script)")
        print(f"Contratos alcançados:   {vinculados}")
        print(f"Colaboradores cobertos: {cobertos} de {total_colaboradores} "
              f"({100 * cobertos / total_colaboradores:.0f}%)")
        print(f"   dos quais confirmados por pessoa: {confirmados}")

        if argumentos.dry_run:
            sessao.rollback()
            print("\nDRY-RUN: nada foi gravado (rollback).")
        else:
            sessao.commit()
            print("\nCarga concluída (commit).")
        return 0
    except (SQLAlchemyError, KeyError, ValueError) as erro:
        sessao.rollback()
        print(f"Falha, nada foi gravado: {type(erro).__name__}: {erro}",
              file=sys.stderr)
        return 1
    finally:
        sessao.close()


if __name__ == "__main__":
    raise SystemExit(main())
