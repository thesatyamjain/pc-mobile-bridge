"""Native Windows Desktop & System Tray app for PC-to-Mobile UI Bridge."""

from __future__ import annotations

import ctypes
import json
import os
import socket
import sys
import threading
import tkinter as tk
import webbrowser
import winreg

import pystray
import qrcode
import uvicorn
from PIL import Image, ImageDraw, ImageTk

from app.config import get_settings
from app.main import _get_lan_ip, app as fastapi_app


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass


def _is_windows_dark_mode() -> bool:
    try:
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except OSError:
        return False


def _apply_windows_titlebar_theme(hwnd: int, dark: bool) -> None:
    try:
        val = ctypes.c_int(1 if dark else 0)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:  # noqa: BLE001
        pass


def _make_tray_icon() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(29, 78, 216, 255))
    draw.rounded_rectangle((14, 16, 50, 42), radius=5, outline=(255, 255, 255, 255), width=3)
    draw.rectangle((25, 46, 39, 50), fill=(255, 255, 255, 255))
    return img


def _is_port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


class BridgeDesktopApp:
    """Windows 11 control window + System Tray controller."""

    def __init__(self) -> None:
        _enable_dpi_awareness()
        self.dark = _is_windows_dark_mode()
        self.palette = (
            {
                "bg": "#0D0E11",
                "card": "#16181D",
                "muted": "#1F2229",
                "border": "#292D36",
                "ink": "#F3F3F1",
                "ink2": "#989BA4",
                "accent": "#60A5FA",
                "accent_hover": "#93C5FD",
                "accent_ink": "#091324",
                "btn": "#1F2229",
                "btn_hover": "#2A2E38",
                "ok": "#34D399",
                "warn": "#F87171",
            }
            if self.dark
            else {
                "bg": "#FAF9F6",
                "card": "#FFFFFF",
                "muted": "#F1EFEA",
                "border": "#E2DFD7",
                "ink": "#141413",
                "ink2": "#575651",
                "accent": "#1D4ED8",
                "accent_hover": "#1E40AF",
                "accent_ink": "#FFFFFF",
                "btn": "#F1EFEA",
                "btn_hover": "#E5E2DA",
                "ok": "#059669",
                "warn": "#DC2626",
            }
        )

        self.cfg = get_settings()
        self.lan_ip = _get_lan_ip()
        self.base_url = f"http://{self.lan_ip}:{self.cfg.port}"
        self.browser_url = f"http://127.0.0.1:{self.cfg.port}/?token={self.cfg.token}"
        self.pair_payload = json.dumps({"url": self.base_url, "token": self.cfg.token})

        self._server: uvicorn.Server | None = None
        self._server_thread: threading.Thread | None = None
        self._tray: pystray.Icon | None = None
        self._toast_after_id: str | None = None

        self.root = tk.Tk()
        self.root.title("PC Mobile Bridge")
        self.root.configure(bg=self.palette["bg"])
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        icon_img = _make_tray_icon()
        self._win_icon = ImageTk.PhotoImage(icon_img)
        self.root.iconphoto(True, self._win_icon)

        self._build_ui()
        self.root.update_idletasks()
        w, h = 424, 668
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")

        hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
        if hwnd:
            _apply_windows_titlebar_theme(hwnd, self.dark)

        self.start_server()
        self._start_tray()
        self.root.after(1500, self._refresh_devices)

    def _flat_btn(
        self,
        parent: tk.Widget,
        text: str,
        command: object,
        primary: bool = False,
        subtle: bool = False,
    ) -> tk.Button:
        p = self.palette
        bg = p["accent"] if primary else (p["bg"] if subtle else p["btn"])
        fg = p["accent_ink"] if primary else (p["ink2"] if subtle else p["ink"])
        hover_bg = p["accent_hover"] if primary else p["btn_hover"]
        btn = tk.Button(
            parent,
            text=text,
            command=command,  # type: ignore[arg-type]
            bg=bg,
            fg=fg,
            activebackground=hover_bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            padx=14,
            pady=10,
            font=("Segoe UI", 9, "bold" if primary else "normal"),
            cursor="hand2",
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    def _build_ui(self) -> None:
        p = self.palette
        outer = tk.Frame(self.root, bg=p["bg"], padx=24, pady=22)
        outer.pack(fill="both", expand=True)

        # Header
        head = tk.Frame(outer, bg=p["bg"])
        head.pack(fill="x")
        tk.Label(
            head,
            text="PC Mobile Bridge",
            bg=p["bg"],
            fg=p["ink"],
            font=("Segoe UI", 16, "bold"),
        ).pack(side="left")

        self.status_lbl = tk.Label(
            head,
            text="Starting...",
            bg=p["muted"],
            fg=p["ink2"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.status_lbl.pack(side="right", pady=2)

        tk.Label(
            outer,
            text="Run Windows apps natively on your phone without video streaming.",
            bg=p["bg"],
            fg=p["ink2"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(4, 16))

        # Pairing Card
        card = tk.Frame(
            outer,
            bg=p["card"],
            highlightbackground=p["border"],
            highlightthickness=1,
            padx=20,
            pady=20,
        )
        card.pack(fill="x")

        qr = qrcode.QRCode(box_size=6, border=2)
        qr.add_data(self.pair_payload)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="#141413", back_color="#FFFFFF").convert("RGB")
        self._qr_photo = ImageTk.PhotoImage(qr_img)

        qr_frame = tk.Frame(card, bg="#FFFFFF", padx=10, pady=10)
        qr_frame.pack()
        tk.Label(qr_frame, image=self._qr_photo, bg="#FFFFFF").pack()

        tk.Label(
            card,
            text="Scan in PC Apps mobile client",
            bg=p["card"],
            fg=p["ink2"],
            font=("Segoe UI", 9),
        ).pack(pady=(12, 6))

        url_box = tk.Entry(
            card,
            justify="center",
            bg=p["muted"],
            fg=p["ink"],
            readonlybackground=p["muted"],
            relief="flat",
            font=("Consolas", 10),
        )
        url_box.insert(0, self.base_url)
        url_box.configure(state="readonly")
        url_box.pack(fill="x", ipady=8, pady=(0, 10))

        copy_row = tk.Frame(card, bg=p["card"])
        copy_row.pack(fill="x")
        self._flat_btn(copy_row, "Copy URL", self.copy_url).pack(side="left", expand=True, fill="x", padx=(0, 5))
        self._flat_btn(copy_row, "Copy Token", self.copy_token).pack(side="left", expand=True, fill="x", padx=(5, 0))

        # Live Device Status Card
        dev_card = tk.Frame(
            outer,
            bg=p["card"],
            highlightbackground=p["border"],
            highlightthickness=1,
            padx=14,
            pady=10,
        )
        dev_card.pack(fill="x", pady=(12, 0))

        self.devices_lbl = tk.Label(
            dev_card,
            text="Devices: none connected",
            bg=p["card"],
            fg=p["ink2"],
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.devices_lbl.pack(fill="x")

        # Inline toast feedback
        self.toast_lbl = tk.Label(
            outer,
            text="",
            bg=p["bg"],
            fg=p["accent"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        self.toast_lbl.pack(fill="x", pady=(8, 0))

        # Action Controls
        ctrl_row = tk.Frame(outer, bg=p["bg"])
        ctrl_row.pack(fill="x", pady=(8, 0))
        self.toggle_btn = self._flat_btn(ctrl_row, "Stop Server", self.toggle_server, primary=True)
        self.toggle_btn.pack(side="left", expand=True, fill="x", padx=(0, 5))
        self._flat_btn(ctrl_row, "Open Web App", lambda: webbrowser.open(self.browser_url)).pack(
            side="left", expand=True, fill="x", padx=(5, 0)
        )

        footer = tk.Frame(outer, bg=p["bg"])
        footer.pack(fill="x", pady=(8, 0))
        self._flat_btn(footer, "Minimize to Tray", self.hide_to_tray, subtle=True).pack(
            side="left", expand=True, fill="x", padx=(0, 5)
        )
        self._flat_btn(footer, "Quit", self.quit_app, subtle=True).pack(
            side="left", expand=True, fill="x", padx=(5, 0)
        )

    def _show_toast(self, message: str) -> None:
        if self._toast_after_id is not None:
            self.root.after_cancel(self._toast_after_id)
        self.toast_lbl.configure(text=message)
        self._toast_after_id = self.root.after(2200, lambda: self.toast_lbl.configure(text=""))

    def start_server(self) -> None:
        if self._server_thread and self._server_thread.is_alive():
            return
        if _is_port_in_use(self.cfg.port):
            self.status_lbl.configure(text=f"Port {self.cfg.port} busy", fg=self.palette["warn"])
            self.toggle_btn.configure(text="Retry Start")
            return
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        config = uvicorn.Config(
            fastapi_app,
            host=self.cfg.host,
            port=self.cfg.port,
            ws="websockets",
            log_level="warning",
            log_config=None,
        )
        self._server = uvicorn.Server(config)
        self._server_thread = threading.Thread(target=self._server.run, daemon=True)
        self._server_thread.start()
        self.status_lbl.configure(text=f"Running :{self.cfg.port}", fg=self.palette["ok"])
        self.toggle_btn.configure(text="Stop Server")

    def stop_server(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        self.status_lbl.configure(text="Stopped", fg=self.palette["warn"])
        self.toggle_btn.configure(text="Start Server")

    def toggle_server(self) -> None:
        if self._server_thread and self._server_thread.is_alive() and self._server and not self._server.should_exit:
            self.stop_server()
        else:
            self.start_server()

    def copy_url(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.base_url)
        self._show_toast("Server URL copied to clipboard")

    def copy_token(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.cfg.token)
        self._show_toast("Pairing token copied to clipboard")

    def hide_to_tray(self) -> None:
        self.root.withdraw()

    def show_window(self) -> None:
        self.root.after(0, self.root.deiconify)

    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("Open PC Mobile Bridge", lambda: self.show_window(), default=True),
            pystray.MenuItem("Open Web App", lambda: webbrowser.open(self.browser_url)),
            pystray.MenuItem("Quit", lambda: self.root.after(0, self.quit_app)),
        )
        self._tray = pystray.Icon("pc-mobile-bridge", _make_tray_icon(), "PC Mobile Bridge", menu)
        threading.Thread(target=self._tray.run, daemon=True).start()

    def _refresh_devices(self) -> None:
        try:
            getter = getattr(fastapi_app.state, "get_devices", None)
            devs = getter() if callable(getter) else []
            if not devs:
                self.devices_lbl.configure(text="Devices: none connected", fg=self.palette["ink2"])
            else:
                summary = ", ".join(
                    f"{d['ip']} ({d['device']}{', live' if d['live'] else ''})" for d in devs[:2]
                )
                extra = f" +{len(devs) - 2}" if len(devs) > 2 else ""
                self.devices_lbl.configure(
                    text=f"Devices ({len(devs)}): {summary}{extra}",
                    fg=self.palette["ok"],
                )
        finally:
            self.root.after(2000, self._refresh_devices)

    def quit_app(self) -> None:
        self.stop_server()
        if self._tray is not None:
            self._tray.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    BridgeDesktopApp().run()
