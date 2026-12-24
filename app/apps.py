"""Windows installed app discovery and allowlisted launcher."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class InstalledApp:
    id: str
    name: str
    app_id: str
    folder: str | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "app_id": self.app_id,
            "folder": self.folder,
        }


def _make_id(app_id: str) -> str:
    return hashlib.sha256(app_id.encode("utf-8")).hexdigest()[:16]


def _is_safe_app_id(app_id: str) -> bool:
    return bool(app_id) and not any(ord(c) < 32 for c in app_id)


def _scan_start_menu_folders() -> dict[str, str]:
    """Map shortcut stem (casefolded) -> top-level Start Menu folder name."""
    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    ]
    folders: dict[str, str] = {}
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if path.suffix.lower() not in (".lnk", ".url"):
                continue
            rel = path.relative_to(root)
            if len(rel.parts) > 1:
                folders.setdefault(path.stem.casefold(), rel.parts[0])
    return folders


def query_windows_start_apps(timeout_s: float = 8.0) -> list[InstalledApp]:
    """Discover installed Win32 and UWP apps via Windows Get-StartApps."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    raw: Any = json.loads(proc.stdout)
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []

    folder_map = _scan_start_menu_folders()
    seen: set[str] = set()
    apps: list[InstalledApp] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        app_id = str(item.get("AppID") or "").strip()
        if not name or not _is_safe_app_id(app_id):
            continue
        uid = _make_id(app_id)
        if uid in seen:
            continue
        seen.add(uid)
        apps.append(InstalledApp(id=uid, name=name, app_id=app_id, folder=folder_map.get(name.casefold())))

    apps.sort(key=lambda a: a.name.casefold())
    return apps


class AppCatalog:
    """Thread-safe cache and allowlist for discovered Windows apps."""

    def __init__(self, cache_ttl_s: float = 120.0) -> None:
        self._lock = threading.Lock()
        self._cache_ttl_s = cache_ttl_s
        self._last_refresh = 0.0
        self._apps: dict[str, InstalledApp] = {}

    def list_apps(self, force_refresh: bool = False) -> list[InstalledApp]:
        with self._lock:
            stale = (time.monotonic() - self._last_refresh) > self._cache_ttl_s
            if force_refresh or stale or not self._apps:
                discovered = query_windows_start_apps()
                self._apps = {a.id: a for a in discovered}
                self._last_refresh = time.monotonic()
            return list(self._apps.values())

    def get(self, app_uid: str) -> InstalledApp | None:
        with self._lock:
            if not self._apps:
                discovered = query_windows_start_apps()
                self._apps = {a.id: a for a in discovered}
                self._last_refresh = time.monotonic()
            return self._apps.get(app_uid)

    def launch(self, app_uid: str) -> InstalledApp | None:
        entry = self.get(app_uid)
        if entry is None:
            return None
        # Allowlisted launch via Windows AppsFolder; list args with shell=False.
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{entry.app_id}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return entry
