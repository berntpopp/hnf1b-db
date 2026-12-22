.PHONY: help install dev test lint format typecheck server clean reset check \
        hybrid-up hybrid-down dev-up dev-down dev-logs backend frontend status clean-all \
        db-migrate db-upgrade db-reset db-init db-create-admin dev-seed-users \
        phenopackets-migrate phenopackets-migrate-dry \
        publications-sync publications-sync-dry publications-sync-test \
        publications-backfill publications-backfill-dry publications-backfill-test publications-backfill-embeddings \
        variants-sync variants-sync-dry variants-sync-test \
        reference-init genes-sync genes-sync-dry genes-sync-test \
        openapi-types openapi-types-check \
        ci ci-static ci-hygiene ci-backend-static ci-mcp ci-frontend-static ci-docker \
        docker-build docker-npm docker-npm-bg docker-down docker-logs docker-logs-api docker-logs-frontend \
        docker-clean docker-health docker-ps \
        docker-db-migrate docker-db-init docker-db-backup docker-db-restore docker-shell-api docker-shell-db \
        docker-import-full docker-import-full-with-sync docker-publications-sync docker-variants-sync \
        docker-reference-init docker-genes-sync

# Docker Compose v2. The standalone binary is only a fallback: where both exist
# it is often the old v1, which cannot read these files.
DOCKER_COMPOSE := $(shell if docker compose version >/dev/null 2>&1; then echo "docker compose"; else echo "docker-compose"; fi)

# Docker compose file paths
COMPOSE_BASE := docker/docker-compose.yml
COMPOSE_NPM := docker/docker-compose.npm.yml
COMPOSE_DEV := docker/docker-compose.dev.yml
ENV_FILE := .env.docker

# The base stack for commands that start nothing (logs, ps, down). Compose
# refuses the file without JWT_SECRET, so without an env file give it a dummy.
COMPOSE_LOCAL = $(if $(wildcard $(ENV_FILE)),$(DOCKER_COMPOSE) --env-file $(ENV_FILE),JWT_SECRET=unused $(DOCKER_COMPOSE)) -f $(COMPOSE_BASE)

# Run a command in the running API container, production (hnf1b_api_npm) or not.
define api_exec
	@API_CONTAINER=$$(docker ps --format '{{.Names}}' | grep -E '^hnf1b_api(_npm)?$$' | head -1); \
	if [ -z "$$API_CONTAINER" ]; then echo "Error: No API container running"; exit 1; fi; \
	echo "Using container: $$API_CONTAINER"; \
	docker exec $(2) "$$API_CONTAINER" $(1)
endef

help:  ## Show this help message
	@echo "╔════════════════════════════════════════════════════════════════╗"
	@echo "║     HNF1B Database - Full Stack Development Commands          ║"
	@echo "╚════════════════════════════════════════════════════════════════╝"
	@echo ""
	@echo "🚀 HYBRID DEVELOPMENT (Recommended):"
	@echo "  make hybrid-up       - Start DB/Redis in Docker, run backend/frontend locally"
	@echo "  make hybrid-down     - Stop hybrid mode services"
	@echo "  make backend         - Run backend locally (after hybrid-up)"
	@echo "  make frontend        - Run frontend locally (after hybrid-up)"
	@echo ""
	@echo "🐳 FULL DOCKER DEVELOPMENT:"
	@echo "  make dev-up          - Start full stack in Docker (with ports)"
	@echo "  make dev-down        - Stop all Docker services"
	@echo "  make dev-logs        - Show Docker logs"
	@echo ""
	@echo "🔧 BACKEND COMMANDS:"
	@echo "  make install         - Install backend dependencies"
	@echo "  make dev             - Install backend, frontend and mcp dependencies"
	@echo "  make server          - Start backend development server"
	@echo "  make test            - Run backend tests"
	@echo "  make lint            - Lint backend code"
	@echo "  make format          - Format backend code"
	@echo "  make typecheck       - Run type checking"
	@echo "  make check           - Run all checks (lint + typecheck + test)"
	@echo "  make ci-static       - All static CI gates, ~30 s (also the pre-push hook)"
	@echo "  make ci              - ci-static + backend tests (needs hybrid-up)"
	@echo ""
	@echo "🗄️ DATABASE:"
	@echo "  make db-init         - Initialize database (migrations + admin user)"
	@echo "  make db-create-admin - Create admin user"
	@echo "  make db-migrate      - Create new migration"
	@echo "  make db-upgrade      - Apply migrations"
	@echo "  make db-reset        - Drop and recreate the local development database (asks first)"
	@echo "  make phenopackets-migrate      - Import the pinned source snapshot (needs SOURCE_IMPORT_*)"
	@echo "  make phenopackets-migrate-dry  - Write 20 individuals to a JSON file, no database"
	@echo "  make publications-sync         - Sync publication metadata from PubMed"
	@echo "  make variants-sync             - Sync variant annotations from VEP"
	@echo "  make reference-init            - Initialize reference data (GRCh38 + HNF1B)"
	@echo "  make genes-sync                - Sync chr17q12 region genes from Ensembl"
	@echo ""
	@echo "📊 MONITORING:"
	@echo "  make status          - Show system status"
	@echo ""
	@echo "🧹 CLEANUP:"
	@echo "  make clean           - Remove backend cache files"
	@echo "  make reset           - Recreate the backend virtual environment"
	@echo "  make clean-all       - Stop Docker services and DELETE their data (asks first)"
	@echo ""
	@echo "🐋 DOCKER PRODUCTION (NPM):"
	@echo "  make docker-build    - Build production Docker images"
	@echo "  make docker-npm      - Start NPM production mode (foreground)"
	@echo "  make docker-npm-bg   - Start NPM production mode (background)"
	@echo "  make docker-down     - Stop all containers (preserves data)"
	@echo "  make docker-logs     - View container logs"
	@echo "  make docker-health   - Check container health"
	@echo "  make docker-clean    - Clean up (preserves volumes)"
	@echo ""
	@echo "💾 DOCKER DATABASE:"
	@echo "  make docker-db-migrate - Run migrations in Docker"
	@echo "  make docker-db-backup  - Backup database (verified, keeps the last 7)"
	@echo "  make docker-db-restore FILE=backups/<name>.dump - Restore a backup"
	@echo "  make docker-import-full - Import the pinned source snapshot (needs SOURCE_IMPORT_*)"
	@echo ""

install:  ## Install dependencies
	cd backend && uv sync

dev:  ## Install backend, frontend and mcp dependencies including dev and test groups
	cd backend && uv sync --group dev --group test
	cd mcp && uv sync --group dev
	cd frontend && npm ci

test:  ## Run backend tests (excluding benchmarks and live-network guards)
	$(MAKE) -C backend test

lint:  ## Run linting (ruff)
	cd backend && uv run --group dev --group test ruff check .

format:  ## Format code (ruff)
	cd backend && uv run ruff format .
	cd backend && uv run ruff check --fix .

typecheck:  ## Run type checking (mypy)
	cd backend && uv run --group dev --group test mypy app/ migration/

# Pinned so that a new generator release cannot fail the drift check.
OPENAPI_TYPESCRIPT := npx --yes openapi-typescript@7.13.0 mcp/contract/openapi.snapshot.json

openapi-types:  ## Generate TypeScript types from OpenAPI schema
	$(OPENAPI_TYPESCRIPT) -o frontend/src/api/schema.d.ts

openapi-types-check:  ## Fail if the committed TypeScript types are stale
	@$(OPENAPI_TYPESCRIPT) --check -o frontend/src/api/schema.d.ts \
	  || { echo "frontend/src/api/schema.d.ts is stale: run 'make openapi-types' and commit it"; exit 1; }

server:  ## Start development server
	cd backend && uv run python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Hybrid Development Commands (Services in Docker, Apps local)
hybrid-up:  ## Start PostgreSQL and Redis services in Docker
	$(DOCKER_COMPOSE) -f $(COMPOSE_DEV) up -d
	@echo ""
	@echo "✅ Services started!"
	@echo ""
	@echo "Next steps:"
	@echo "  Terminal 1: make backend   # Start backend on http://localhost:8000"
	@echo "  Terminal 2: make frontend  # Start frontend on http://localhost:5173"
	@echo ""

hybrid-down:  ## Stop PostgreSQL and Redis services
	$(DOCKER_COMPOSE) -f $(COMPOSE_DEV) down

# Full Docker Development Commands
dev-up:  ## Start full stack in Docker (with ports exposed). Needs .env.docker (see .env.docker.example; set ENVIRONMENT=development).
	@test -f $(ENV_FILE) || { echo "❌ $(ENV_FILE) not found. Run: cp .env.docker.example $(ENV_FILE) and set ENVIRONMENT=development + ADMIN_PASSWORD"; exit 1; }
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) --env-file $(ENV_FILE) up -d --build
	@echo ""
	@echo "✅ Full stack started!"
	@echo "  Frontend: http://localhost:3000"
	@echo "  Backend API: http://localhost:8000"
	@echo "  API Docs: http://localhost:8000/api/v2/docs"
	@echo "  MCP: http://localhost:8788/health"
	@echo ""

dev-down:  ## Stop all Docker services (preserves volumes)
	$(COMPOSE_LOCAL) down

dev-logs:  ## Show Docker logs
	$(COMPOSE_LOCAL) logs -f

# Component Commands
backend:  ## Run backend locally
	cd backend && make server

frontend:  ## Run frontend locally
	cd frontend && make dev

# Status Command
status:  ## Show system status
	@echo "=== System Status ==="
	@echo ""
	@echo "Docker Containers:"
	@-$(COMPOSE_LOCAL) ps
	@-$(DOCKER_COMPOSE) -f $(COMPOSE_DEV) ps
	@echo ""
	@echo "Backend Status:"
	@curl -sf http://localhost:8000/health && echo || echo "Backend not running or not healthy"
	@echo ""
	@echo "Frontend Status:"
	@curl -sf -o /dev/null http://localhost:5173 && echo "Frontend running on port 5173" || echo "Frontend not running"

# Database Migration Commands
db-migrate:  ## Create new Alembic migration (usage: make db-migrate MESSAGE="description")
	cd backend && uv run alembic revision --autogenerate -m "$(MESSAGE)"

db-upgrade:  ## Apply pending database migrations
	cd backend && uv run alembic upgrade head

db-reset:  ## Drop and recreate the local development database (asks first)
	$(MAKE) -C backend db-reset

db-init:  ## Initialize database (run migrations + create admin user)
	cd backend && make db-init

db-create-admin:  ## Create admin user
	cd backend && make db-create-admin

dev-seed-users:  ## Seed dev-mode admin, curator A/B, legacy curator, and viewer fixtures
	@$(MAKE) -C backend dev-seed-users

# Curation import. Reads a pinned local snapshot and needs the SOURCE_IMPORT_*
# settings; see docs/deployment/docker.md.
phenopackets-migrate:  ## Import the pinned source snapshot as phenopackets
	cd backend && uv run python -m migration.direct_sheets_to_phenopackets

phenopackets-migrate-dry:  ## Project 20 individuals into a JSON file without changing the database
	cd backend && uv run python -m migration.direct_sheets_to_phenopackets --test --dry-run

# Publication Metadata Sync Commands
publications-sync:  ## Sync all publication metadata from PubMed
	cd backend && uv run python scripts/sync_publication_metadata.py

publications-sync-dry:  ## Dry run - shows what would be fetched without changes
	cd backend && uv run python scripts/sync_publication_metadata.py --dry-run

publications-sync-test:  ## Sync first 10 publications (for testing)
	cd backend && uv run python scripts/sync_publication_metadata.py --limit 10

publications-backfill:  ## Backfill abstracts + open-access full-text passages
	cd backend && uv run python scripts/backfill_publications.py

publications-backfill-dry:  ## Dry run - shows which publications would be backfilled
	cd backend && uv run python scripts/backfill_publications.py --dry-run

publications-backfill-test:  ## Backfill first 10 publications (for testing)
	cd backend && uv run python scripts/backfill_publications.py --limit 10

publications-backfill-embeddings:  ## Backfill full text AND embeddings (needs sentence-transformers)
	cd backend && uv run python scripts/backfill_publications.py --embeddings

# Variant Annotation Sync Commands (Fetch VEP annotations for unique variants)
variants-sync:  ## Sync all variant annotations from VEP
	cd backend && uv run python scripts/sync_variant_annotations.py

variants-sync-dry:  ## Dry run - shows what would be fetched without changes
	cd backend && uv run python scripts/sync_variant_annotations.py --dry-run

variants-sync-test:  ## Sync first 10 variants (for testing)
	cd backend && uv run python scripts/sync_variant_annotations.py --limit 10

# Reference Data Sync Commands (Initialize genome + genes)
reference-init:  ## Initialize reference data (GRCh38 + HNF1B gene + transcript + domains)
	cd backend && uv run python scripts/sync_reference_data.py --init

genes-sync:  ## Sync all chr17q12 region genes from Ensembl
	cd backend && uv run python scripts/sync_reference_data.py --genes

genes-sync-dry:  ## Dry run - shows what would be synced without changes
	cd backend && uv run python scripts/sync_reference_data.py --genes --dry-run

genes-sync-test:  ## Sync first 10 genes (for testing)
	cd backend && uv run python scripts/sync_reference_data.py --genes --limit 10

check: lint typecheck test  ## Run all checks (lint, typecheck, test)

# --- Local-first gates -------------------------------------------------------
# CI calls these same targets, so a green `make ci-static` locally means the
# static CI steps pass. The pre-push hook runs ci-static (bypass: --no-verify).
ci-static:  ## Every static CI gate for backend, mcp, frontend + hygiene (~30 s, no DB)
	$(MAKE) -j4 --output-sync=target ci-hygiene ci-backend-static ci-mcp ci-frontend-static

ci: ci-static  ## ci-static + backend test suite (needs `make hybrid-up`); E2E/Docker stay in CI
	cd backend && uv run pytest -n auto --dist loadgroup -m "not benchmark and not network"

ci-hygiene:
	uvx pre-commit run --all-files --show-diff-on-failure

ci-backend-static:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy app/ migration/

ci-mcp:
	cd mcp && uv run ruff check . && uv run ruff format --check . && uv run mypy src/ \
	  && uv run pytest -n auto -q -m "not smoke and not live"

ci-frontend-static:
	cd frontend && npm run lint:check \
	  && npx prettier --check "{src,tests}/**/*.{js,jsx,vue,json,css,scss,md}" \
	  && npx vitest run --coverage --maxWorkers=4
	$(MAKE) openapi-types-check

ci-docker:  ## Production compose guards + backup/restore smoke test (needs Docker)
	python3 docker/tests/check_prod_config.py
	docker/tests/backup_restore_smoke.sh

clean:  ## Remove backend cache files (keeps the virtual environment)
	$(MAKE) -C backend clean

clean-all:  ## Stop Docker services and DELETE their data volumes (asks first)
	@if docker ps --all --format '{{.Names}}' | grep -Eq '^hnf1b_.*_npm$$'; then \
	  echo "Refusing: this host has the production stack, which uses the same data volumes."; exit 1; fi
	@echo "WARNING: This stops the local Docker services and deletes their databases!"
	@read -p "Are you sure? [y/N] " confirm && [ "$$confirm" = "y" ]
	$(COMPOSE_LOCAL) down -v
	$(DOCKER_COMPOSE) -f $(COMPOSE_DEV) down -v

reset:  ## Recreate the backend virtual environment
	$(MAKE) -C backend reset

# ============================================
# Docker Production Targets (NPM)
# ============================================

# The MCP server believes a client address only from the proxy's own range. Take
# that range from the NPM network unless the operator set one.
env_value = $(shell bash -c '. docker/db_common.sh && read_env_value $(1) "$(ENV_FILE)"' 2>/dev/null)
NPM_NETWORK = $(or $(NPM_SHARED_NETWORK_NAME),$(call env_value,NPM_SHARED_NETWORK_NAME),npm_default)
NPM_SUBNETS = $(shell docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}} {{end}}' '$(NPM_NETWORK)' 2>/dev/null)
comma := ,
empty :=
MCP_PROXY_ENV = $(if $(HNF1B_MCP_TRUSTED_PROXIES)$(call env_value,HNF1B_MCP_TRUSTED_PROXIES),,HNF1B_MCP_TRUSTED_PROXIES='$(subst $(empty) $(empty),$(comma),$(strip $(NPM_SUBNETS)))')

docker-build:  ## Build production Docker images
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) build

docker-npm:  ## Start NPM production mode (foreground)
	$(MCP_PROXY_ENV) $(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) up --build

docker-npm-bg:  ## Start NPM production mode (background)
	$(MCP_PROXY_ENV) $(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) up -d --build

docker-down:  ## Stop all containers (preserves data)
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) down

docker-logs:  ## View container logs
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) logs -f

docker-logs-api:  ## View API container logs
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) logs -f hnf1b_api

docker-logs-frontend:  ## View frontend container logs
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) logs -f hnf1b_frontend

docker-clean:  ## Remove containers and local images (the data volumes are external and always kept)
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) down --rmi local

# ============================================
# Health & Status
# ============================================

docker-health:  ## Check container health status
	@docker ps --all --filter 'name=^hnf1b_' --format '{{.Names}}: {{.Status}}'

docker-ps:  ## Show running containers
	$(DOCKER_COMPOSE) -f $(COMPOSE_BASE) -f $(COMPOSE_NPM) --env-file $(ENV_FILE) ps

# ============================================
# Database Operations (Docker)
# ============================================
docker-db-migrate:  ## Run Alembic migrations in Docker
	$(call api_exec,alembic upgrade head)

docker-db-init:  ## Create the admin user in Docker
	$(call api_exec,python scripts/create_admin_user.py)

docker-db-backup:  ## Backup database (verified, keeps the last 7)
	./docker/backup.sh

docker-db-restore:  ## Restore a backup (usage: make docker-db-restore FILE=backups/<name>.dump)
	./docker/restore.sh "$(FILE)"

docker-shell-api:  ## Shell into API container
	$(call api_exec,/bin/sh,-it)

docker-shell-db:  ## Connect to PostgreSQL CLI
	docker exec -it hnf1b_db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

# ============================================
# Data Import (Docker)
# ============================================

docker-import-full:  ## Import the pinned source snapshot in Docker (needs SOURCE_IMPORT_*)
	$(call api_exec,python -m migration.direct_sheets_to_phenopackets)

docker-publications-sync:  ## Sync publication metadata from PubMed in Docker
	$(call api_exec,python scripts/sync_publication_metadata.py)

docker-variants-sync:  ## Sync variant annotations from VEP in Docker
	$(call api_exec,python scripts/sync_variant_annotations.py)

docker-reference-init:  ## Initialize reference data in Docker
	$(call api_exec,python scripts/sync_reference_data.py --init)

docker-genes-sync:  ## Sync chr17q12 genes from Ensembl in Docker
	$(call api_exec,python scripts/sync_reference_data.py --genes)

docker-import-full-with-sync:  ## Import plus all syncs, in order; stops at the first failure
	$(MAKE) docker-reference-init
	$(MAKE) docker-import-full
	$(MAKE) docker-publications-sync
	$(MAKE) docker-variants-sync
	$(MAKE) docker-genes-sync
