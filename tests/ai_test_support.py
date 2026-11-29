"""Deterministic AI test doubles for the provider and the worker executor."""
from collections import defaultdict, deque
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import ai_features, ai_jobs, ai_service


@pytest.fixture
def ai_provider_blocked(monkeypatch):
    def forbidden():
        pytest.fail("Unexpected attempt to initialise the real AI provider")

    monkeypatch.setattr(ai_service, "_client", forbidden)
    monkeypatch.setattr(ai_features, "_calls", defaultdict(deque))


def fake_interactions(monkeypatch, *, output=None, error=None):
    create = Mock(return_value=SimpleNamespace(output_text=output), side_effect=error)
    client = SimpleNamespace(interactions=SimpleNamespace(create=create))
    monkeypatch.setattr(ai_service, "_client", lambda: client)
    return create


class QueuedExecutor:
    def __init__(self):
        self.tasks = deque()
        self.now = 1000

    def submit(self, work, *args):
        self.tasks.append((work, args))

    def run_next(self):
        work, args = self.tasks.popleft()
        work(*args)


@pytest.fixture
def ai_executor(monkeypatch):
    executor = QueuedExecutor()
    monkeypatch.setattr(ai_jobs, "_executor", executor)
    monkeypatch.setattr(ai_jobs, "time", SimpleNamespace(monotonic=lambda: executor.now))
    monkeypatch.setattr(ai_jobs, "_running", set())
    monkeypatch.setattr(ai_jobs, "_failed", {})
    monkeypatch.setattr(ai_jobs, "_done", {})
    try:
        yield executor
    finally:
        # Nothing runs outside run_next. Discard unexecuted callbacks before fixture teardown.
        executor.tasks.clear()
