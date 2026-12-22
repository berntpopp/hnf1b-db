# shellcheck shell=bash
# docker/db_common.sh - shared helpers for backup.sh and restore.sh (sourced).

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

die() {
    echo "ERROR: $*" >&2
    exit 1
}

# Read one key from a Compose env file without executing the file. Sourcing it
# would run any `$(...)` in a password and export every production secret.
read_env_value() {
    local key="$1" file="$2" value
    value="$(sed -n "s/^[[:space:]]*\\(export[[:space:]]\\{1,\\}\\)\\{0,1\\}${key}=//p" "$file" | tail -n 1)"
    value="${value%$'\r'}"
    case "$value" in
        \"*\"*) value="${value#\"}"; value="${value%%\"*}" ;;
        \'*\'*) value="${value#\'}"; value="${value%%\'*}" ;;
        *)
            value="${value%%[[:space:]]#*}"
            value="${value%"${value##*[![:space:]]}"}"
            ;;
    esac
    printf '%s' "$value"
}

# Set DB_CONTAINER, DB_USER and DB_NAME.
# Precedence: process environment, then the env file, then the Compose default.
load_db_config() {
    local default_env_file="$ROOT_DIR/.env.docker"
    local env_file="${ENV_FILE:-$default_env_file}"
    local file_user="" file_db=""
    if [ -f "$env_file" ]; then
        file_user="$(read_env_value POSTGRES_USER "$env_file")"
        file_db="$(read_env_value POSTGRES_DB "$env_file")"
    elif [ -n "${ENV_FILE:-}" ]; then
        die "ENV_FILE does not exist: $env_file"
    fi
    DB_CONTAINER="${DB_CONTAINER:-hnf1b_db}"
    DB_USER="${POSTGRES_USER:-${file_user:-hnf1b_user}}"
    DB_NAME="${POSTGRES_DB:-${file_db:-hnf1b_phenopackets}}"
}

print_db_config() {
    echo "  Container: $DB_CONTAINER"
    echo "  Database:  $DB_NAME"
    echo "  User:      $DB_USER"
}

# Read a custom-format dump on stdin from start to end. `pg_restore --list`
# alone reads only the table of contents and misses a truncated file.
read_whole_dump() {
    docker exec -i "$DB_CONTAINER" pg_restore --file=/dev/null
}
