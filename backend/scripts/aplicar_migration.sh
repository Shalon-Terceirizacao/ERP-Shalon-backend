#!/usr/bin/env bash
# Aplica um arquivo .sql de migrations/ no banco configurado no .env.
#
# Uso:
#   ./scripts/aplicar_migration.sh migrations/003_contratos_remodelagem.sql
#
# ON_ERROR_STOP garante que qualquer erro aborta antes do COMMIT: os arquivos
# de migration são transações únicas, então ou aplica tudo ou não aplica nada.
#
# As credenciais vêm do .env e nunca são impressas.
#
# O .env é lido como DADOS, não executado com `source`. Um valor legítimo que
# contenha "$" — como DATABASE_SALT, que guarda um salt bcrypt no formato
# "$2b$12$..." — faria o bash tentar expandir "$2" e, com `set -u`, abortar o
# script com "variável não associada". Ler linha a linha também evita que o
# .env sobrescreva variáveis do shell (USER, por exemplo).
set -euo pipefail

ARQUIVO="${1:-}"
if [[ -z "$ARQUIVO" || ! -f "$ARQUIVO" ]]; then
    echo "Uso: $0 <caminho/para/migration.sql>" >&2
    exit 1
fi

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ ! -f "$RAIZ/.env" ]]; then
    echo "Erro: $RAIZ/.env não encontrado." >&2
    exit 1
fi

# Imprime o valor da chave informada, sem nenhuma expansão, ou nada se ausente.
ler_env() {
    local chave="$1" linha valor
    while IFS= read -r linha || [[ -n "$linha" ]]; do
        [[ "$linha" == "$chave="* ]] || continue
        valor="${linha#"$chave"=}"
        # Remove um par de aspas nas bordas, se houver.
        if [[ ${#valor} -ge 2 && "$valor" == '"'*'"' ]]; then
            valor="${valor:1:${#valor}-2}"
        elif [[ ${#valor} -ge 2 && "$valor" == "'"*"'" ]]; then
            valor="${valor:1:${#valor}-2}"
        fi
        printf '%s' "$valor"
        return 0
    done < "$RAIZ/.env"
}

URL_CONFIGURADA="$(ler_env DATABASE_URL)"
if [[ -n "$URL_CONFIGURADA" ]]; then
    # psql não conhece o driver na URL do SQLAlchemy.
    URL="${URL_CONFIGURADA/postgresql+psycopg2:/postgresql:}"
else
    URL="postgresql://$(ler_env USER):$(ler_env PASSWORD)@$(ler_env HOST_DB):$(ler_env PORT)/$(ler_env DATABASE)?sslmode=require"
fi

if [[ "$URL" != postgresql://* ]]; then
    echo "Erro: não foi possível montar a URL de conexão a partir do .env." >&2
    exit 1
fi

echo "Aplicando $(basename "$ARQUIVO")..."
psql "$URL" --no-psqlrc -v ON_ERROR_STOP=1 -f "$ARQUIVO"
echo "Migration aplicada."
