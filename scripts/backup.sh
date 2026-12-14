#!/usr/bin/env bash
# Daily compressed backup for Health Assistant (assistant-data/ + opengym/data/).
# Keeps the 14 newest archives in backups/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKUP_DIR="${1:-$REPO_ROOT/backups}"
KEEP_COUNT="${2:-14}"

mkdir -p "$BACKUP_DIR"
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
ARCHIVE="$BACKUP_DIR/health-assistant-$TIMESTAMP.tar.gz"

TARGETS=()
[ -d "$REPO_ROOT/assistant-data" ] && TARGETS+=("assistant-data")
[ -d "$REPO_ROOT/opengym/data" ] && TARGETS+=("opengym/data")

if [ ${#TARGETS[@]} -eq 0 ]; then
  echo "No data directories found to back up." >&2
  exit 1
fi

tar -czf "$ARCHIVE" -C "$REPO_ROOT" "${TARGETS[@]}"
echo "Backup created: $ARCHIVE"

# Prune older archives, keeping the newest KEEP_COUNT
ls -1t "$BACKUP_DIR"/health-assistant-*.tar.gz 2>/dev/null | tail -n +$((KEEP_COUNT + 1)) | xargs -r rm -f
