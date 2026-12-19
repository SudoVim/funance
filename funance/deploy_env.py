"""
Deploy settings read from the environment.

Pattern ``deploy-env``. A blank value is the same as an unset variable.
Host and CI leave these unset and keep the local defaults. The image sets
``DEBUG=False``. Compose turns debug back on for ``runserver``.
With debug off, a missing ``SECRET_KEY`` or ``DB_PASSWORD`` refuses to start.
"""

import os
from collections.abc import Mapping

from django.core.exceptions import ImproperlyConfigured

# Already-public local defaults. Production sets the environment instead.
DEV_SECRET_KEY = "django-insecure-(8#1x7ozls)paa!t25te_pq^6uf1t#d$(w7$vl1b*b1aad$$p_"
DEV_DB_PASSWORD = "password"
DEV_REDIS_URL = "redis://redis:6379"

LOCAL_CORS_ORIGINS = (
    "http://localhost:3000",
    "http://localhost:3001",
    "http://localhost:5173",
)

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _values(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    if environ is None:
        return os.environ
    return environ


def _raw(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    value = _values(environ).get(name)
    if value is None or value.strip() == "":
        return None
    return value


def env_str(name: str, default: str, environ: Mapping[str, str] | None = None) -> str:
    raw = _raw(name, environ)
    if raw is None:
        return default
    return raw


def env_bool(
    name: str, default: bool, environ: Mapping[str, str] | None = None
) -> bool:
    raw = _raw(name, environ)
    if raw is None:
        return default
    value = raw.lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def env_csv(name: str, environ: Mapping[str, str] | None = None) -> list[str]:
    raw = _raw(name, environ)
    if raw is None:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def debug_enabled(environ: Mapping[str, str] | None = None) -> bool:
    return env_bool("DEBUG", True, environ)


def _secret_or_local_default(
    name: str, default: str, environ: Mapping[str, str] | None = None
) -> str:
    raw = _raw(name, environ)
    if raw is not None:
        return raw
    if debug_enabled(environ):
        return default
    raise ImproperlyConfigured(
        f"{name} must be set to a non-blank value when DEBUG is off"
    )


def secret_key(environ: Mapping[str, str] | None = None) -> str:
    return _secret_or_local_default("SECRET_KEY", DEV_SECRET_KEY, environ)


def allowed_hosts(environ: Mapping[str, str] | None = None) -> list[str]:
    hosts = env_csv("ALLOWED_HOSTS", environ)
    if not hosts:
        return ["localhost"]
    return hosts


def db_password(environ: Mapping[str, str] | None = None) -> str:
    return _secret_or_local_default("DB_PASSWORD", DEV_DB_PASSWORD, environ)


def redis_url(environ: Mapping[str, str] | None = None) -> str:
    return env_str("REDIS_URL", DEV_REDIS_URL, environ)


def cors_allowed_origins(environ: Mapping[str, str] | None = None) -> list[str]:
    """Local origins, plus ``CORS_ALLOWED_ORIGINS``. An empty value adds none."""
    origins: list[str] = []
    seen: set[str] = set()
    extras = env_csv("CORS_ALLOWED_ORIGINS", environ)
    for origin in (*LOCAL_CORS_ORIGINS, *extras):
        if origin in seen:
            continue
        seen.add(origin)
        origins.append(origin)
    return origins


def csrf_trusted_origins(environ: Mapping[str, str] | None = None) -> list[str] | None:
    """Origins from ``CSRF_TRUSTED_ORIGINS``, or None when that value is empty."""
    origins = env_csv("CSRF_TRUSTED_ORIGINS", environ)
    if not origins:
        return None
    return origins


def trust_x_forwarded_proto(environ: Mapping[str, str] | None = None) -> bool:
    """True when ``TRUST_X_FORWARDED_PROTO`` is set to a non-empty value."""
    return _raw("TRUST_X_FORWARDED_PROTO", environ) is not None
