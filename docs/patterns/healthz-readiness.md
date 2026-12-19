---
schema: 1
id: healthz-readiness
title: /healthz answers before ALLOWED_HOSTS
non_obvious: true
areas:
  - funance/health.py
  - funance/settings.py
  - funance/urls.py
---

## Pattern

This pattern is non-obvious. Django rejects a request whose `Host` is not in `ALLOWED_HOSTS`, so a probe that sends a pod IP gets HTTP 400 even when the process is up. `funance.health.HealthzMiddleware` is first in `MIDDLEWARE` and answers `GET` and `HEAD` `/healthz` with 200 and body `ok` before host validation or authentication. `/admin` stays the admin index and still checks `ALLOWED_HOSTS`. The URL pattern is the same path for a request whose host is allowed.

## Seen in

`funance/health.py` implements the middleware and the view. `funance/settings.py` puts the middleware first. `funance/urls.py` mounts `/healthz`. `/admin` is unchanged.
