"""Two faults of the page's scripts that only a browser shows, pinned here by the lines that fix them."""

import re

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    return TestClient(app)


def test_the_library_reads_the_game_count_from_its_hidden_copy_not_from_the_digit_strips(client):
    """After the counter has rolled, its textContent is thousands of characters long, and padding to that length fills the screen with zeros."""
    script = client.get("/static/js/library.js").text

    assert 'counter.querySelector(".visually-hidden") || counter' in script


def test_the_completed_word_fades_in_without_being_scaled(client):
    script = client.get("/static/js/motion.js").text
    css = client.get("/static/css/library.css").text

    assert "layer.outline.animate([{ opacity: 0 }, { opacity: 1 }]" in script
    assert not re.search(r"\.fx-word text \{[^}]*transform", css)