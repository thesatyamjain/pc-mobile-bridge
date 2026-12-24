"""Dedicated STA COM worker for bounded Windows UI Automation (UIA) snapshots and actions."""

from __future__ import annotations

import queue
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Callable

# Maps Windows UIA ControlTypeName to semantic mobile UI kinds.
CONTROL_KIND_MAP: dict[str, str] = {
    "ButtonControl": "button",
    "SplitButtonControl": "button",
    "EditControl": "input",
    "DocumentControl": "textarea",
    "TextControl": "text",
    "CheckBoxControl": "checkbox",
    "RadioButtonControl": "radio",
    "ComboBoxControl": "select",
    "ListControl": "list",
    "ListItemControl": "list_item",
    "MenuItemControl": "menu_item",
    "TabControl": "tab_bar",
    "TabItemControl": "tab",
    "SliderControl": "slider",
    "HyperlinkControl": "link",
    "TreeItemControl": "list_item",
    "DataItemControl": "list_item",
    "MenuBarControl": "container",
    "MenuControl": "container",
    "ToolBarControl": "container",
    "GroupControl": "container",
    "PaneControl": "container",
    "WindowControl": "window",
    "CustomControl": "container",
}

INTERACTIVE_KINDS = {
    "button",
    "input",
    "textarea",
    "checkbox",
    "radio",
    "select",
    "list_item",
    "menu_item",
    "tab",
    "slider",
    "link",
}

CHROME_BUTTON_NAMES = {"Minimize", "Maximize", "Restore", "Close", "System"}
CHROME_PREFIXES = ("Minimize", "Minimise", "Maximize", "Maximise", "Restore", "Close")
CHROME_AUTOMATION_IDS = {"Minimize", "Maximize", "Restore", "Close", "SystemMenuBar"}
ALLOWED_SPECIAL_KEYS = {"{Enter}", "{Back}", "{Tab}", "{Esc}", "{Up}", "{Down}", "{Left}", "{Right}"}


def _is_window_chrome(ctype: str, name: str, automation_id: str) -> bool:
    if ctype == "TitleBarControl":
        return True
    if automation_id in CHROME_AUTOMATION_IDS:
        return True
    if ctype == "MenuBarControl" and name == "System":
        return True
    if ctype in ("ButtonControl", "MenuItemControl") and (name == "System" or name.startswith(CHROME_PREFIXES)):
        return True
    return False


@dataclass(frozen=True)
class TreeBounds:
    max_depth: int = 7
    max_nodes: int = 250


def serialize_control_node(
    node_id: str,
    control_type: str,
    name: str,
    is_enabled: bool,
    value: str | None = None,
    checked: bool | None = None,
    is_password: bool = False,
    rect: list[int] | None = None,
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pure serializer for a UIA control node (also used in unit tests)."""
    kind = CONTROL_KIND_MAP.get(control_type, "container")
    return {
        "id": node_id,
        "kind": kind,
        "control_type": control_type,
        "name": name,
        "enabled": is_enabled,
        "value": value,
        "checked": checked,
        "is_password": is_password,
        "rect": rect,
        "children": children or [],
    }


def count_interactive_nodes(node: dict[str, Any]) -> int:
    """Count meaningful non-titlebar interactive controls in a serialized tree."""
    count = 0
    if node.get("kind") in INTERACTIVE_KINDS and node.get("name") not in CHROME_BUTTON_NAMES:
        count += 1
    for child in node.get("children", []):
        count += count_interactive_nodes(child)
    return count


class UIABridge:
    """Runs all UIA calls on a single STA COM thread to avoid cross-thread COM errors."""

    def __init__(self, bounds: TreeBounds | None = None) -> None:
        self._bounds = bounds or TreeBounds()
        self._tasks: queue.Queue[tuple[Callable[[], Any], Future[Any]] | None] = queue.Queue()
        self._node_refs: dict[str, Any] = {}
        self._window_refs: dict[str, Any] = {}
        self._thread = threading.Thread(target=self._worker_loop, name="uia-sta-worker", daemon=True)
        self._thread.start()

    def _worker_loop(self) -> None:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            while True:
                item = self._tasks.get()
                if item is None:
                    break
                fn, fut = item
                try:
                    fut.set_result(fn())
                except Exception as exc:  # noqa: BLE001
                    fut.set_exception(exc)

    def _run(self, fn: Callable[[], Any], timeout_s: float = 5.0) -> Any:
        fut: Future[Any] = Future()
        self._tasks.put((fn, fut))
        return fut.result(timeout=timeout_s)

    def close(self) -> None:
        self._tasks.put(None)

    def list_windows(self) -> list[dict[str, Any]]:
        def _impl() -> list[dict[str, Any]]:
            import uiautomation as auto

            root = auto.GetRootControl()
            windows: list[dict[str, Any]] = []
            new_refs: dict[str, Any] = {}
            idx = 0
            for child in root.GetChildren():
                if idx >= 40:
                    break
                if child.ControlTypeName != "WindowControl":
                    continue
                name = (child.Name or "").strip()
                if not name or child.IsOffscreen:
                    continue
                wid = f"w_{idx}"
                idx += 1
                new_refs[wid] = child
                windows.append({"id": wid, "name": name})
            self._window_refs = new_refs
            return windows

        return self._run(_impl)

    def focus_window(self, window_id: str) -> bool:
        def _impl() -> bool:
            win = self._window_refs.get(window_id)
            if win is None:
                return False
            win.SetFocus()
            return True

        return self._run(_impl)

    def get_snapshot(self, window_id: str | None = None) -> dict[str, Any]:
        def _impl() -> dict[str, Any]:
            import uiautomation as auto

            target = self._window_refs.get(window_id) if window_id else None
            if target is None:
                fg_hwnd = auto.GetForegroundWindow()
                fg = auto.ControlFromHandle(fg_hwnd) if fg_hwnd else None
                if fg is not None and (getattr(fg, "Name", "") or "").strip():
                    target = fg
                else:
                    for ch in auto.GetRootControl().GetChildren():
                        if ch.ControlTypeName == "WindowControl" and not ch.IsOffscreen and (ch.Name or "").strip():
                            target = ch
                            break
            if target is None:
                return {
                    "window_title": "",
                    "has_semantic_ui": False,
                    "truncated": False,
                    "node_count": 0,
                    "tree": None,
                }

            new_refs: dict[str, Any] = {}
            counter = 0
            truncated = False

            def walk(ctrl: Any, depth: int) -> dict[str, Any] | None:
                nonlocal counter, truncated
                if counter >= self._bounds.max_nodes:
                    truncated = True
                    return None
                if depth > self._bounds.max_depth:
                    truncated = True
                    return None
                try:
                    if ctrl.IsOffscreen:
                        return None
                    ctype = ctrl.ControlTypeName or "CustomControl"
                    name = (ctrl.Name or "").strip()
                    auto_id = (getattr(ctrl, "AutomationId", "") or "").strip()
                    if depth > 0 and _is_window_chrome(ctype, name, auto_id):
                        return None
                    enabled = bool(ctrl.IsEnabled)
                    is_password = bool(getattr(ctrl, "IsPassword", False))
                    rect_list: list[int] | None = None
                    try:
                        br = ctrl.BoundingRectangle
                        if br and br.right > br.left and br.bottom > br.top:
                            rect_list = [int(br.left), int(br.top), int(br.right), int(br.bottom)]
                    except Exception:  # noqa: BLE001
                        rect_list = None
                except Exception:  # noqa: BLE001
                    return None

                nid = f"n_{counter}"
                counter += 1
                new_refs[nid] = ctrl

                value: str | None = None
                if ctype in ("EditControl", "DocumentControl", "ComboBoxControl", "SliderControl"):
                    try:
                        vp = ctrl.GetValuePattern()
                        if vp is not None:
                            value = "" if is_password else str(vp.Value or "")
                    except Exception:  # noqa: BLE001
                        value = None

                checked: bool | None = None
                if ctype == "CheckBoxControl":
                    try:
                        tp = ctrl.GetTogglePattern()
                        if tp is not None:
                            checked = tp.ToggleState == 1
                    except Exception:  # noqa: BLE001
                        checked = None
                elif ctype == "RadioButtonControl":
                    try:
                        sp = ctrl.GetSelectionItemPattern()
                        if sp is not None:
                            checked = bool(sp.IsSelected)
                    except Exception:  # noqa: BLE001
                        checked = None

                children_out: list[dict[str, Any]] = []
                if depth < self._bounds.max_depth and counter < self._bounds.max_nodes:
                    try:
                        raw_children = ctrl.GetChildren()
                    except Exception:  # noqa: BLE001
                        raw_children = []
                    for ch in raw_children:
                        if counter >= self._bounds.max_nodes:
                            truncated = True
                            break
                        serialized = walk(ch, depth + 1)
                        if serialized is not None:
                            children_out.append(serialized)

                return serialize_control_node(
                    node_id=nid,
                    control_type=ctype,
                    name=name,
                    is_enabled=enabled,
                    value=value,
                    checked=checked,
                    is_password=is_password,
                    rect=rect_list,
                    children=children_out,
                )

            tree = walk(target, 0)
            self._node_refs = new_refs
            title = (target.Name or "").strip() if tree else ""
            semantic_count = count_interactive_nodes(tree) if tree else 0
            return {
                "window_title": title,
                "has_semantic_ui": semantic_count > 0,
                "truncated": truncated,
                "node_count": counter,
                "tree": tree,
            }

        return self._run(_impl)

    def perform_action(self, node_id: str, action: str, value: str | None = None) -> dict[str, Any]:
        def _impl() -> dict[str, Any]:
            ctrl = self._node_refs.get(node_id)
            if ctrl is None:
                return {"ok": False, "error": "Control not found in current snapshot; refresh UI."}

            if action == "invoke":
                try:
                    ip = ctrl.GetInvokePattern()
                    if ip is not None:
                        ip.Invoke()
                        return {"ok": True}
                except Exception:  # noqa: BLE001
                    pass
                try:
                    sp = ctrl.GetSelectionItemPattern()
                    if sp is not None:
                        sp.Select()
                        return {"ok": True}
                except Exception:  # noqa: BLE001
                    pass
                try:
                    ctrl.Click(simulateMove=False)
                    return {"ok": True}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": str(exc)}

            if action == "toggle":
                try:
                    tp = ctrl.GetTogglePattern()
                    if tp is not None:
                        tp.Toggle()
                        return {"ok": True}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": str(exc)}
                return {"ok": False, "error": "Control does not support toggle."}

            if action == "set_value":
                text = "" if value is None else str(value)[:4096]
                try:
                    vp = ctrl.GetValuePattern()
                    if vp is not None and not vp.IsReadOnly:
                        vp.SetValue(text)
                        return {"ok": True}
                except Exception:  # noqa: BLE001
                    pass
                try:
                    ctrl.SetFocus()
                    ctrl.SendKeys("{Ctrl}a{Back}" + text, waitTime=0.05)
                    return {"ok": True}
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": str(exc)}

            return {"ok": False, "error": f"Unsupported action: {action}"}

        return self._run(_impl)

    def send_key(self, key: str) -> dict[str, Any]:
        if key not in ALLOWED_SPECIAL_KEYS:
            return {"ok": False, "error": "Unsupported key."}

        def _impl() -> dict[str, Any]:
            import uiautomation as auto

            fg_hwnd = auto.GetForegroundWindow()
            win = auto.ControlFromHandle(fg_hwnd) if fg_hwnd else None
            if win is None:
                return {"ok": False, "error": "No active window."}
            win.SendKeys(key, waitTime=0.05)
            return {"ok": True}

        return self._run(_impl)
