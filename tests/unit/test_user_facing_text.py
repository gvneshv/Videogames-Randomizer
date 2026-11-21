"""House style for what people read: no semicolons.

People hardly ever write them, so they make the text sound like a manual.
A full stop or a comma does the same job.
The guard reads every template, drops what is not text
(Jinja comments and tags, HTML comments, script and style blocks, and entities such as `&rsquo;`, whose own `;` belongs to the entity)
and fails on a semicolon in what is left, including the `data-*` strings that the scripts show in dialogs.
Code comments, docstrings and CSS are not user-facing, so they are not checked.
"""

import re
from pathlib import Path

import pytest

TEMPLATES = sorted((Path(__file__).resolve().parents[2] / "app" / "templates").glob("*.html"))


def visible_text(source: str) -> str:
    source = re.sub(r"\{#.*?#\}", "", source, flags=re.S)  # Jinja comments
    source = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "", source, flags=re.S)  # Jinja tags and expressions: code, not text
    source = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    source = re.sub(r"<(script|style)\b.*?</\1>", "", source, flags=re.S)
    return re.sub(r"&#?\w+;", "", source)  # entities keep their own semicolon


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda path: path.name)
def test_no_template_has_a_semicolon_in_the_text_people_read(template):
    offending = [line.strip()[:140] for line in visible_text(template.read_text(encoding="utf-8")).splitlines() if ";" in line]

    assert offending == [], f"{template.name} has a semicolon in user-facing text. Use a full stop or a comma: {offending}"


def test_the_guard_does_see_a_semicolon_and_ignores_entities_and_comments():
    assert ";" in visible_text("<p>Wait; try again.</p>")
    assert ";" in visible_text('<button data-busy="Busy; retry">x</button>')
    assert ";" not in visible_text("<p>It&rsquo;s fine &amp; ok</p>{# a; b #}<!-- c; d --><script>a;b</script>{% if x; %}")
