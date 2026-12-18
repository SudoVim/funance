"""
WSGI config for funance project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/4.0/howto/deployment/wsgi/
"""

import os

import django_stubs_ext
from django.core.wsgi import get_wsgi_application

# manage.py applies this before runserver. Gunicorn loads this module
# instead, and django-helpers subscripts BaseModelAdmin at import time.
django_stubs_ext.monkeypatch()

_ = os.environ.setdefault("DJANGO_SETTINGS_MODULE", "funance.settings")

application = get_wsgi_application()
