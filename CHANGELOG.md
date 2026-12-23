# Changelog

## 2026-12-23
### Added
- Native Windows desktop & system tray app (`desktop_app.py`) with QR code pairing and PyInstaller build support.
- Native Android & iOS Expo React Native app (`mobile/`) with QR scanner, searchable App Drawer, haptic feedback, and live UIA renderer.
- Initial production-ready PC-to-Mobile UI Automation bridge server (`app/`) with token auth, allowlisted Windows app discovery/launch, and bounded UIA tree serialization.
- Mobile-first responsive PWA client (`web/`) with pairing gate, searchable App Drawer, and native UI control renderer.
- Automated pytest suite (`tests/test_bridge.py`) covering authentication, allowlist enforcement, tree bounds, and WebSocket/REST APIs.
