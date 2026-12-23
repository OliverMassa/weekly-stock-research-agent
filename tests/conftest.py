"""Gemeinsame Test-Hilfen: ein Fake-Anthropic-Client ohne Netzwerk."""

import os
import sys
from types import SimpleNamespace

# Projektordner importierbar machen (Module liegen im Wurzelverzeichnis)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import yaml  # noqa: E402


def text_block(text, urls=()):
    cits = [SimpleNamespace(url=u, title=f"T {u}") for u in urls]
    return SimpleNamespace(type="text", text=text, citations=cits)


def tool_block(name, payload):
    return SimpleNamespace(type="tool_use", name=name, input=payload)


def response(content, stop_reason="end_turn"):
    return SimpleNamespace(content=content, stop_reason=stop_reason)


class FakeClient:
    """Liefert vorbereitete Antworten der Reihe nach und merkt sich alle Aufrufe."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


@pytest.fixture
def config():
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)
