"""Test setup: the HA-free core (custom_components/wago_sps/wago_core) is importable as ``wago_core``."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # custom_components/ for the HA loader
sys.path.insert(0, str(ROOT / "custom_components" / "wago_sps"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

FIXTURES = Path(__file__).resolve().parent / "fixtures"
# The user's real project export lives in the NetDeck repository and must never be copied or committed.
PRIVATE_EXP = ROOT.parent / "server" / "test" / "fixtures" / "private" / "projekt.exp"


if sys.platform == "win32":
    # Windows only: asyncio's event loop needs a local socketpair, which the socket block of the HA test
    # plugin (pytest-homeassistant-custom-component) forbids. Keep sockets limited to 127.0.0.1 instead.
    try:
        import pytest_socket
    except ImportError:
        pass
    else:
        pytest_socket.disable_socket = lambda allow_unix_socket=False: None


@pytest.fixture
def beispiel_text() -> str:
    from wago_core.exp_parser import decode_bytes

    return decode_bytes((FIXTURES / "beispiel.exp").read_bytes())


@pytest.fixture
def private_text() -> str:
    if not PRIVATE_EXP.is_file():
        pytest.skip("private projekt.exp nicht vorhanden")
    from wago_core.exp_parser import decode_bytes

    return decode_bytes(PRIVATE_EXP.read_bytes())
