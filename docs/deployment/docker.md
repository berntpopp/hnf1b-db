# Docker Deployment Guide

How to run HNF1B-db with Docker Compose, on a development machine and in
production behind Nginx Proxy Manager (NPM).

- [Services](#services)
- [Prerequisites](#prerequisites)
- [Run the full stack locally](#run-the-full-stack-locally)
- [Run in production](#run-in-production)
- [Configuration](#configuration)
- [What happens at start-up](#what-happens-at-start-up)
- [Import and sync data](#import-and-sync-data)
- [Backup and restore](#backup-and-restore)
- [MCP server](#mcp-server)
- [Troubleshooting](#troubleshooting)

## Services

| Service | Image | Port in the container | Purpose |
|---|---|---|---|
| `hnf1b_db` | `pgvector/pgvector:pg15` | 5432 | PostgreSQL with the `vector` extension |
| `hnf1b_cache` | `redis:7-alpine` | 6379 | Cache and rate limits |
| `hnf1b_migrate` | `backend/` | - | Runs `alembic upgrade head` once, then exits |
| `hnf1b_api` | `backend/` | 8000 | REST API; starts after the migration succeeded |
| `hnf1b_frontend` | `frontend/` | 8080 (local stack: 80) | nginx with the web app; forwards `/api/` to the API |
| `hnf1b_mcp` | `mcp/` | 8788 | Read-only MCP server for AI clients |

In production the containers have the suffix `_npm` (`hnf1b_api_npm`), except the
database and the cache. The service names above work as host names in both cases.

The volumes `hnf1b_postgres_data` and `hnf1b_redis_data` hold all data. The local
and the production stack use the same two volumes, so do not run both on one host.

## Prerequisites

- Docker Engine with Docker Compose **2.24.4 or newer** (`docker compose version`).
  Older versions cannot read the production overlay.
- 4 GB of memory and 10 GB of disk space
- Outbound HTTPS to Ensembl and NCBI for the data syncs

## Run the full stack locally

```bash
cp .env.docker.example .env.docker
$EDITOR .env.docker      # set ENVIRONMENT=development and ADMIN_PASSWORD
make dev-up              # build and start everything
make dev-logs            # follow the logs
make dev-down            # stop; the data stays
```

Without `ENVIRONMENT=development` the API applies its production checks and
refuses to start without SMTP settings and real secrets.

| Service | Address |
|---|---|
| Web app | http://localhost:3000 |
| API and its documentation | http://localhost:8000/api/v2/docs |
| MCP server | http://localhost:8788/health |
| PostgreSQL | localhost:5433 |
| Redis | localhost:6380 |

The ports listen on `127.0.0.1` only (`HOST_BIND_IP`).

`make clean-all` stops the stack and deletes its database. It asks first, and it
refuses on a host that has the production containers.

For daily development, `make hybrid-up` starts only PostgreSQL and Redis; the
[README](../../README.md#quick-start) shows how to run the apps next to them.

## Run in production

1. Create the networks, once:

   ```bash
   docker network create npm_default      # the network NPM uses
   docker network create hnf1b_internal
   ```

2. Create `.env.docker` from `.env.docker.example` and set the
   [required values](#configuration).

3. Check the configuration and start:

   ```bash
   python3 docker/tests/check_prod_config.py   # no published port, no leaked secret
   make docker-npm-bg
   make docker-health
   ```

4. Add the proxy hosts in NPM, each with an SSL certificate and *Force SSL*:

   | Domain | Forward to | Notes |
   |---|---|---|
   | `hnf1b.org`, `www.hnf1b.org` | `http://hnf1b_frontend:8080` | Serves the web app and the API under `/api/` |
   | `mcp.hnf1b.org` | `http://hnf1b_mcp:8788` | See [MCP server](#mcp-server) |
   | `api.hnf1b.org` (optional) | `http://hnf1b_api:8000` | For API clients outside the browser |

The web app must call the API on its own host, which is the default
(`VITE_API_URL=/api/v2`). With a separate API host the browser hides the CSRF
cookie from the page, so a reload or an expired token logs the user out. If you
must use a separate host, also set `CSRF_COOKIE_DOMAIN` (see
[Configuration](#configuration)). `VITE_API_URL` is built into the image: rebuild the frontend after a
change.

The production overlay (`docker/docker-compose.npm.yml`) publishes no ports. It
runs the application containers as a non-root user with a read-only file system,
drops capabilities and sets CPU and memory limits.

To update, take a [backup](#backup-and-restore), check out the new version and run
`make docker-npm-bg` again. The migration service runs first; if it fails, the API
does not start.

## Configuration

`.env.docker.example` documents every variable. These have no usable default:

| Variable | Value |
|---|---|
| `POSTGRES_PASSWORD` | Read only when the database volume is created. A later change here does not change the password in the database. |
| `JWT_SECRET` | At least 32 characters, from `openssl rand -hex 32`. Changing it logs everyone out. |
| `ADMIN_PASSWORD` | Password of the first administrator |
| `SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD` | Mail server. Production requires `EMAIL_BACKEND=smtp`. |
| `CORS_ORIGINS` | Public addresses of the web app |

Outside `ENVIRONMENT=development` the API refuses to start if:

- `JWT_SECRET` is a placeholder (`CHANGE_ME...`) or has fewer than 32 characters
- `ADMIN_PASSWORD` is empty, a placeholder or a common value such as `admin` or `password`
- `AUTH_COOKIE_SECURE` is not `true`
- `ENABLE_DEV_AUTH` or `ALLOW_REDIS_FALLBACK` is `true`
- `ENVIRONMENT=production` and `EMAIL_BACKEND` is not `smtp`

Two optional variables concern the network:

| Variable | Set it when |
|---|---|
| `TRUSTED_PROXY_IPS` | The API port is reachable from outside the server. Only these proxies may state the client address that the rate limits use. Unset, all private addresses are trusted, which is right while only containers reach the API. |
| `CSRF_COOKIE_DOMAIN` | The web app uses a separate API host. Set the shared parent domain. |

`ADMIN_USERNAME`, `ADMIN_EMAIL` and `ADMIN_PASSWORD` create the account on the
first start. Later starts never change an existing account. To recover a lost
administrator login, set the new password in `.env.docker`, recreate the API
container with `make docker-npm-bg` and run:

```bash
docker exec hnf1b_api_npm python scripts/create_admin_user.py --reset
```

This sets the password, restores the administrator role, unlocks and reactivates
the account, and ends its sessions.

## What happens at start-up

1. `hnf1b_migrate` applies pending database migrations and exits.
2. `hnf1b_api` creates missing reference data: the GRCh38 assembly and the HNF1B
   gene, transcript, exons and protein domains.
3. It creates the administrator account if it does not exist.
4. Only with `ENABLE_DATA_IMPORT=true`: it imports the individuals if the database
   is empty, then fetches missing publication metadata (PubMed), variant
   annotations (Ensembl VEP) and chr17q12 genes (Ensembl).
5. It starts the API server.

A failure in steps 2 to 4 is logged as a warning and does not stop the API, so
check the log after a first start.

## Import and sync data

The import of individuals reads a pinned local snapshot, never Google Sheets
directly. It is off unless `SOURCE_IMPORT_ENABLED=true` and all other
`SOURCE_IMPORT_*` variables in `.env.docker` are set.

| Data | Production container | Local backend |
|---|---|---|
| Individuals | `make docker-import-full` | `make phenopackets-migrate` |
| Publication metadata (PubMed) | `make docker-publications-sync` | `make publications-sync` |
| Variant annotations (VEP) | `make docker-variants-sync` | `make variants-sync` |
| Reference data | `make docker-reference-init` | `make reference-init` |
| chr17q12 genes (Ensembl) | `make docker-genes-sync` | `make genes-sync` |
| Publication full text for search | - | `make publications-backfill` |

`make docker-import-full-with-sync` runs the import and all syncs, and stops at the
first failure. The syncs fetch what is missing, so they are safe to repeat.

Administrators can also start the syncs in the web app under `/admin`, or through
the API:

```bash
curl -X POST https://hnf1b.org/api/v2/admin/sync/publications \
  -H "Authorization: Bearer <token>"
# also: /admin/sync/variants, /admin/sync/genes, /admin/sync/reference/init
```

## Backup and restore

```bash
make docker-db-backup                                        # writes backups/hnf1b_backup_<date>.dump
make docker-db-restore FILE=backups/hnf1b_backup_<date>.dump
```

The backup is written, read back in full and only then given its final name. The
last 7 dumps are kept (`BACKUP_KEEP`); a failed run deletes nothing. Copy the dumps
to another machine: they contain password hashes and unpublished curation data.

The restore asks first. It loads the dump into a new database and swaps it in only
if every statement succeeded; the API is stopped just for the swap. The previous
database stays on the server as `<name>_before_<timestamp>` until you delete it with
the command that the script prints. If the restored schema is from another version,
the API stays stopped and the script says what to run.

Backups from older versions (`hnf1b_backup_*.sql.gz`) can still be restored and are
never deleted automatically.

## MCP server

In NPM, forward `mcp.hnf1b.org` to `http://hnf1b_mcp:8788` and add this under
*Advanced*, so that streamed responses are not held back:

```nginx
proxy_buffering off;
proxy_read_timeout 300s;
proxy_send_timeout 300s;
```

The server itself rejects browser origins that are not in
`HNF1B_MCP_ALLOWED_ORIGINS`. It limits each client to 5 requests per second and takes
the client address from the proxy only if the proxy is in
`HNF1B_MCP_TRUSTED_PROXIES`. The `make docker-npm*` targets fill in the range of the
NPM network. If you call `docker compose` yourself, set the variable in
`.env.docker`, or everyone behind the proxy shares one limit. The container receives only the variables that the production overlay
names, never the database or JWT secrets.

```bash
curl https://mcp.hnf1b.org/health     # {"status": "ok"}
```

To use it from Claude, add `https://mcp.hnf1b.org/mcp` as a custom connector under
*Settings → Connectors*. See the [MCP README](../../mcp/README.md) for the tools.

## Troubleshooting

```bash
make docker-health                    # state of every container (local and production)
make docker-logs-api                  # production; for the local stack: make dev-logs
curl http://localhost:8000/health     # local; in production: https://hnf1b.org/api/v2/docs
```

**The API container restarts.** Its log names the setting that the start-up checks
refused. Most often this is a placeholder, a short `JWT_SECRET` or a missing SMTP
value.

**`hnf1b_migrate` failed.** The API does not start. Read its log with
`docker logs hnf1b_migrate_npm` (locally `hnf1b_migrate`), fix the cause and start
the stack again.

**Password authentication failed for the database.** The volume was created with
another `POSTGRES_PASSWORD`. Use that one, or change it in the database with
`ALTER USER`.

**The database is empty after the first start.** The import is off by default. See
[Import and sync data](#import-and-sync-data).

**The VEP sync reports errors 500 or 503.** Ensembl is unavailable. Repeat the sync
later; annotations that are already stored are kept.

## See also

- [Updating reference annotations](../admin/update-annotations.md)
- [API reference](../api/README.md)
