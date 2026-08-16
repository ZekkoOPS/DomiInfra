#!/usr/bin/env sh
set -eu

if [ "${1:-}" != "--confirm" ] || [ "${2:-}" != "RESTORE" ] || [ -z "${3:-}" ]; then
  echo "Usage: restore.sh --confirm RESTORE /chemin/sauvegarde.tar.gz.enc" >&2
  exit 2
fi

archive=$3
project_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
passphrase_file=${DOMIINFRA_BACKUP_PASSPHRASE_FILE:-}
[ -f "$archive" ] || { echo "Archive absente" >&2; exit 1; }
[ -n "$passphrase_file" ] && [ -f "$passphrase_file" ] || { echo "Fichier de phrase secrète absent" >&2; exit 1; }

stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT INT TERM
openssl enc -d -aes-256-cbc -pbkdf2 -iter 250000 -pass "file:$passphrase_file" -in "$archive" | tar -xzf - -C "$stage"
(cd "$stage" && sha256sum -c SHA256SUMS)

cd "$project_root"
docker compose -f compose.yml -f compose.prod.yml stop api worker monitoring-scheduler vault loki

docker run --rm --network none --entrypoint sh \
  -v domiinfra_vault_data:/target -v "$stage:/backup:ro" postgres:17-alpine \
  -c 'find /target -mindepth 1 -delete && tar -xzf /backup/vault-data.tgz -C /target'
docker run --rm --network none --entrypoint sh \
  -v domiinfra_loki_data:/target -v "$stage:/backup:ro" postgres:17-alpine \
  -c 'find /target -mindepth 1 -delete && tar -xzf /backup/loki-data.tgz -C /target'

docker compose -f compose.yml -f compose.prod.yml start postgres
docker compose -f compose.yml -f compose.prod.yml exec -T postgres \
  pg_restore -U domiinfra -d domiinfra --clean --if-exists --no-owner --no-privileges <"$stage/postgresql.dump"
docker compose -f compose.yml -f compose.prod.yml up -d api worker monitoring-scheduler vault loki gateway frontend

echo "Restauration terminée. Déverrouillez Vault, puis contrôlez Paramètres > État du système."
