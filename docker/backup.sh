#!/usr/bin/env bash
# docker/backup.sh - PostgreSQL backup for HNF1B Database
#
# Usage:
#   ./docker/backup.sh
#
# Writes a compressed custom-format dump, reads it back in full, and only then
# gives it its final name. Older dumps are pruned after that, so a failed run
# never costs a good backup. Exits non-zero on any failure.
#
# Environment variables (with defaults):
#   BACKUP_DIR      - Directory for backups (default: <repo>/backups)
#   BACKUP_KEEP     - Number of dumps to keep (default: 7)
#   ENV_FILE        - Compose env file (default: <repo>/.env.docker)
#   POSTGRES_USER   - Database user (default: from ENV_FILE or hnf1b_user)
#   POSTGRES_DB     - Database name (default: from ENV_FILE or hnf1b_phenopackets)
#   DB_CONTAINER    - Container name (default: hnf1b_db)
#
# Backups made by older versions of this script (hnf1b_backup_*.sql.gz) are
# never pruned: they were not verified, so an old one may be the only good one.

set -euo pipefail

# shellcheck source=docker/db_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/db_common.sh"
load_db_config

BACKUP_DIR="${BACKUP_DIR:-$ROOT_DIR/backups}"
BACKUP_KEEP="${BACKUP_KEEP:-7}"
[[ "$BACKUP_KEEP" =~ ^[1-9][0-9]*$ ]] || die "BACKUP_KEEP must be 1 or more, got: $BACKUP_KEEP"

BACKUP_FILE="$BACKUP_DIR/hnf1b_backup_$(date +%Y%m%d_%H%M%S).dump"

# Dumps hold password hashes and unpublished curation data.
umask 077
mkdir -p "$BACKUP_DIR"
[ ! -e "$BACKUP_FILE" ] || die "Backup already exists: $BACKUP_FILE"

echo "Creating backup: $BACKUP_FILE"
print_db_config

TEMP_FILE="$(mktemp "$BACKUP_DIR/.hnf1b_backup.XXXXXX")"
trap 'rm -f -- "$TEMP_FILE"' EXIT

# No -t: a TTY would mix stderr and CRLF line endings into the dump.
docker exec "$DB_CONTAINER" \
    pg_dump --format=custom -U "$DB_USER" -d "$DB_NAME" > "$TEMP_FILE" \
    || die "pg_dump failed; existing backups were not touched"

contents="$(docker exec -i "$DB_CONTAINER" pg_restore --list < "$TEMP_FILE")" \
    || die "The dump is not readable; existing backups were not touched"
grep -q 'TABLE DATA public phenopackets ' <<< "$contents" \
    || die "The dump has no phenopackets table; existing backups were not touched"
read_whole_dump < "$TEMP_FILE" \
    || die "The dump is damaged; existing backups were not touched"

mv -- "$TEMP_FILE" "$BACKUP_FILE"
trap - EXIT
echo "Verified backup, size: $(du -h "$BACKUP_FILE" | cut -f1)"

# The timestamp in the name sorts chronologically, unlike the file mtime, which
# a copy or an rsync changes.
shopt -s nullglob
backups=("$BACKUP_DIR"/hnf1b_backup_*.dump)
excess=$((${#backups[@]} - BACKUP_KEEP))
for ((i = 0; i < excess; i++)); do
    rm -- "${backups[$i]}"
    echo "Removed old backup: ${backups[$i]}"
done
echo "Backup complete."
