# Pinned by digest — bump tag and digest together (Dependabot can do it).
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000

WORKDIR /app

# Install uv 0.13.7 from the official binary image (digest-pinned)
COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /uvx /bin/

# Copy dependency configuration and readme
COPY pyproject.toml uv.lock README.md ./

# Copy source code and migration scripts
COPY src/ ./src/
COPY migrations/ ./migrations/
COPY alembic.ini ./

# Install locus and all production dependencies
RUN uv pip install --system --no-cache -e .

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && uvicorn locus.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
