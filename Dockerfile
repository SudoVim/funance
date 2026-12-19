# syntax=docker/dockerfile:1

ARG PYTHON_VERSION=3.14

FROM ghcr.io/astral-sh/uv:python${PYTHON_VERSION}-trixie-slim AS builder

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /build

# Default: runtime deps plus the test group (for `make test` in compose).
# Pass UV_NO_DEV=0 to install every group, including lint/type tools.
ARG UV_NO_DEV=1
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    if [ "$UV_NO_DEV" = "1" ]; then \
      uv sync --locked --no-default-groups --group test; \
    else \
      uv sync --locked; \
    fi

FROM python:${PYTHON_VERSION}-slim-trixie

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    DEBUG=False

RUN useradd -m app && \
    mkdir /code && \
    chown app:app /code

COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app . /code/

# Repo-root funance_data and django_helpers are symlinks into the submodules.
# Copy the package trees so imports work with no bind mount.
# collectstatic loads settings with DEBUG=False. These values are only for
# the build and are not copied into the image environment.
WORKDIR /code
RUN rm -rf funance_data django_helpers \
    && cp -a subs/SudoVim/funance-data/funance_data funance_data \
    && cp -a subs/SudoVim/django-helpers/django_helpers django_helpers \
    && rm -rf subs \
    && SECRET_KEY=collectstatic DB_PASSWORD=collectstatic \
        python manage.py collectstatic --noinput

EXPOSE 8005
CMD ["gunicorn", "funance.wsgi:application", "--bind", "0.0.0.0:8005", "--workers", "2", "--access-logfile", "-"]
