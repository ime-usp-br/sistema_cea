#!/bin/sh
# Copia todos os relatórios de auditoria de docs/auditoria (recursivamente)
# para docs/auditoria/_arquivo/relatorios_YYYYMMDD-HHMMSS, achatando a estrutura:
# todos os arquivos ficam diretamente na pasta de destino.
#
# Arquivos dentro de docs/auditoria/_arquivo são ignorados, inclusive a
# própria pasta de destino, evitando cópia redundante ou circular.
#
# Uso:
#   sh scripts/arquivar-relatorios-auditoria.sh
#   bash scripts/arquivar-relatorios-auditoria.sh
#
# Pode ser executado a partir de qualquer diretório; os caminhos são
# resolvidos a partir da localização do próprio script.

set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)

SOURCE_DIR="$REPO_ROOT/docs/auditoria"
EXCLUDE_DIR="$SOURCE_DIR/_arquivo"
DEST_DIR="$EXCLUDE_DIR/relatorios_$(date +%Y%m%d-%H%M%S)"

if [ ! -d "$SOURCE_DIR" ]; then
    echo "ERRO: diretório de origem não encontrado: $SOURCE_DIR" >&2
    exit 1
fi

mkdir -p "$DEST_DIR"

LIST_FILE=$(mktemp)
SEEN_FILE=$(mktemp)
trap 'rm -f "$LIST_FILE" "$SEEN_FILE"' EXIT

find "$SOURCE_DIR" -type f ! -path "$EXCLUDE_DIR/*" > "$LIST_FILE"

copied=0

while IFS= read -r file; do
    name=$(basename -- "$file")

    case "$name" in
        *.*) base=${name%.*}; ext=.${name##*.} ;;
        *)   base=$name; ext= ;;
    esac

    # Mesmo nome vindo de subpastas diferentes: acrescenta _2, _3, ...
    candidate=$name
    n=1
    while grep -Fxq -- "$candidate" "$SEEN_FILE"; do
        n=$((n + 1))
        candidate="${base}_${n}${ext}"
    done

    cp -f -- "$file" "$DEST_DIR/$candidate"
    printf '%s\n' "$candidate" >> "$SEEN_FILE"
    copied=$((copied + 1))
done < "$LIST_FILE"

echo "Relatórios copiados: $copied"
echo "Destino: $DEST_DIR"
