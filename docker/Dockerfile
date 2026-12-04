# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# Builder: instala dependências em um virtualenv isolado.
# Nenhuma ferramenta de build vai para a imagem final.
# ---------------------------------------------------------------------------
FROM python:3.14.10-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    POETRY_VERSION=2.2.1 \
    POETRY_VIRTUALENVS_CREATE=false \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libffi-dev \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv \
    && python -m venv /opt/poetry-venv \
    && /opt/poetry-venv/bin/pip install --no-cache-dir "poetry==${POETRY_VERSION}"

WORKDIR /app

COPY pyproject.toml poetry.lock ./

# Somente dependências de runtime na imagem de produção. O Poetry fica no
# venv próprio (/opt/poetry-venv), que não é copiado para o runtime, para não
# embarcar poetry/dulwich/msgpack/urllib3 de ferramenta na imagem final. O pip
# do venv também é removido: além de não ser usado em runtime, ele embarca
# dependências vendorizadas (msgpack/urllib3/setuptools) vistas pelo scan.
RUN /opt/poetry-venv/bin/poetry install --no-interaction --no-ansi --no-root --only main \
    && rm -rf /opt/venv/lib/python3.14/site-packages/pip \
              /opt/venv/lib/python3.14/site-packages/pip-*.dist-info

# ---------------------------------------------------------------------------
# Runtime: dependências de SO de runtime, código e usuário não-root.
# A imagem de testes (pytest/ruff/mypy) vive em `docker/Dockerfile.test`,
# para que o contexto de runtime possa excluir docs/e2e/testes no
# `.dockerignore` sem retirar a suíte do alvo de testes.
# ---------------------------------------------------------------------------
FROM python:3.14.10-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH="/app:/app/apps" \
    PATH="/opt/venv/bin:$PATH" \
    TZ=America/Sao_Paulo

# Bibliotecas de runtime do WeasyPrint (PDF), cliente do MariaDB 10.5
# (mysqldump/mysql para backup e restore) e curl (healthcheck). Sem
# compiladores nem headers -dev.
RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    tzdata \
    mariadb-client \
    libffi8 \
    libglib2.0-0 \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libpangocairo-1.0-0 \
    libharfbuzz-subset0 \
    libgdk-pixbuf-2.0-0 \
    libcairo2 \
    fonts-dejavu \
    fonts-urw-base35 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Remove o pip do interpretador base: não é usado em runtime e embarca
# dependências vendorizadas sinalizadas pelo scan de imagem.
RUN rm -rf /usr/local/lib/python3.14/site-packages/pip \
           /usr/local/lib/python3.14/site-packages/pip-*.dist-info

RUN groupadd -g 1000 appgroup \
    && useradd -u 1000 -g appgroup -m -s /sbin/nologin appuser

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY . .

RUN mkdir -p staticfiles media backups logs \
    && chmod +x docker/entrypoint.sh scripts/*.sh \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

ENTRYPOINT ["/app/docker/entrypoint.sh"]
