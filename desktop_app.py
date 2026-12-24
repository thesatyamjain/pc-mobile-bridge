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
from tkinter import messagebox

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
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(15, 118, 110, 255))
    draw.rounded_rectangle((14, 16, 50, 42), radius=5, outline=(255, 255, 255, 255), width=3)
    draw.rectangle((25, 46, 39, 50), fill=(255, 255, 255, 255))
    return img


def _is_port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


class BridgeDesktopApp:
    """Modern Windows control window + System Tray controller."""

    def __init__(self) -> None:
        _enable_dpi_awareness()
        self.dark = _is_windows_dark_mode()
        self.palette = (
            {
                "bg": "#181A1F",
                "card": "#22252C",
                "border": "#303540",
                "ink": "#F3F4F6",
                "muted": "#9CA3AF",
                "accent": "#14B8A6",
                "accent_ink": "#071B18",
                "btn": "#2B2F38",
                "btn_hover": "#363B46",
                "ok": "#34D399",
                "warn": "#F87171",
            }
            if self.dark
            else {
                "bg": "#F3F4F6",
                "card": "#FFFFFF",
                "border": "#E5E7EB",
                "ink": "#111827",
                "muted": "#6B7280",
                "accent": "#0F766E",
                "accent_ink": "#FFFFFF",
                "btn": "#E5E7EB",
                "btn_hover": "#D1D5DB",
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
        w, h = 420, 660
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
    ) -> tk.Button:
        p = self.palette
        bg = p["accent"] if primary else p["btn"]
        fg = p["accent_ink"] if primary else p["ink"]
        hover_bg = bg if primary else p["btn_hover"]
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
            pady=9,
            font=("Segoe UI", 9, "bold" if primary else "normal"),
            cursor="hand2",
        )
        if not primary:
            btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg))
            btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    def _build_ui(self) -> None:
        p = self.palette
        outer = tk.Frame(self.root, bg=p["bg"], padx=22, pady=20)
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
            bg=p["bg"],
            fg=p["muted"],
            font=("Segoe UI", 9, "bold"),
        )
        self.status_lbl.pack(side="right", pady=4)

        tk.Label(
            outer,
            text="Pair your phone to run Windows apps with native mobile controls.",
            bg=p["bg"],
            fg=p["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 14))

        # QR Card
        card = tk.Frame(
            outer,
            bg=p["card"],
            highlightbackground=p["border"],
            highlightthickness=1,
            padx=18,
            pady=18,
        )
        card.pack(fill="x")

        qr = qrcode.QRCode(box_size=6, border=2)
        qr.add_data(self.pair_payload)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="#111827", back_color="#FFFFFF").convert("RGB")
        self._qr_photo = ImageTk.PhotoImage(qr_img)

        qr_frame = tk.Frame(card, bg="#FFFFFF", padx=8, pady=8)
        qr_frame.pack()
        tk.Label(qr_frame, image=self._qr_photo, bg="#FFFFFF").pack()

        tk.Label(
            card,
            text="Scan in the PC Apps mobile app",
            bg=p["card"],
            fg=p["muted"],
            font=("Segoe UI", 9),
        ).pack(pady=(12, 4))

        url_box = tk.Entry(
            card,
            justify="center",
            bg=p["bg"],
            fg=p["ink"],
            readonlybackground=p["bg"],
            relief="flat",
            font=("Consolas", 10),
        )
        url_box.insert(0, self.base_url)
        url_box.configure(state="readonly")
        url_box.pack(fill="x", ipady=6, pady=(2, 10))

        copy_row = tk.Frame(card, bg=p["card"])
        copy_row.pack(fill="x")
        self._flat_btn(copy_row, "Copy URL", self.copy_url).pack(side="left", expand=True, fill="x", padx=(0, 5))
        self._flat_btn(copy_row, "Copy Token", self.copy_token).pack(side="left", expand=True, fill="x", padx=(5, 0))

        self.devices_lbl = tk.Label(
            outer,
            text="Devices: waiting for connection...",
            bg=p["bg"],
            fg=p["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.devices_lbl.pack(fill="x", pady=(12, 0))

        # Server & App Controls
        ctrl_row = tk.Frame(outer, bg=p["bg"])
        ctrl_row.pack(fill="x", pady=(14, 0))
        self.toggle_btn = self._flat_btn(ctrl_row, "Stop Server", self.toggle_server, primary=True)
        self.toggle_btn.pack(side="left", expand=True, fill="x", padx=(0, 5))
        self._flat_btn(ctrl_row, "Open Web App", lambda: webbrowser.open(self.browser_url)).pack(
            side="left", expand=True, fill="x", padx=(5, 0)
        )

        footer = tk.Frame(outer, bg=p["bg"])
        footer.pack(fill="x", pady=(10, 0))
        self._flat_btn(footer, "Minimize to Tray", self.hide_to_tray).pack(side="left", expand=True, fill="x", padx=(0, 5))
        self._flat_btn(footer, "Quit", self.quit_app).pack(side="left", expand=True, fill="x", padx=(5, 0))

    def start_server(self) -> None:
        if self._server_thread and self._server_thread.is_alive():
            return
        if _is_port_in_use(self.cfg.port):
            self.status_lbl.configure(text=f"Port {self.cfg.port} in use", fg=self.palette["warn"])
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
        messagebox.showinfo("Copied", f"Server URL copied:\n{self.base_url}")

    def copy_token(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.cfg.token)
        messagebox.showinfo("Copied", "Pairing token copied to clipboard.")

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
                self.devices_lbl.configure(text="Devices: none connected", fg=self.palette["muted"])
            else:
                summary = ", ".join(
                    f"{d['ip']} ({d['device']}{', live' if d['live'] else ''})" for d in devs[:3]
                )
                extra = f" +{len(devs) - 3}" if len(devs) > 3 else ""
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
