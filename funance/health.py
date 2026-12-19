"""
Readiness probe that answers before Django checks ALLOWED_HOSTS.

Pattern ``healthz-readiness``. A kube probe often sends the pod IP as Host.
``/healthz`` returns 200 for GET and HEAD without authentication.
"""

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse

HEALTH_PATH = "/healthz"


def ready(_request: HttpRequest) -> HttpResponse:
    return HttpResponse("ok", content_type="text/plain")


class HealthzMiddleware:
    """Answer ``/healthz`` before host validation or authentication."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if request.path == HEALTH_PATH and request.method in {"GET", "HEAD"}:
            return ready(request)
        return self.get_response(request)
