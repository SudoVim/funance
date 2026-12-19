---
schema: 1
id: deploy-env
title: The image reads deploy settings from the environment
non_obvious: true
areas:
  - funance/deploy_env.py
  - funance/settings.py
  - Dockerfile
  - docker-compose.yml
---

## Pattern

This pattern is non-obvious. The image command is gunicorn on port 8005, with `DEBUG` off, and WhiteNoise serves the admin static collected at build time. Compose overrides the `web` service back to `runserver` and sets `DEBUG` on, so local dev does not switch to gunicorn.

With `DEBUG` off, Django's console handler is silent and a `django.request` error goes to `mail_admins`. `ADMINS` stays empty, so that mail is never sent. The image writes the unhandled exception, including the traceback, to stderr instead. Gunicorn writes one access line per request to stdout (`--access-logfile -`). `DEBUG` on keeps Django's default console logging.

`SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DB_PASSWORD`, and `REDIS_URL` come from the environment. A blank value is the same as unset. Unset `DEBUG` stays on for host and CI; the image itself sets `DEBUG=False`. With `DEBUG` on, unset `SECRET_KEY` and `DB_PASSWORD` use the local insecure key and `password`. With `DEBUG` off, a blank `SECRET_KEY` or `DB_PASSWORD` refuses to start. The image build runs `collectstatic` with build-only values for those two variables; they are not copied into the image environment. Unset `ALLOWED_HOSTS` is `localhost`. Unset `REDIS_URL` is `redis://redis:6379`, and both RQ queues use that cache. Do not commit real secrets. `.env` stays untracked.

`CORS_ALLOWED_ORIGINS` is appended to the localhost and `127.0.0.1` origin regexes already in settings. An empty value adds no origin. The three local dev origins stay. Credentialed CORS stays off.

`CSRF_TRUSTED_ORIGINS` stays unset when its value is empty. Django admin needs the https origin there once the app is behind a TLS proxy. The React client does not. Login stays Knox token auth.

`X-Forwarded-Proto` is trusted only when `TRUST_X_FORWARDED_PROTO` is set to a non-empty value. The header value that means HTTPS is `https`. Only then are the session cookie and the CSRF cookie marked secure. `SECURE_SSL_REDIRECT` stays unset.

`funance_data` and `django_helpers` are copied into the image from the submodules. Imports work with no bind mount. The repo-root symlinks remain how host and CI imports resolve.

## Seen in

`funance/deploy_env.py` reads the variables. `funance/settings.py` applies them, including `request_error_logging` when `DEBUG` is off. `Dockerfile` sets `DEBUG=False`, collects static, and runs gunicorn with an access log. `docker-compose.yml` overrides `web` to `runserver` and passes the local environment.
