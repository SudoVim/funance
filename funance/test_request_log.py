import io
import logging.config
import sys
from pathlib import Path

from django.conf import settings
from django.core import mail
from django.http import HttpRequest, HttpResponse
from django.test import SimpleTestCase, override_settings
from django.urls import path
from django.utils.log import DEFAULT_LOGGING

from funance.settings import request_error_logging


def boom(request: HttpRequest) -> HttpResponse:
    raise RuntimeError("boom-view")


urlpatterns = [
    path("boom", boom),
]


class RequestErrorLoggingTests(SimpleTestCase):
    def test_debug_on_keeps_django_console_logging(self):
        # The test runner turns settings.DEBUG off after import. An empty
        # LOGGING means startup left Django's console logging in place.
        self.assertIsNone(request_error_logging(debug=True))
        self.assertEqual({}, settings.LOGGING)
        self.assertEqual([], list(settings.ADMINS))

    def test_debug_off_uses_stderr_and_does_not_mail(self):
        config = request_error_logging(debug=False)
        self.assertIsNotNone(config)
        assert config is not None
        logger = config["loggers"]["django.request"]
        self.assertEqual(["stderr"], logger["handlers"])
        self.assertEqual("ERROR", logger["level"])
        self.assertFalse(logger["propagate"])
        self.assertEqual("ext://sys.stderr", config["handlers"]["stderr"]["stream"])
        self.assertNotIn("mail_admins", config["handlers"])

    def test_image_command_writes_an_access_line(self):
        dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        command = dockerfile.split("CMD ", 1)[1]
        self.assertIn('"--access-logfile"', command)
        self.assertIn('"-"', command)


@override_settings(
    ADMINS=[("Admin", "admin@example.com")],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    ROOT_URLCONF="funance.test_request_log",
)
class RequestErrorLogTests(SimpleTestCase):
    def test_a_raising_view_logs_the_traceback_and_sends_no_mail(self):
        config = request_error_logging(debug=False)
        self.assertIsNotNone(config)
        assert config is not None
        captured = io.StringIO()
        previous = sys.stderr
        sys.stderr = captured
        try:
            logging.config.dictConfig(DEFAULT_LOGGING)
            logging.config.dictConfig(config)
            self.client.raise_request_exception = False
            response = self.client.get("/boom", HTTP_HOST="localhost")
            text = captured.getvalue()
        finally:
            sys.stderr = previous
            logging.config.dictConfig(DEFAULT_LOGGING)
        self.assertEqual(500, response.status_code)
        self.assertIn("Traceback (most recent call last)", text)
        self.assertIn("RuntimeError: boom-view", text)
        self.assertIn("django.request", text)
        self.assertEqual([], getattr(mail, "outbox", []))
