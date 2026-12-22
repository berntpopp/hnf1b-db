#!/usr/bin/env bash
# docker/restore.sh - PostgreSQL restore for HNF1B Database
#
# Usage:
#   ./docker/restore.sh [--yes] <backup_file.dump | backup_file.sql.gz>
#
# Restores into a new database and swaps it in by renaming only if every
# statement succeeded. The previous database is kept under another name, so a
# failed or unwanted restore loses nothing.
#
# Environment variables (with defaults):
#   ENV_FILE        - Compose env file (default: <repo>/.env.docker)
#   POSTGRES_USER   - Database user (default: from ENV_FILE or hnf1b_user)
#   POSTGRES_DB     - Database name (default: from ENV_FILE or hnf1b_phenopackets)
#   DB_CONTAINER    - Database container (default: hnf1b_db)
#   API_CONTAINER   - API container to stop during the swap
#                     (default: whichever of hnf1b_api_npm, hnf1b_api is running)

set -euo pipefail

# shellcheck source=docker/db_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/db_common.sh"
load_db_config

usage() {
    echo "Usage: $0 [--yes] <backup_file.dump | backup_file.sql.gz>"
    echo ""
    echo "Configuration:"
    print_db_config
    echo ""
    echo "Available backups:"
    ls -lh "$ROOT_DIR"/backups/hnf1b_backup_* 2>/dev/null || echo "  none in $ROOT_DIR/backups"
}

ASSUME_YES=false
if [ "${1:-}" = "--yes" ]; then
    ASSUME_YES=true
    shift
fi
if [ $# -ne 1 ]; then
    usage >&2
    exit 1
fi
BACKUP_FILE="$1"
[ -f "$BACKUP_FILE" ] || die "Backup file not found: $BACKUP_FILE"

STAMP="$(date +%Y%m%d_%H%M%S)"
NEW_DB="${DB_NAME}_restore_${STAMP}"
OLD_DB="${DB_NAME}_before_${STAMP}"
# PostgreSQL silently truncates longer names, which could make the two collide.
[ "${#NEW_DB}" -le 63 ] || die "Database name is too long to restore safely: $DB_NAME"

# psql reads its SQL from stdin so that :"name" quotes identifiers safely.
run_psql() {
    local database="$1"
    shift
    docker exec -i "$DB_CONTAINER" \
        psql -X -q -At -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$database" "$@"
}

database_exists() {
    [ "$(run_psql postgres -v name="$1" \
        <<< "SELECT 1 FROM pg_database WHERE datname = :'name';")" = "1" ]
}

schema_revision() {
    run_psql "$1" <<< "SELECT string_agg(version_num, ',' ORDER BY version_num) FROM alembic_version;"
}

# Older backups were taken through a TTY, which turned every LF into CRLF.
plain_sql() {
    local first_line
    first_line="$(gzip -dc -- "$BACKUP_FILE" 2>/dev/null | head -n 1 || true)"
    if [[ "$first_line" == *$'\r' ]]; then
        gzip -dc -- "$BACKUP_FILE" | sed 's/\r$//'
    else
        gzip -dc -- "$BACKUP_FILE"
    fi
}

echo "Checking backup file..."
case "$BACKUP_FILE" in
    *.sql.gz)
        BACKUP_KIND=plain
        gzip -t -- "$BACKUP_FILE" || die "Not a valid gzip file: $BACKUP_FILE"
        # pg_dump writes this line last, so a file without it is incomplete.
        plain_sql | tail -n 20 | grep -a -c 'PostgreSQL database dump complete' > /dev/null \
            || die "The backup is empty or incomplete: $BACKUP_FILE"
        ;;
    *.dump)
        BACKUP_KIND=custom
        read_whole_dump < "$BACKUP_FILE" || die "The backup is damaged: $BACKUP_FILE"
        ;;
    *) die "Unknown backup type (expected .dump or .sql.gz): $BACKUP_FILE" ;;
esac

echo "This replaces the live database with the backup."
print_db_config
echo "  Backup:    $BACKUP_FILE"
echo "  The current database is kept as: $OLD_DB"
if [ "$ASSUME_YES" != true ]; then
    read -p "Restore now? [y/N] " -n 1 -r || die "No confirmation given (use --yes in scripts)"
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "Aborted."
        exit 0
    fi
fi

NEW_DB_CREATED=false
STOPPED_API=""
on_exit() {
    local status=$?
    trap - EXIT
    if [ "$status" -ne 0 ]; then
        echo "" >&2
        echo "RESTORE FAILED. The live database was not changed." >&2
        if [ "$NEW_DB_CREATED" = true ]; then
            run_psql postgres -v new="$NEW_DB" <<< 'DROP DATABASE IF EXISTS :"new";' >&2 \
                || echo "Could not remove the partial database $NEW_DB" >&2
        fi
        if [ -n "$STOPPED_API" ]; then
            docker start "$STOPPED_API" > /dev/null \
                || echo "Could not restart $STOPPED_API; start it by hand" >&2
        fi
    fi
    exit "$status"
}
trap on_exit EXIT

echo "Restoring into $NEW_DB..."
run_psql postgres -v new="$NEW_DB" <<< 'CREATE DATABASE :"new" TEMPLATE template0;'
NEW_DB_CREATED=true
if [ "$BACKUP_KIND" = custom ]; then
    docker exec -i "$DB_CONTAINER" \
        pg_restore --exit-on-error --single-transaction -U "$DB_USER" -d "$NEW_DB" \
        < "$BACKUP_FILE"
else
    # -f -: psql accepts --single-transaction only with an explicit script.
    plain_sql | run_psql "$NEW_DB" --single-transaction -f - > /dev/null
fi

records="$(run_psql "$NEW_DB" <<< 'SELECT count(*) FROM phenopackets;')"
new_revision="$(schema_revision "$NEW_DB")"
[ -n "$new_revision" ] || die "The restored database has no migration version"

if database_exists "$DB_NAME"; then
    old_exists=true
    old_revision="$(schema_revision "$DB_NAME" 2>/dev/null || true)"
else
    old_exists=false
    old_revision=""
fi

# Stop the API only now: the slow part is done and the swap takes a moment.
for container in "${API_CONTAINER:-hnf1b_api_npm}" "${API_CONTAINER:-hnf1b_api}"; do
    state="$(docker inspect --format '{{.State.Running}}' "$container" 2>/dev/null || true)"
    if [ "$state" = true ]; then
        echo "Stopping $container..."
        STOPPED_API="$container"
        docker stop "$container" > /dev/null
        break
    fi
done

echo "Swapping databases..."
if [ "$old_exists" = true ]; then
    # Both renames commit together, so the live name never goes missing. A
    # rename needs the database to have no other sessions.
    run_psql postgres -v live="$DB_NAME" -v old="$OLD_DB" -v new="$NEW_DB" > /dev/null <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
WHERE datname IN (:'live', :'new') AND pid <> pg_backend_pid();
BEGIN;
ALTER DATABASE :"live" RENAME TO :"old";
ALTER DATABASE :"new" RENAME TO :"live";
COMMIT;
SQL
else
    run_psql postgres -v live="$DB_NAME" -v new="$NEW_DB" \
        <<< 'ALTER DATABASE :"new" RENAME TO :"live";'
fi
trap - EXIT

echo "Restore complete: $records phenopackets, schema version $new_revision."
if [ "$old_exists" = true ]; then
    echo "The previous database is kept as $OLD_DB. Once you have checked the result, drop it with:"
    echo "  docker exec $DB_CONTAINER dropdb -U $DB_USER $OLD_DB"
fi
if [ -n "$STOPPED_API" ]; then
    if [ "$new_revision" = "$old_revision" ]; then
        docker start "$STOPPED_API" > /dev/null \
            || die "The data is restored, but $STOPPED_API did not start; start it by hand"
        echo "Restarted $STOPPED_API."
    else
        echo "The backup has another schema version (was: ${old_revision:-none}), so"
        echo "$STOPPED_API stays stopped. Start the stack with 'make docker-npm-bg' or"
        echo "'make dev-up', which runs the pending migrations first."
    fi
fi
