"""Automated tests for PC-to-Mobile Native UI Bridge."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.apps import AppCatalog, InstalledApp
from app.config import Settings, verify_token
from app.main import create_app
from app.uia_bridge import count_interactive_nodes, serialize_control_node


class FakeCatalog(AppCatalog):
    def __init__(self) -> None:
        super().__init__()
        self.launched: list[str] = []
        self._sample = InstalledApp(
            id="0123456789abcdef",
            name="Notepad",
            app_id="Microsoft.WindowsNotepad!App",
            folder="Accessories",
        )

    def list_apps(self, force_refresh: bool = False) -> list[InstalledApp]:
        return [self._sample]

    def get(self, app_uid: str) -> InstalledApp | None:
        return self._sample if app_uid == self._sample.id else None

    def launch(self, app_uid: str) -> InstalledApp | None:
        if app_uid != self._sample.id:
            return None
        self.launched.append(app_uid)
        return self._sample


class FakeBridge:
    def __init__(self) -> None:
        self.actions: list[tuple[str, str, str | None]] = []

    def close(self) -> None:
        pass

    def list_windows(self) -> list[dict[str, str]]:
        return [{"id": "w_0", "name": "Notepad"}]

    def focus_window(self, window_id: str) -> bool:
        return window_id == "w_0"

    def get_snapshot(self, window_id: str | None = None) -> dict[str, object]:
        btn = serialize_control_node("n_1", "ButtonControl", "Save", True)
        tree = serialize_control_node("n_0", "WindowControl", "Notepad", True, children=[btn])
        return {
            "window_title": "Notepad",
            "has_semantic_ui": True,
            "truncated": False,
            "node_count": 2,
            "tree": tree,
        }

    def perform_action(self, node_id: str, action: str, value: str | None = None) -> dict[str, object]:
        self.actions.append((node_id, action, value))
        return {"ok": True}

    def send_key(self, key: str) -> dict[str, object]:
        return {"ok": key == "{Enter}"}


def _client() -> tuple[TestClient, FakeCatalog, FakeBridge]:
    cfg = Settings(
        host="127.0.0.1",
        port=8765,
        token="test-secret-token-123",
        uia_max_depth=5,
        uia_max_nodes=100,
        uia_poll_interval_ms=300,
    )
    catalog = FakeCatalog()
    bridge = FakeBridge()
    app = create_app(settings=cfg, catalog=catalog, bridge=bridge)  # type: ignore[arg-type]
    return TestClient(app), catalog, bridge


def test_verify_token_constant_time() -> None:
    assert verify_token("abc", "abc") is True
    assert verify_token("abc", "abd") is False
    assert verify_token(None, "abc") is False
    assert verify_token("", "abc") is False


def test_auth_required_on_api() -> None:
    client, _, _ = _client()
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/apps").status_code == 401
    assert client.get("/api/apps", headers={"Authorization": "Bearer wrong"}).status_code == 401
    res = client.get("/api/apps", headers={"Authorization": "Bearer test-secret-token-123"})
    assert res.status_code == 200
    assert res.json()["total"] == 1


def test_launch_allowlist_and_validation() -> None:
    client, catalog, _ = _client()
    hdr = {"Authorization": "Bearer test-secret-token-123"}
    assert client.post("/api/apps/bad-id/launch", headers=hdr).status_code == 400
    assert client.post("/api/apps/ffffffffffffffff/launch", headers=hdr).status_code == 404
    ok = client.post("/api/apps/0123456789abcdef/launch", headers=hdr)
    assert ok.status_code == 200
    assert catalog.launched == ["0123456789abcdef"]


def test_action_validation_and_execution() -> None:
    client, _, bridge = _client()
    hdr = {"Authorization": "Bearer test-secret-token-123"}
    bad = client.post("/api/ui/action", headers=hdr, json={"node_id": "../bad", "action": "invoke"})
    assert bad.status_code == 422
    good = client.post(
        "/api/ui/action",
        headers=hdr,
        json={"node_id": "n_1", "action": "set_value", "value": "hello"},
    )
    assert good.status_code == 200
    assert bridge.actions == [("n_1", "set_value", "hello")]


def test_websocket_auth_and_snapshot() -> None:
    client, _, bridge = _client()
    with client.websocket_connect("/ws/ui?token=test-secret-token-123") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snapshot"
        assert msg["window_title"] == "Notepad"
        ws.send_json({"type": "action", "node_id": "n_1", "action": "invoke"})
        res = ws.receive_json()
        assert res == {"type": "action_result", "ok": True}
    assert ("n_1", "invoke", None) in bridge.actions


def test_count_interactive_nodes_ignores_window_chrome() -> None:
    chrome_close = serialize_control_node("n_1", "ButtonControl", "Close", True)
    chrome_min = serialize_control_node("n_2", "ButtonControl", "Minimize", True)
    win = serialize_control_node("n_0", "WindowControl", "CustomGame", True, children=[chrome_close, chrome_min])
    assert count_interactive_nodes(win) == 0

    real_btn = serialize_control_node("n_3", "ButtonControl", "Save", True)
    win["children"].append(real_btn)
    assert count_interactive_nodes(win) == 1


def test_app_icon_auth_and_validation() -> None:
    client, _, _ = _client()
    assert client.get("/api/apps/0123456789abcdef/icon").status_code == 401
    assert client.get("/api/apps/bad/icon?token=test-secret-token-123").status_code == 400
    assert client.get("/api/apps/ffffffffffffffff/icon?token=test-secret-token-123").status_code == 404


def test_devices_status_tracks_authenticated_client() -> None:
    client, _, _ = _client()
    hdr = {"Authorization": "Bearer test-secret-token-123", "User-Agent": "okhttp/4.12.0"}
    assert client.get("/api/devices").status_code == 401
    assert client.get("/api/apps", headers=hdr).status_code == 200
    devs = client.get("/api/devices", headers=hdr).json()["devices"]
    assert len(devs) == 1
    assert devs[0]["device"] == "Android"
