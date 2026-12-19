from django.test import SimpleTestCase, override_settings


@override_settings(ALLOWED_HOSTS=["deploy.example"])
class HealthzTests(SimpleTestCase):
    def test_healthz_returns_200_when_host_is_a_pod_ip(self):
        response = self.client.get("/healthz", HTTP_HOST="10.0.0.12")
        self.assertEqual(200, response.status_code)
        self.assertEqual(b"ok", response.content)

    def test_healthz_head_returns_200(self):
        response = self.client.head("/healthz", HTTP_HOST="10.0.0.12")
        self.assertEqual(200, response.status_code)

    def test_healthz_does_not_require_authentication(self):
        response = self.client.get("/healthz", HTTP_HOST="deploy.example")
        self.assertEqual(200, response.status_code)

    def test_other_paths_still_reject_a_disallowed_host(self):
        response = self.client.get("/admin", HTTP_HOST="10.0.0.12")
        self.assertEqual(400, response.status_code)

    def test_admin_remains_the_admin_entry_point(self):
        response = self.client.get("/admin", HTTP_HOST="deploy.example")
        self.assertIn(response.status_code, {200, 302})
        if response.status_code == 302:
            self.assertIn("/admin", response["Location"])
