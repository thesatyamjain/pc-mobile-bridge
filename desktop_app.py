"""Native Windows Desktop & System Tray app for PC-to-Mobile UI Bridge."""

from __future__ import annotations

import json
import os
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import pystray
import qrcode
import uvicorn
from PIL import Image, ImageDraw, ImageTk

from app.config import get_settings
from app.main import _get_lan_ip, app as fastapi_app


def _make_tray_icon() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (15, 118, 110, 255))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((10, 14, 54, 44), radius=6, outline=(255, 255, 255, 255), width=4)
    draw.rectangle((24, 48, 40, 52), fill=(255, 255, 255, 255))
    return img


class BridgeDesktopApp:
    """Tkinter control window + Windows System Tray controller."""

    def __init__(self) -> None:
        self.cfg = get_settings()
        self.lan_ip = _get_lan_ip()
        self.base_url = f"http://{self.lan_ip}:{self.cfg.port}"
        self.pair_payload = json.dumps({"url": self.base_url, "token": self.cfg.token})

        self._server: uvicorn.Server | None = None
        self._server_thread: threading.Thread | None = None
        self._tray: pystray.Icon | None = None

        self.root = tk.Tk()
        self.root.title("PC Mobile Bridge")
        self.root.geometry("380x520")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        self._build_ui()
        self.start_server()
        self._start_tray()

    def _build_ui(self) -> None:
        pad = ttk.Frame(self.root, padding=18)
        pad.pack(fill="both", expand=True)

        ttk.Label(pad, text="PC Mobile Bridge", font=("Segoe UI", 15, "bold")).pack(anchor="w")
        self.status_var = tk.StringVar(value="Starting server...")
        ttk.Label(pad, textvariable=self.status_var, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 12))

        qr = qrcode.QRCode(box_size=6, border=2)
        qr.add_data(self.pair_payload)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="#17191c", back_color="#ffffff").convert("RGB")
        self._qr_photo = ImageTk.PhotoImage(qr_img)
        ttk.Label(pad, image=self._qr_photo).pack(pady=6)

        ttk.Label(pad, text="Scan with the Mobile App or open:", font=("Segoe UI", 9)).pack(pady=(8, 2))
        url_entry = ttk.Entry(pad, justify="center")
        url_entry.insert(0, self.base_url)
        url_entry.configure(state="readonly")
        url_entry.pack(fill="x", pady=(0, 8))

        btn_row = ttk.Frame(pad)
        btn_row.pack(fill="x", pady=6)
        self.toggle_btn = ttk.Button(btn_row, text="Stop Server", command=self.toggle_server)
        self.toggle_btn.pack(side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(btn_row, text="Copy Token", command=self.copy_token).pack(side="left", expand=True, fill="x", padx=(4, 0))

        ttk.Button(pad, text="Minimize to Tray", command=self.hide_to_tray).pack(fill="x", pady=(6, 0))
        ttk.Button(pad, text="Quit Bridge", command=self.quit_app).pack(fill="x", pady=(6, 0))

    def start_server(self) -> None:
        if self._server_thread and self._server_thread.is_alive():
            return
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        config = uvicorn.Config(
            fastapi_app,
            host=self.cfg.host,
            port=self.cfg.port,
            log_level="warning",
            log_config=None,
        )
        self._server = uvicorn.Server(config)
        self._server_thread = threading.Thread(target=self._server.run, daemon=True)
        self._server_thread.start()
        self.status_var.set(f"Running on {self.base_url}")
        self.toggle_btn.configure(text="Stop Server")

    def stop_server(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        self.status_var.set("Server stopped")
        self.toggle_btn.configure(text="Start Server")

    def toggle_server(self) -> None:
        if self._server_thread and self._server_thread.is_alive() and self._server and not self._server.should_exit:
            self.stop_server()
        else:
            self.start_server()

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
            pystray.MenuItem("Quit", lambda: self.root.after(0, self.quit_app)),
        )
        self._tray = pystray.Icon("pc-mobile-bridge", _make_tray_icon(), "PC Mobile Bridge", menu)
        threading.Thread(target=self._tray.run, daemon=True).start()

    def quit_app(self) -> None:
        self.stop_server()
        if self._tray is not None:
            self._tray.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    BridgeDesktopApp().run()
