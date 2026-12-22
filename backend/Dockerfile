# Image for the local full-stack compose file (`make dev-up`). It copies the
# source, so it has no hot reload: use `make backend` for that. Production uses
# Dockerfile.prod.
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies (curl for healthcheck, postgresql-client for pg_isready)
RUN apt-get update && apt-get install -y \
    gcc \
    curl \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Install uv - PIN TO SPECIFIC VERSION for reproducible builds
COPY --from=ghcr.io/astral-sh/uv:0.5.10 /uv /usr/local/bin/uv

# Copy dependency files
COPY pyproject.toml uv.lock ./

# Install Python dependencies (including migration tools for data import)
RUN uv sync --frozen --group migration

# Security: Create non-root user (same UID as Dockerfile.prod). It owns /app
# because imports and dry runs write there.
RUN groupadd -r -g 10001 hnf1b && \
    useradd -r -u 10001 -g hnf1b -d /app -s /sbin/nologin hnf1b && \
    chown hnf1b:hnf1b /app

# Copy application code
COPY --chown=hnf1b:hnf1b . .

# Fix line endings (Windows CRLF → Unix LF) and make executable
RUN sed -i 's/\r$//' docker-entrypoint.sh && chmod +x docker-entrypoint.sh

# Set PATH to include the virtualenv for proper module imports
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app"

# Switch to non-root user
USER hnf1b:hnf1b

# Expose port
EXPOSE 8000

# Use entrypoint script for initialization
ENTRYPOINT ["./docker-entrypoint.sh"]

# Default command
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
