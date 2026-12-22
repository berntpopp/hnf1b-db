#!/usr/bin/env bash
# Smoke test for docker/backup.sh and docker/restore.sh against a real
# PostgreSQL container.
#
# Usage: docker/tests/backup_restore_smoke.sh
#   DB_CONTAINER   Container to use. Unset: start a throwaway one and remove it.
#   POSTGRES_USER  Superuser in that container (default: hnf1b_user)
#
# Only databases named hnf1b_smoke_<pid>* are created and dropped.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP="$HERE/../backup.sh"
RESTORE="$HERE/../restore.sh"

WORK="$(mktemp -d)"
export POSTGRES_USER="${POSTGRES_USER:-hnf1b_user}"
export POSTGRES_DB="hnf1b_smoke_$$"
export BACKUP_DIR="$WORK/backups"
export API_CONTAINER="hnf1b_smoke_no_api"
unset ENV_FILE BACKUP_KEEP
LIVE_DB="$POSTGRES_DB"
STARTED_CONTAINER=""

sql() {
    local database="$1"
    shift
    docker exec -i "$DB_CONTAINER" \
        psql -X -q -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$database" "$@"
}

list_databases() {
    sql postgres <<< "SELECT datname FROM pg_database WHERE datname LIKE '${LIVE_DB}%' ORDER BY 1;"
}

cleanup() {
    local status=$? database
    trap - EXIT
    if [ -n "$STARTED_CONTAINER" ]; then
        docker rm -f "$STARTED_CONTAINER" > /dev/null || true
    else
        for database in $(list_databases); do
            sql postgres <<< "DROP DATABASE \"$database\" WITH (FORCE);" || true
        done
    fi
    rm -rf -- "$WORK"
    exit "$status"
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    cat "$WORK/output" >&2 2>/dev/null || true
    exit 1
}
pass() { echo "ok: $*"; }

expect_success() { "$@" > "$WORK/output" 2>&1 < /dev/null || fail "expected success: $*"; }
expect_failure() {
    if "$@" > "$WORK/output" 2>&1 < /dev/null; then fail "expected failure: $*"; fi
}
files_in_backup_dir() { find "$BACKUP_DIR" -mindepth 1 -printf '%f\n' | sort; }
live_state() {
    sql "$LIVE_DB" <<< "SELECT string_agg(username || '=' || role, ',' ORDER BY username) FROM users;"
}

if [ -z "${DB_CONTAINER:-}" ]; then
    STARTED_CONTAINER="$(docker run -d --rm -e POSTGRES_USER="$POSTGRES_USER" \
        -e POSTGRES_PASSWORD=smoke pgvector/pgvector:pg15)"
    DB_CONTAINER="$STARTED_CONTAINER"
    # The image restarts the server once during its first start, so wait on TCP,
    # which only the final server listens on.
    for _ in $(seq 60); do
        docker exec "$DB_CONTAINER" pg_isready -q -h 127.0.0.1 -U "$POSTGRES_USER" && break
        sleep 1
    done
fi
export DB_CONTAINER

sql postgres <<< "CREATE DATABASE \"$LIVE_DB\";"
sql "$LIVE_DB" <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY);
INSERT INTO alembic_version VALUES ('smoke0000001');
CREATE TABLE users (username text PRIMARY KEY, role text NOT NULL);
INSERT INTO users VALUES ('alice', 'admin'), ('bob', 'curator');
CREATE TABLE phenopackets (id serial PRIMARY KEY, phenopacket jsonb NOT NULL);
INSERT INTO phenopackets (phenopacket)
SELECT jsonb_build_object('id', g, 'note', E'line\nbreak ' || md5(g::text))
FROM generate_series(1, 5000) g;
CREATE FUNCTION multi_line() RETURNS int LANGUAGE sql AS $$
  SELECT 1
$$;
SQL
ORIGINAL="alice=admin,bob=curator"

# --- backup ------------------------------------------------------------------
expect_success "$BACKUP"
dump="$BACKUP_DIR/$(files_in_backup_dir)"
[[ "$dump" == *.dump ]] || fail "expected exactly one .dump file, got: $dump"
pass "backup writes one verified dump"

for day in 01 02 03 04 05 06 07 08; do
    cp "$dump" "$BACKUP_DIR/hnf1b_backup_202001${day}_000000.dump"
done
echo "unverified" > "$BACKUP_DIR/hnf1b_backup_20190101_000000.sql.gz"
before="$(files_in_backup_dir)"
for _ in 1 2 3; do
    POSTGRES_DB="${LIVE_DB}_missing" expect_failure "$BACKUP"
done
[ "$(files_in_backup_dir)" = "$before" ] || fail "a failed backup changed the backup directory"
pass "a failed backup exits non-zero and touches nothing"

sql postgres <<< "CREATE DATABASE \"${LIVE_DB}_empty\";"
POSTGRES_DB="${LIVE_DB}_empty" expect_failure "$BACKUP"
[ "$(files_in_backup_dir)" = "$before" ] || fail "an empty database replaced a backup"
pass "a database without data is not accepted as a backup"

sleep 1 # the file name has one-second resolution
expect_success "$BACKUP"
[ "$(find "$BACKUP_DIR" -name '*.dump' | wc -l)" = 7 ] || fail "expected 7 dumps after pruning"
[ -f "$dump" ] || fail "pruning removed a recent dump"
[ ! -e "$BACKUP_DIR/hnf1b_backup_20200103_000000.dump" ] || fail "pruning kept an old dump"
[ -f "$BACKUP_DIR/hnf1b_backup_20190101_000000.sql.gz" ] || fail "pruning removed an old-format backup"
pass "a good backup prunes the oldest dumps only"

printf 'POSTGRES_DB="%s"\r\nPOSTGRES_USER=%s # comment\n' "$LIVE_DB" "$POSTGRES_USER" > "$WORK/env"
sleep 1
expect_success env -u POSTGRES_DB -u POSTGRES_USER ENV_FILE="$WORK/env" "$BACKUP"
pass "database name and user are read from the env file"

# --- restore -----------------------------------------------------------------
damage() {
    sql "$LIVE_DB" <<< "DELETE FROM users WHERE username = 'alice';
        UPDATE users SET role = 'viewer';
        INSERT INTO users VALUES ('mallory', 'admin');"
}
DAMAGED="bob=viewer,mallory=admin"
damage

head -c 20000 "$dump" > "$WORK/truncated.dump"
docker exec "$DB_CONTAINER" pg_dump -U "$POSTGRES_USER" -d "$LIVE_DB" | gzip > "$WORK/current.sql.gz"
gzip -dc "$WORK/current.sql.gz" | sed -n '1,40p' | gzip > "$WORK/cut.sql.gz"
gzip -dc "$WORK/current.sql.gz" | sed 's/^CREATE TABLE public.users/SELECT broken;\n&/' | gzip > "$WORK/broken.sql.gz"
: | gzip > "$WORK/empty.sql.gz"
databases="$(list_databases)"
for file in truncated.dump cut.sql.gz broken.sql.gz empty.sql.gz missing.dump; do
    expect_failure "$RESTORE" --yes "$WORK/$file"
    ! grep -q "Restore complete" "$WORK/output" || fail "$file reported success"
    [ "$(live_state)" = "$DAMAGED" ] || fail "$file changed the live database"
    [ "$(list_databases)" = "$databases" ] || fail "$file left a database behind"
done
expect_failure "$RESTORE" "$dump" # no terminal to confirm on
[ "$(live_state)" = "$DAMAGED" ] || fail "an unconfirmed restore ran"
pass "a bad or unconfirmed restore fails and changes nothing"

# An open session must not block the swap.
docker exec "$DB_CONTAINER" psql -U "$POSTGRES_USER" -d "$LIVE_DB" -c "SELECT pg_sleep(60)" > /dev/null 2>&1 &
expect_success "$RESTORE" --yes "$dump"
[ "$(live_state)" = "$ORIGINAL" ] || fail "restored data differs: $(live_state)"
[ "$(sql "$LIVE_DB" <<< "SELECT count(*) FROM phenopackets;")" = 5000 ] || fail "rows are missing"
kept="$(list_databases | grep '_before_')"
[ "$(sql "$kept" <<< "SELECT count(*) FROM users;")" = 2 ] || fail "the previous database was not kept"
pass "restore replaces all data and keeps the previous database"

# Backups from the old script: plain SQL, with the CRLF its TTY added.
docker exec "$DB_CONTAINER" pg_dump -U "$POSTGRES_USER" -d "$LIVE_DB" \
    | sed 's/$/\r/' | gzip > "$WORK/legacy.sql.gz"
damage
sleep 1
expect_success "$RESTORE" --yes "$WORK/legacy.sql.gz"
[ "$(live_state)" = "$ORIGINAL" ] || fail "legacy restore differs: $(live_state)"
[ "$(sql "$LIVE_DB" <<< "SELECT count(*) FROM pg_proc WHERE proname = 'multi_line' AND prosrc LIKE E'%\r%';")" = 0 ] \
    || fail "carriage returns leaked into the restored schema"
pass "an old .sql.gz backup restores"

echo "All backup and restore checks passed."
