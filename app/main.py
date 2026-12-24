"""FastAPI server for the PC-to-Mobile Native UI Bridge."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.apps import AppCatalog
from app.config import BASE_DIR, Settings, get_settings, verify_token
from app.icons import get_app_icon_png
from app.uia_bridge import TreeBounds, UIABridge

WEB_DIR = BASE_DIR / "web"


class ActionRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=32, pattern=r"^n_\d+$")
    action: Literal["invoke", "toggle", "set_value"]
    value: str | None = Field(default=None, max_length=4096)


class KeyRequest(BaseModel):
    key: str = Field(min_length=1, max_length=16)


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def create_app(
    settings: Settings | None = None,
    catalog: AppCatalog | None = None,
    bridge: UIABridge | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    app_catalog = catalog or AppCatalog()
    uia = bridge or UIABridge(TreeBounds(max_depth=cfg.uia_max_depth, max_nodes=cfg.uia_max_nodes))
    devices_lock = threading.Lock()
    devices: dict[str, dict[str, object]] = {}

    def _device_label(ua: str | None) -> str:
        text = (ua or "").lower()
        if "okhttp" in text or "expo" in text or "android" in text:
            return "Android"
        if "iphone" in text or "ipad" in text or "cfnetwork" in text:
            return "iOS"
        if "mozilla" in text or "chrome" in text or "safari" in text:
            return "Browser"
        return "Client"

    def _touch_device(ip: str, ua: str | None, ws_delta: int = 0) -> None:
        now = time.time()
        with devices_lock:
            entry = devices.get(ip) or {"ip": ip, "device": _device_label(ua), "ws_count": 0, "last_seen": now}
            entry["device"] = _device_label(ua) if ua else entry["device"]
            entry["ws_count"] = max(0, int(entry["ws_count"]) + ws_delta)
            entry["last_seen"] = now
            devices[ip] = entry

    def get_connected_devices(ttl_s: float = 300.0) -> list[dict[str, object]]:
        now = time.time()
        with devices_lock:
            active = [
                {
                    "ip": d["ip"],
                    "device": d["device"],
                    "live": int(d["ws_count"]) > 0,
                    "last_seen": d["last_seen"],
                }
                for d in devices.values()
                if int(d["ws_count"]) > 0 or (now - float(d["last_seen"])) <= ttl_s
            ]
        active.sort(key=lambda d: (not bool(d["live"]), -float(d["last_seen"])))
        return active

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        lan_ip = _get_lan_ip()
        print(f"\n[PC-Mobile Bridge] Pairing Token: {cfg.token}")
        print(f"[PC-Mobile Bridge] Local URL : http://127.0.0.1:{cfg.port}/?token={cfg.token}")
        print(f"[PC-Mobile Bridge] Mobile URL: http://{lan_ip}:{cfg.port}/?token={cfg.token}\n")
        try:
            yield
        finally:
            uia.close()

    app = FastAPI(title="PC-to-Mobile Native UI Bridge", version="1.0.0", lifespan=lifespan)
    app.state.get_devices = get_connected_devices

    def require_auth(
        authorization: str | None = Header(default=None),
        user_agent: str | None = Header(default=None),
        x_forwarded_for: str | None = Header(default=None),
    ) -> None:
        token = None
        if authorization and authorization.startswith("Bearer "):
            token = authorization[7:].strip()
        if not verify_token(token, cfg.token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing token")
        if x_forwarded_for:
            _touch_device(x_forwarded_for.split(",")[0].strip(), user_agent)

    @app.middleware("http")
    async def track_authed_clients(request, call_next):
        resp = await call_next(request)
        if request.url.path.startswith("/api/") and request.url.path != "/api/health" and resp.status_code < 400:
            ip = request.client.host if request.client else "unknown"
            _touch_device(ip, request.headers.get("user-agent"))
        return resp

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/devices", dependencies=[Depends(require_auth)])
    def list_devices() -> dict[str, object]:
        return {"devices": get_connected_devices()}

    @app.get("/api/apps", dependencies=[Depends(require_auth)])
    def list_apps(
        q: str = Query(default="", max_length=80),
        refresh: bool = Query(default=False),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> dict[str, object]:
        apps = app_catalog.list_apps(force_refresh=refresh)
        needle = q.strip().casefold()
        if needle:
            apps = [a for a in apps if needle in a.name.casefold()]
        total = len(apps)
        return {
            "total": total,
            "apps": [a.to_public_dict() for a in apps[:limit]],
        }

    @app.post("/api/apps/{app_uid}/launch", dependencies=[Depends(require_auth)])
    def launch_app(app_uid: str) -> dict[str, object]:
        if len(app_uid) != 16 or not app_uid.isalnum():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid app id")
        launched = app_catalog.launch(app_uid)
        if launched is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="App not found")
        return {"ok": True, "app": launched.to_public_dict()}

    @app.get("/api/apps/{app_uid}/icon")
    def app_icon(
        app_uid: str,
        token: str | None = Query(default=None),
        authorization: str | None = Header(default=None),
    ) -> Response:
        bearer = authorization[7:].strip() if authorization and authorization.startswith("Bearer ") else None
        if not verify_token(bearer or token, cfg.token):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing token")
        if len(app_uid) != 16 or not app_uid.isalnum():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid app id")
        entry = app_catalog.get(app_uid)
        if entry is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="App not found")
        png = get_app_icon_png(entry.id, entry.app_id)
        if not png:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Icon unavailable")
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/api/windows", dependencies=[Depends(require_auth)])
    def list_windows() -> dict[str, object]:
        return {"windows": uia.list_windows()}

    @app.post("/api/windows/{window_id}/focus", dependencies=[Depends(require_auth)])
    def focus_window(window_id: str) -> dict[str, bool]:
        if not window_id.startswith("w_") or not window_id[2:].isdigit():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid window id")
        ok = uia.focus_window(window_id)
        if not ok:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Window not found")
        return {"ok": True}

    @app.get("/api/ui/snapshot", dependencies=[Depends(require_auth)])
    def ui_snapshot(window_id: str | None = Query(default=None, max_length=16)) -> dict[str, object]:
        return uia.get_snapshot(window_id=window_id)

    @app.post("/api/ui/action", dependencies=[Depends(require_auth)])
    def ui_action(req: ActionRequest) -> dict[str, object]:
        return uia.perform_action(req.node_id, req.action, req.value)

    @app.post("/api/ui/key", dependencies=[Depends(require_auth)])
    def ui_key(req: KeyRequest) -> dict[str, object]:
        return uia.send_key(req.key)

    @app.websocket("/ws/ui")
    async def ws_ui(websocket: WebSocket, token: str | None = Query(default=None)) -> None:
        if not verify_token(token, cfg.token):
            await websocket.close(code=4001, reason="Unauthorized")
            return
        await websocket.accept()
        client_ip = websocket.client.host if websocket.client else "unknown"
        ua = websocket.headers.get("user-agent")
        _touch_device(client_ip, ua, ws_delta=1)
        last_payload = ""
        poll_s = cfg.uia_poll_interval_ms / 1000.0
        selected_window: str | None = None

        async def receiver() -> None:
            nonlocal selected_window, last_payload
            while True:
                raw = await websocket.receive_text()
                if len(raw) > 8192:
                    continue
                msg = json.loads(raw)
                mtype = msg.get("type")
                if mtype == "refresh":
                    last_payload = ""
                elif mtype == "select_window":
                    wid = msg.get("window_id")
                    selected_window = str(wid) if wid else None
                    last_payload = ""
                elif mtype == "action":
                    req = ActionRequest(
                        node_id=str(msg.get("node_id", "")),
                        action=msg.get("action"),
                        value=msg.get("value"),
                    )
                    res = uia.perform_action(req.node_id, req.action, req.value)
                    await websocket.send_json({"type": "action_result", **res})
                    last_payload = ""
                elif mtype == "key":
                    res = uia.send_key(str(msg.get("key", "")))
                    await websocket.send_json({"type": "action_result", **res})
                    last_payload = ""

        recv_task = asyncio.create_task(receiver())
        try:
            while True:
                snap = uia.get_snapshot(window_id=selected_window)
                encoded = json.dumps(snap, sort_keys=True)
                if encoded != last_payload:
                    last_payload = encoded
                    await websocket.send_json({"type": "snapshot", **snap})
                await asyncio.sleep(poll_s)
        except WebSocketDisconnect:
            pass
        finally:
            _touch_device(client_ip, ua, ws_delta=-1)
            recv_task.cancel()

    @app.get("/", include_in_schema=False)
    def index() -> Response:
        index_file = WEB_DIR / "index.html"
        if not index_file.exists():
            return Response(status_code=404)
        return FileResponse(index_file)

    if WEB_DIR.exists():
        app.mount("/web", StaticFiles(directory=str(WEB_DIR)), name="web")

    return app


app = create_app()
