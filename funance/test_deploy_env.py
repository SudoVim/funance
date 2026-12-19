import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from funance.deploy_env import (
    DEV_DB_PASSWORD,
    DEV_REDIS_URL,
    DEV_SECRET_KEY,
    LOCAL_CORS_ORIGINS,
    allowed_hosts,
    cors_allowed_origins,
    csrf_trusted_origins,
    db_password,
    debug_enabled,
    redis_url,
    secret_key,
    trust_x_forwarded_proto,
)


class DeployEnvTests(SimpleTestCase):
    def test_unset_values_keep_local_defaults(self):
        self.assertEqual(secret_key({}), DEV_SECRET_KEY)
        self.assertEqual(secret_key({"SECRET_KEY": "  "}), DEV_SECRET_KEY)
        self.assertTrue(debug_enabled({}))
        self.assertTrue(debug_enabled({"DEBUG": ""}))
        self.assertEqual(allowed_hosts({}), ["localhost"])
        self.assertEqual(allowed_hosts({"ALLOWED_HOSTS": " , "}), ["localhost"])
        self.assertEqual(db_password({}), DEV_DB_PASSWORD)
        self.assertEqual(db_password({"DB_PASSWORD": ""}), DEV_DB_PASSWORD)
        self.assertEqual(redis_url({}), DEV_REDIS_URL)
        self.assertEqual(redis_url({"REDIS_URL": ""}), DEV_REDIS_URL)

    def test_environment_overrides_defaults(self):
        environ = {
            "SECRET_KEY": "production-secret",
            "DEBUG": "False",
            "ALLOWED_HOSTS": "hermes, localhost",
            "DB_PASSWORD": "db-secret",
            "REDIS_URL": "redis://cache:6379/1",
        }
        self.assertEqual(secret_key(environ), "production-secret")
        self.assertFalse(debug_enabled(environ))
        self.assertTrue(debug_enabled({"DEBUG": "1"}))
        self.assertEqual(allowed_hosts(environ), ["hermes", "localhost"])
        self.assertEqual(db_password(environ), "db-secret")
        self.assertEqual(redis_url(environ), "redis://cache:6379/1")

    def test_debug_rejects_unknown_values(self):
        with self.assertRaises(ValueError):
            debug_enabled({"DEBUG": "sometimes"})

    def test_debug_on_keeps_local_secret_defaults(self):
        self.assertEqual(secret_key({"DEBUG": "True"}), DEV_SECRET_KEY)
        self.assertEqual(secret_key({"DEBUG": "1", "SECRET_KEY": "  "}), DEV_SECRET_KEY)
        self.assertEqual(db_password({"DEBUG": "yes"}), DEV_DB_PASSWORD)
        self.assertEqual(
            db_password({"DEBUG": "on", "DB_PASSWORD": ""}), DEV_DB_PASSWORD
        )

    def test_debug_off_requires_non_blank_secrets(self):
        debug_off = {"DEBUG": "False"}
        with self.assertRaises(ImproperlyConfigured):
            secret_key(debug_off)
        with self.assertRaises(ImproperlyConfigured):
            secret_key({"DEBUG": "False", "SECRET_KEY": "  "})
        with self.assertRaises(ImproperlyConfigured):
            db_password(debug_off)
        with self.assertRaises(ImproperlyConfigured):
            db_password({"DEBUG": "0", "DB_PASSWORD": ""})
        self.assertEqual(
            secret_key({"DEBUG": "False", "SECRET_KEY": "production-secret"}),
            "production-secret",
        )
        self.assertEqual(
            db_password({"DEBUG": "False", "DB_PASSWORD": "db-secret"}),
            "db-secret",
        )

    def test_empty_cors_adds_no_origin(self):
        self.assertEqual(cors_allowed_origins({}), list(LOCAL_CORS_ORIGINS))
        self.assertEqual(
            cors_allowed_origins({"CORS_ALLOWED_ORIGINS": " , "}),
            list(LOCAL_CORS_ORIGINS),
        )

    def test_cors_appends_origins(self):
        origins = cors_allowed_origins(
            {"CORS_ALLOWED_ORIGINS": "https://ui.example, https://admin.example"}
        )
        self.assertEqual(
            origins,
            [
                *LOCAL_CORS_ORIGINS,
                "https://ui.example",
                "https://admin.example",
            ],
        )

    def test_csrf_stays_unset_when_empty(self):
        self.assertIsNone(csrf_trusted_origins({}))
        self.assertIsNone(csrf_trusted_origins({"CSRF_TRUSTED_ORIGINS": ""}))
        self.assertIsNone(csrf_trusted_origins({"CSRF_TRUSTED_ORIGINS": " , "}))

    def test_csrf_reads_origins(self):
        self.assertEqual(
            csrf_trusted_origins({"CSRF_TRUSTED_ORIGINS": "https://hermes.example"}),
            ["https://hermes.example"],
        )

    def test_forwarded_proto_is_trusted_only_when_set(self):
        self.assertFalse(trust_x_forwarded_proto({}))
        self.assertFalse(trust_x_forwarded_proto({"TRUST_X_FORWARDED_PROTO": ""}))
        self.assertFalse(trust_x_forwarded_proto({"TRUST_X_FORWARDED_PROTO": "  "}))
        self.assertTrue(trust_x_forwarded_proto({"TRUST_X_FORWARDED_PROTO": "1"}))
        self.assertTrue(trust_x_forwarded_proto({"TRUST_X_FORWARDED_PROTO": "https"}))


class DeploySettingsTests(SimpleTestCase):
    def test_settings_follow_the_environment(self):
        self.assertEqual(settings.SECRET_KEY, secret_key())
        self.assertEqual(settings.DATABASES["default"]["PASSWORD"], db_password())
        self.assertEqual(settings.CACHES["default"]["LOCATION"], redis_url())
        self.assertEqual(list(settings.CORS_ALLOWED_ORIGINS), cors_allowed_origins())
        self.assertEqual(
            settings.CORS_ALLOWED_ORIGIN_REGEXES,
            [
                r"^http://localhost:\d+$",
                r"^http://127\.0\.0\.1:\d+$",
            ],
        )
        self.assertFalse(getattr(settings, "CORS_ALLOW_CREDENTIALS", False))
        self.assertFalse(settings.SECURE_SSL_REDIRECT)

        csrf = csrf_trusted_origins()
        if csrf is None:
            self.assertEqual(list(settings.CSRF_TRUSTED_ORIGINS), [])
        else:
            self.assertEqual(list(settings.CSRF_TRUSTED_ORIGINS), csrf)

        if trust_x_forwarded_proto():
            self.assertEqual(
                settings.SECURE_PROXY_SSL_HEADER,
                ("HTTP_X_FORWARDED_PROTO", "https"),
            )
            self.assertTrue(settings.SESSION_COOKIE_SECURE)
            self.assertTrue(settings.CSRF_COOKIE_SECURE)
        else:
            self.assertIsNone(settings.SECURE_PROXY_SSL_HEADER)
            self.assertFalse(settings.SESSION_COOKIE_SECURE)
            self.assertFalse(settings.CSRF_COOKIE_SECURE)

    def test_queues_use_the_redis_cache(self):
        self.assertEqual(settings.RQ_QUEUES["default"]["USE_REDIS_CACHE"], "default")
        self.assertEqual(settings.RQ_QUEUES["low"]["USE_REDIS_CACHE"], "default")
        self.assertNotIn("URL", settings.RQ_QUEUES["default"])
        self.assertNotIn("URL", settings.RQ_QUEUES["low"])

    def test_whitenoise_serves_collected_static(self):
        security = settings.MIDDLEWARE.index(
            "django.middleware.security.SecurityMiddleware"
        )
        whitenoise = settings.MIDDLEWARE.index(
            "whitenoise.middleware.WhiteNoiseMiddleware"
        )
        self.assertEqual(whitenoise, security + 1)
        self.assertTrue(str(settings.STATIC_ROOT).endswith("staticfiles"))
        self.assertEqual(
            settings.STORAGES["staticfiles"]["BACKEND"],
            "whitenoise.storage.CompressedStaticFilesStorage",
        )


class WsgiBootTests(SimpleTestCase):
    def test_wsgi_imports_without_manage_py(self):
        root = Path(__file__).resolve().parent.parent
        env = os.environ.copy()
        env["DJANGO_SETTINGS_MODULE"] = "funance.settings"
        completed = subprocess.run(
            [sys.executable, "-c", "import funance.wsgi"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def _import_settings(
        self, extra: dict[str, str]
    ) -> subprocess.CompletedProcess[str]:
        root = Path(__file__).resolve().parent.parent
        env = os.environ.copy()
        env["DJANGO_SETTINGS_MODULE"] = "funance.settings"
        env.pop("SECRET_KEY", None)
        env.pop("DB_PASSWORD", None)
        env.update(extra)
        return subprocess.run(
            [sys.executable, "-c", "import funance.settings"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_debug_on_imports_without_secrets(self):
        completed = self._import_settings({"DEBUG": "True"})
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_debug_off_exits_when_a_secret_is_missing(self):
        missing_key = self._import_settings(
            {"DEBUG": "False", "DB_PASSWORD": "db-secret"}
        )
        self.assertNotEqual(missing_key.returncode, 0)
        self.assertIn("SECRET_KEY", missing_key.stderr)

        missing_password = self._import_settings(
            {"DEBUG": "False", "SECRET_KEY": "production-secret"}
        )
        self.assertNotEqual(missing_password.returncode, 0)
        self.assertIn("DB_PASSWORD", missing_password.stderr)

        blank = self._import_settings(
            {
                "DEBUG": "False",
                "SECRET_KEY": "  ",
                "DB_PASSWORD": "db-secret",
            }
        )
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn("SECRET_KEY", blank.stderr)

    def test_debug_off_imports_when_secrets_are_set(self):
        completed = self._import_settings(
            {
                "DEBUG": "False",
                "SECRET_KEY": "production-secret",
                "DB_PASSWORD": "db-secret",
            }
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_image_build_collectstatic_sets_build_only_secrets(self):
        dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
        command = dockerfile.split("python manage.py collectstatic", 1)[0]
        self.assertIn("SECRET_KEY=collectstatic", command)
        self.assertIn("DB_PASSWORD=collectstatic", command)
        self.assertNotIn("ENV SECRET_KEY", dockerfile)
        self.assertNotIn("ENV DB_PASSWORD", dockerfile)
