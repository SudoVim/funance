from pathlib import Path

from django.test import SimpleTestCase


class ElasticComposeTests(SimpleTestCase):
    def test_compose_keeps_elasticsearch_on_http(self):
        compose = (
            Path(__file__).resolve().parents[1] / "docker-compose.yml"
        ).read_text()
        elastic = compose.split("  elastic:", 1)[1]
        self.assertIn(
            "image: docker.elastic.co/elasticsearch/elasticsearch:8.13.0", elastic
        )
        self.assertIn("xpack.security.enabled=false", elastic)
        self.assertNotIn("https://elastic:9200", compose)
