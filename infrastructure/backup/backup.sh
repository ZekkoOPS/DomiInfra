#!/usr/bin/env sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
backup_root=${1:-"$project_root/backups"}
passphrase_file=${DOMIINFRA_BACKUP_PASSPHRASE_FILE:-}

if [ -z "$passphrase_file" ] || [ ! -f "$passphrase_file" ]; then
  echo "DOMIINFRA_BACKUP_PASSPHRASE_FILE doit pointer vers un fichier protégé." >&2
  exit 1
fi

timestamp=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$backup_root"
stage=$(mktemp -d "$backup_root/.domiinfra-$timestamp-XXXXXX")
vault_started=0
loki_started=0

cleanup() {
  [ "$vault_started" -eq 0 ] || docker compose -f "$project_root/compose.yml" -f "$project_root/compose.prod.yml" start vault >/dev/null 2>&1 || true
  [ "$loki_started" -eq 0 ] || docker compose -f "$project_root/compose.yml" -f "$project_root/compose.prod.yml" start loki >/dev/null 2>&1 || true
  rm -rf -- "$stage"
}
trap cleanup EXIT INT TERM

cd "$project_root"
docker compose -f compose.yml -f compose.prod.yml exec -T postgres \
  pg_dump -U domiinfra -d domiinfra --format=custom --no-owner --no-privileges >"$stage/postgresql.dump"

# Le backend file de Vault n'offre pas de snapshot cohérent en ligne.
docker compose -f compose.yml -f compose.prod.yml stop vault
vault_started=1
docker run --rm --network none --entrypoint sh \
  -v domiinfra_vault_data:/source:ro -v "$stage:/backup" postgres:17-alpine \
  -c 'tar -czf /backup/vault-data.tgz -C /source .'
docker compose -f compose.yml -f compose.prod.yml start vault
vault_started=0

# Loki ne contient que 48 h de journaux, mais son volume reste sauvegardable.
docker compose -f compose.yml -f compose.prod.yml stop loki
loki_started=1
docker run --rm --network none --entrypoint sh \
  -v domiinfra_loki_data:/source:ro -v "$stage:/backup" postgres:17-alpine \
  -c 'tar -czf /backup/loki-data.tgz -C /source .'
docker compose -f compose.yml -f compose.prod.yml start loki
loki_started=0

tar -czf "$stage/configuration.tgz" automation infrastructure compose.yml compose.prod.yml .env.example README.md
(cd "$stage" && sha256sum postgresql.dump vault-data.tgz loki-data.tgz configuration.tgz >SHA256SUMS)
tar -czf - -C "$stage" postgresql.dump vault-data.tgz loki-data.tgz configuration.tgz SHA256SUMS | \
  openssl enc -aes-256-cbc -salt -pbkdf2 -iter 250000 -pass "file:$passphrase_file" \
  -out "$backup_root/domiinfra-$timestamp.tar.gz.enc"

find "$backup_root" -maxdepth 1 -type f -name 'domiinfra-*.tar.gz.enc' -mtime +14 -delete
echo "Sauvegarde chiffrée créée : $backup_root/domiinfra-$timestamp.tar.gz.enc"
echo "Vault a redémarré et peut nécessiter un déverrouillage manuel."
