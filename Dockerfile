FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/pdv-venv \
    PATH=/opt/pdv-venv/bin:$PATH

RUN apt-get update \
    && apt-get install --no-install-recommends -y postgresql-client \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system pdv \
    && useradd --system --gid pdv --home-dir /app pdv \
    && pip install --no-cache-dir uv==0.12.23

WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY README.md ./
# The package source is copied in a later layer.  Installing dependencies first
# keeps Docker cache effective without asking uv to build a package that does
# not exist in this layer yet.
RUN uv sync --locked --no-dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY Images ./Images
COPY icons ./icons
RUN uv sync --locked --no-dev
RUN mkdir -p /var/lib/pdv \
    && chown -R pdv:pdv /app /var/lib/pdv

USER pdv
EXPOSE 8080

CMD ["pdv"]
