# PC-to-Mobile Native UI Bridge

Run Windows-installed desktop apps from any mobile phone or tablet with a **native, responsive mobile layout** — **without video streaming**.

## How It Works
1. **App Drawer:** Discovers installed Windows apps (Start Menu & UWP) and displays them in a mobile app drawer.
2. **Allowlisted Launch:** Tapping an app launches it on your Windows PC by its discovered App ID (no arbitrary shell execution).
3. **Semantic UI Bridge (No Video):** A dedicated Windows UI Automation (UIA) worker reads the active app window's live control tree (buttons, inputs, lists, menus, tabs, checkboxes) and streams structured JSON over WebSocket to a responsive PWA on your phone.

## Limitations
- **Standard UI apps** (Notepad, Calculator, File Explorer, Settings, Win32/WPF/WinUI forms) work natively.
- **Custom-drawn / GPU apps** (games, Photoshop, video editors) do not expose a UIA tree and will show a notice instead of controls.

## Quick Start (Native Apps)

### 1. Windows PC Desktop App
```powershell
.\.venv\Scripts\python.exe desktop_app.py
```
To package as a standalone Windows `.exe`:
```powershell
.\.venv\Scripts\pyinstaller.exe --onefile --windowed --name PCMobileBridge desktop_app.py
```

### 2. Mobile App (Android & iOS — Expo React Native)
```powershell
cd mobile
npx expo start
```
Open in **Expo Go** on Android/iOS (or build `.apk`/`.ipa` with `eas build`) and tap **Scan PC QR Code** to pair with the Windows app.

## Quick Start (Headless Server + Browser PWA)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8765
```
Open the printed URL + pairing token on your phone browser (or use Tailscale for remote access) and tap **Add to Home Screen**.

## Tests
```powershell
.\.venv\Scripts\pytest.exe -v
```
