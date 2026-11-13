"""Shared test fixtures."""

import pytest
from support_fixtures import Scratch


@pytest.fixture
def scratch(request):
    """Scratch database paths in data/tmp. The files are deleted after the test."""
    s = Scratch(request.node.name.replace("[", "_").replace("]", "_").replace("/", "_")[:60])
    yield s
    s.cleanup()
