"""The fork web-bridge shim's '+' Files / drop attach, end to end on upstream's routes.

``apps/desktop/src/web-bridge-shim.ts`` stages picked bytes with upstream's multipart
``POST /api/chat/file-upload`` (the fork's own JSON upload route is retired, t_603778d7), then the
composer attaches the staged path the way every remote pick is attached: it reads the bytes
back through ``GET /api/fs/read-data-url`` and calls ``file.attach`` with the picked name. The shim's
request shape (field ``file``, session-token header, no ``profile``) is pinned in
``web-bridge-shim.test.ts``; this replays it against the real routes and RPC.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hermes_cli import web_server
from tui_gateway import server

_TOKEN = "shim-test-token"
_PICKED = "Quarterly Report v2.txt"


@pytest.fixture
def webapp(tmp_path: Path, monkeypatch) -> TestClient:
    home = tmp_path / "hermes-home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(web_server, "_SESSION_TOKEN", _TOKEN)
    monkeypatch.setattr(web_server.app.state, "auth_required", False, raising=False)
    monkeypatch.setattr(web_server.app.state, "bound_host", "127.0.0.1", raising=False)
    # Upstream serves the browser file routes on the gateway Webapp surface only.
    monkeypatch.setattr(web_server.app.state, "ui_surface", "webapp", raising=False)
    client = TestClient(web_server.app, base_url="http://127.0.0.1")
    client.headers["X-Hermes-Session-Token"] = _TOKEN
    return client


@pytest.fixture
def session(tmp_path: Path, monkeypatch) -> dict:
    record = {
        "profile_home": str(tmp_path / "hermes-home"),
        "cwd": str(tmp_path / "workspace"),
        "attached_images": [],
        "running": False,
        "history_lock": threading.Lock(),
    }
    (tmp_path / "workspace").mkdir()
    monkeypatch.setattr(server, "_sessions", {"web": record})
    return record


def test_a_shim_pick_reaches_the_agent_session(webapp, session, tmp_path):
    body = b"revenue up 12%\n"
    with webapp:
        staged = webapp.post("/api/chat/file-upload", files={"file": (_PICKED, body, "text/plain")})
        assert staged.status_code == 200, staged.text
        path = staged.json()["path"]
        # The staged basename is internal; the shim keeps _PICKED as the chip's display name.
        assert Path(path).parent == tmp_path / "hermes-home" / "uploads"
        assert Path(path).name.endswith("Quarterly-Report-v2.txt")

        read_back = webapp.get("/api/fs/read-data-url", params={"path": path})
        assert read_back.status_code == 200, read_back.text

    attached = server._methods["file.attach"](1, {
        "session_id": "web", "name": _PICKED, "path": path, "data_url": read_back.json()["dataUrl"],
    })

    result = attached["result"]
    assert result["attached"] is True
    stored = Path(result["path"])
    assert stored.read_bytes() == body
    assert stored.parent == tmp_path / "hermes-home" / "attachments"
    assert result["ref_text"].startswith("@file:")
    assert "Quarterly-Report-v2.txt" in result["ref_text"]
