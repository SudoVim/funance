"""Sphinx configuration for the Funance agent reference."""

project = "Funance"
author = "Michael Renken"
copyright = "2026, Michael Renken"
release = "0.1.0"
language = "en"

extensions: list[str] = []
exclude_patterns = ["_build", "patterns"]
root_doc = "index"

html_theme = "furo"
html_title = "Funance reference"
