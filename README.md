```markdown
# Pocket Deck

**Turn any spare smartphone or tablet into a low-latency, context-aware Studio Stream Deck over your local network.**

Pocket Deck pairs a tactile **Split Studio Console** web/PWA interface with a lightweight Python FastAPI backend. Unlike basic macro pads that fire blind keystrokes, Pocket Deck maintains a real-time two-way WebSocket connection with your PC—synchronizing live system volume, microphone mute state, active media playback (`Play`/`Pause`), CPU/RAM telemetry, and active application profiles.

---

## Key Features

- **Context-Aware Auto-Profiles:** Automatically switches your button matrix when you focus **Cursor / VS Code**, **Chrome / Edge**, **Windows Terminal**, or your **Desktop**, with one-tap manual pinning (`AUTO` / `PIN`).
- **Two-Way Windows Core Audio (`pycaw`):** Capacitive vertical volume fader, OS-level microphone mute toggle with live status badge, and one-tap switching between Speakers and Headphones.
- **Live Media Transport Sync (Windows SMTC):** Detects background playback (YouTube, Spotify, local players) via WinRT and dynamically toggles the transport key between `Play` and `Pause`.
- **Live System Telemetry:** Real-time `CPU` and `RAM` utilization readouts in the top telemetry bar with visual load thresholds.
- **Zero-Friction QR Pairing & Hardened Security:** Generates a 256-bit local secret and terminal QR code on startup, enforcing `Bearer` authentication and anti-CSRF headers across all HTTP and WebSocket endpoints.
- **Mobile Keep-Awake Engine:** Prevents Android and iOS screens from sleeping over local HTTP connections without requiring self-signed TLS certificates.

---

## System Architecture

```text
┌─────────────────────────────┐         WebSocket (/ws) + REST         ┌──────────────────────────────────┐
│     Phone / Tablet PWA      │ ◄────────────────────────────────────► │         FastAPI Server           │
│  (static/index.html)        │   Bearer Token + Anti-CSRF Header      │           (server.py)            │
│                             │                                        │                                  │
│  • 4x3 Tactile Key Matrix   │                                        │  ├── security.py (Token + QR)    │
│  • Vertical Volume Fader    │                                        │  ├── models.py (Pydantic v2)     │
│  • Mic & Output Switches    │                                        │  ├── registry.py (Dispatcher)    │
│  • Live Profile & Telemetry │                                        │  ├── context_monitor.py (Win32)  │
└─────────────────────────────┘                                        │  ├── audio_manager.py (pycaw)    │
                                                                       │  ├── media_manager.py (SMTC)     │
                                                                       │  └── actions.py (OS Executors)   │

## Quickstart
```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -e .

uvicorn server:app --host 0.0.0.0 --port 8000
```
