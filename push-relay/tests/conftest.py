import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from relay_kit import Relay, VapidKey  # noqa: E402


@pytest.fixture
def relay():
    return Relay()


@pytest.fixture
def vapid():
    return VapidKey()
