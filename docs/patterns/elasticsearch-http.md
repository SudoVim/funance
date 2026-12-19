---
schema: 1
id: elasticsearch-http
title: Compose keeps Elasticsearch 8.13.0 on HTTP
non_obvious: true
areas:
  - docker-compose.yml
  - funance/settings.py
---

## Pattern

This pattern is non-obvious. A fresh pull of `docker.elastic.co/elasticsearch/elasticsearch:8.13.0` auto-configures security: port 9200 serves HTTPS, and Elasticsearch generates an `elastic` password. Funance defaults to `http://elastic:9200` with user `elastic` and an empty password. Compose therefore sets `xpack.security.enabled=false` so a new start answers HTTP and accepts that empty password. The app URL stays HTTP.

## Seen in

`docker-compose.yml` starts the documented image with that setting. `funance/settings.py` keeps `ELASTICSEARCH_URL` at `http://elastic:9200` and `ELASTICSEARCH_PASSWORD` empty.
