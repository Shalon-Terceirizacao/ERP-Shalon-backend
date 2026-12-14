"""Cria uma conta de acesso ao ERP pela linha de comando.

POR QUE ESTE SCRIPT EXISTE
    `POST /api/v1/users/register` exige token de admin, e com razão: ela grava
    perfil administrativo (`role = 1`, fixo no código da rota), e admin tem
    escrita nas 19 rotas de contrato — inclusive DELETE de item. Deixar essa
    rota aberta daria conta de administrador a qualquer um que achasse a URL.

    Quem administra o sistema já tem acesso de shell ao servidor, que é mais do
    que um token. Então a criação de contas acontece aqui, sem token e sem
    superfície nova exposta na internet.

O QUE ELE FAZ DIFERENTE DA ROTA
    - uma transação só: conta e perfil entram juntos ou nenhum entra. A
      `create_conta` usada pela rota dá dois commits e pode deixar conta sem
      registro em `usuarios` — estado que o login trata como
      PerfilNaoVinculado;
    - confere duplicata de e-mail antes de inserir, porque `conta.email` NÃO
      tem índice único no banco (só as chaves primárias têm);
    - respeita os limites de tamanho reais das colunas, lidos do banco: os
      models declaram `Text` onde o banco tem `varchar(30)`, e o service valida
      e-mail até 254 caracteres onde a coluna aceita 35;
    - avisa quando o perfil escolhido não vira papel nenhum no JWT (veja
      PERFIL x PAPEL abaixo);
    - a senha nunca vem por argumento: iria para o histórico do shell e para a
      lista de processos, visível a qualquer usuário da máquina.

PERFIL x PAPEL NO TOKEN
    `tipo_usuario` (banco) e `ROLES` (core/users/service.py) divergem:

        tipo_id  nome no banco   papel no JWT
              1  admin           admin
              2  rh              gerencia
              3  operacional     usuario
              4  financeiro      (nenhum) -> "guest"
              5  colaborador     colaborador

    Conta com tipo_id = 4 faz login mas não acessa rota nenhuma, porque
    "guest" não consta de nenhum `require_auth`. O script recusa esse perfil a
    menos que você passe --forcar-perfil-sem-papel.

Uso:
    python scripts/criar_usuario.py --listar-perfis
    python scripts/criar_usuario.py --nome "Maria Silva" \
        --email maria@shalon.com.br --perfil admin
    python scripts/criar_usuario.py --nome "Maria" --email m@shalon.com.br \
        --perfil admin --dry-run

    Para automação, a senha pode vir pela entrada padrão:
    printf '%s' "$SENHA" | python scripts/criar_usuario.py ... --senha-stdin
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import bcrypt  # noqa: E402

from core.users import repository as user_repository  # noqa: E402
from core.users.service import ROLES  # noqa: E402

SENHA_MIN = 8
SENHA_MAX_BYTES = 72  # limite do bcrypt: o que passar disso é truncado em silêncio


class DadosInvalidos(Exception):
    """Entrada recusada antes de qualquer escrita no banco."""


def papel_no_token(tipo_id: int) -> str | None:
    """O papel que o JWT vai carregar para este perfil, ou None se nenhum."""
    return ROLES.get(tipo_id)


def validar_texto(valor: str, campo: str, limite: int) -> str:
    valor = valor.strip()
    if not valor:
        raise DadosInvalidos(f"{campo} não pode ser vazio")
    if len(valor) > limite:
        raise DadosInvalidos(
            f"{campo} tem {len(valor)} caracteres; a coluna aceita {limite}"
        )
    return valor


def validar_email(valor: str, campo: str, limite: int) -> str:
    valor = validar_texto(valor, campo, limite)
    if "@" not in valor or valor.startswith("@") or valor.endswith("@"):
        raise DadosInvalidos(f"{campo} não parece um e-mail: {valor!r}")
    return valor


def validar_senha(senha: str) -> str:
    if len(senha) < SENHA_MIN:
        raise DadosInvalidos(f"a senha deve ter ao menos {SENHA_MIN} caracteres")
    if len(senha.encode("utf-8")) > SENHA_MAX_BYTES:
        raise DadosInvalidos(
            f"a senha deve ter no máximo {SENHA_MAX_BYTES} bytes "
            "(o bcrypt trunca o que passar disso)"
        )
    return senha


def obter_senha(ler_do_stdin: bool) -> str:
    """A senha, sempre fora da linha de comando."""
    if ler_do_stdin:
        senha = sys.stdin.read()
        # Só o \n final: espaço pode ser parte da senha.
        return senha[:-1] if senha.endswith("\n") else senha
    primeira = getpass.getpass("Senha: ")
    if primeira != getpass.getpass("Repita a senha: "):
        raise DadosInvalidos("as senhas não conferem")
    return primeira


def resolver_perfil(nome: str, perfis: list[dict]) -> dict:
    procurado = nome.strip().lower()
    for perfil in perfis:
        if perfil["nome_tipo"].lower() == procurado:
            return perfil
    disponiveis = ", ".join(p["nome_tipo"] for p in perfis)
    raise DadosInvalidos(f"perfil {nome!r} não existe. Disponíveis: {disponiveis}")


def imprimir_perfis(perfis: list[dict]) -> None:
    print(f"{'tipo_id':>7}  {'perfil':14} {'papel no JWT':14} observação")
    for perfil in perfis:
        papel = papel_no_token(perfil["tipo_id"])
        nota = "" if papel else "não acessa rota nenhuma"
        print(f"{perfil['tipo_id']:>7}  {perfil['nome_tipo']:14} "
              f"{papel or '(nenhum)':14} {nota}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Cria uma conta de acesso ao ERP, sem passar pela API.",
    )
    parser.add_argument("--nome", help="nome de login da conta")
    parser.add_argument("--email", help="e-mail de acesso")
    parser.add_argument(
        "--email-recuperacao",
        help="e-mail de recuperação; se omitido, usa o mesmo de --email",
    )
    parser.add_argument("--perfil", help="nome do perfil em tipo_usuario (ex.: admin)")
    parser.add_argument(
        "--senha-stdin", action="store_true",
        help="lê a senha da entrada padrão em vez de perguntar",
    )
    parser.add_argument(
        "--forcar-perfil-sem-papel", action="store_true",
        help="aceita perfil que não vira papel no JWT (a conta não acessará nada)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="valida tudo e não grava",
    )
    parser.add_argument(
        "--listar-perfis", action="store_true",
        help="mostra os perfis e o papel que cada um vira no token",
    )
    args = parser.parse_args(argv)

    perfis = user_repository.listar_perfis()

    if args.listar_perfis:
        imprimir_perfis(perfis)
        return 0

    faltando = [n for n in ("nome", "email", "perfil") if not getattr(args, n)]
    if faltando:
        parser.error(
            "argumentos obrigatórios ausentes: "
            + ", ".join(f"--{n}" for n in faltando)
            + " (ou use --listar-perfis)"
        )

    limites = user_repository.limites_de_texto()
    try:
        perfil = resolver_perfil(args.perfil, perfis)
        papel = papel_no_token(perfil["tipo_id"])
        if papel is None and not args.forcar_perfil_sem_papel:
            raise DadosInvalidos(
                f"o perfil {perfil['nome_tipo']!r} (tipo_id {perfil['tipo_id']}) não "
                "corresponde a nenhum papel do JWT: a conta faria login mas não "
                "acessaria rota nenhuma. Use --forcar-perfil-sem-papel se for "
                "mesmo o que você quer."
            )

        # `login` e `nome_usuario` recebem o mesmo valor, e o menor limite manda.
        limite_nome = min(
            limites.get("conta.login", 30), limites.get("usuarios.nome_usuario", 50),
        )
        nome = validar_texto(args.nome, "--nome", limite_nome)
        email = validar_email(args.email, "--email", limites.get("conta.email", 35))
        email_recup = validar_email(
            args.email_recuperacao or email,
            "--email-recuperacao",
            limites.get("conta.email_recup", 50),
        )

        duplicadas = user_repository.contas_com_email(email)
        if duplicadas:
            logins = ", ".join(c["login"] for c in duplicadas)
            raise DadosInvalidos(
                f"já existe {len(duplicadas)} conta(s) com o e-mail {email}: {logins}. "
                "Duas contas com o mesmo e-mail deixam o login ambíguo."
            )

        senha = validar_senha(obter_senha(args.senha_stdin))
    except DadosInvalidos as error:
        print(f"Recusado: {error}", file=sys.stderr)
        return 2

    print()
    print(f"  nome/login          {nome}")
    print(f"  e-mail              {email}")
    print(f"  e-mail recuperação  {email_recup}")
    print(f"  perfil              {perfil['nome_tipo']} (tipo_id {perfil['tipo_id']})")
    print(f"  papel no JWT        {papel or '(nenhum)'}")

    if args.dry_run:
        print("\n--dry-run: nada foi gravado.")
        return 0

    senha_hash = bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    try:
        conta_id = user_repository.criar_conta_administrativa(
            login=nome,
            email=email,
            email_recup=email_recup,
            senha_hash=senha_hash,
            tipo_id=perfil["tipo_id"],
        )
    except Exception as error:  # noqa: BLE001 - o motivo real vai para o log
        print(f"Falha ao gravar: {type(error).__name__}", file=sys.stderr)
        print("O detalhe está no log da aplicação. Nada foi gravado.", file=sys.stderr)
        return 1

    print(f"\nConta criada: {conta_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
