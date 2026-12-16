# Testing Pocket Deck

This page explains what the automated checks prove on each operating system, what they cannot prove, and how to check a real Mac by hand. To run the checks locally, see [CONTRIBUTING.md](CONTRIBUTING.md#local-quality-gates).

## What CI checks

Every pull request into `main`, and every push to `main`, runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

| Job | Runs on | What it proves |
| :--- | :--- | :--- |
| `quality-and-tests` | Ubuntu, Windows and macOS, each with Python 3.11 and 3.12 | Formatting (`ruff format --check`), lint (`ruff check`), strict typing (`mypy` for that OS), and the full test suite with at least 80% coverage. Hardware calls are replaced by fakes, so the suite proves the logic and the API contract on each OS, not the effect on real devices. |
| `packaging-smoke-test` | Ubuntu, Windows and macOS | The non-editable wheel installs, `pocket-deck --help` runs, and the packaged config and web assets load outside the repository (`scripts/smoke_wheel.py`). |
| `dependency-audit` | Ubuntu | `pip-audit` reports known vulnerabilities in dependencies. It does not block a merge. |
| `linux-audio-integration` | Ubuntu | Starts a real PulseAudio server with virtual speakers, headphones and microphone, then checks volume, mute, mic mute and output switching through `pactl`. |

Some Linux tests inside `quality-and-tests` use real system services when the runner has them, and skip otherwise:

- **Media, MPRIS**: starts a private D-Bus session bus with two fake media players and checks play/pause, next, previous and which player wins. Needs `dbus-daemon`.
- **Foreground window, X11**: starts a real X server (`Xvfb`) with helper windows and checks that the active window's title and process are read correctly. Needs `Xvfb`.

## What CI cannot prove

These need a real machine and a person:

- **macOS Accessibility permission.** CI runners have no permission prompt, so nothing in CI shows that keys reach an app on a real Mac.
- **Keys arriving in a real app** on any OS. CI checks which keys are sent, not that the focused app reacts to them.
- **Audio on real devices.** On Linux, CI uses virtual PulseAudio devices. Real speakers, Bluetooth headsets and PipeWire setups are not covered.
- **Media control of real players.** On Linux, CI uses fake MPRIS players, not Spotify, VLC or a browser.
- **Foreground switching on a real desktop.** CI sets the active window itself because `Xvfb` has no window manager. GNOME, KDE and Wayland sessions are not covered.
- **The phone side.** Pairing by QR code, the PWA on a real phone and Wi-Fi latency are not tested in CI.

## Manual macOS check

About 10 minutes on any Mac with Python 3.11 or newer. Note the macOS version, the chip (Intel or Apple silicon) and the Python version, then the result of each step.

1. **Install.** Clone the repository, create a virtual environment and run `pip install -e .`. Expected: the install finishes without errors (it pulls in `pyobjc` for keyboard control).
2. **Start.** Run `pocket-deck --host 0.0.0.0 --port 8000` from Terminal. Expected: a QR code and no traceback.
3. **Pair.** Scan the QR code from a phone on the same Wi-Fi. Expected: the deck loads, and CPU and RAM numbers move.
4. **Prepare a plain-list hotkey.** The bundled buttons use per-OS key maps, which are sent as written, so this step tests the other path, where `ctrl` in a plain list is sent as `command`. Run `pocket-deck init-config`, open the `config.json` path it prints, and change the `payload` of the `snap_left` button to `["ctrl", "t"]`. Save the file; the server picks it up without a restart.
5. **Hotkey without permission.** Open Safari or Chrome, then tap **Snap Left** on the phone. Expected: no new tab, because macOS drops the key until Terminal has Accessibility permission. Note whether macOS shows a permission prompt.
6. **Grant permission.** Open **System Settings → Privacy & Security → Accessibility**, turn on **Terminal**, then stop and restart `pocket-deck`.
7. **Hotkey with permission.** With the browser in front, tap **Snap Left** again. Expected: a new tab opens. This is the step that confirms `ctrl` is sent as `command`, which the code does but nobody has seen on a real Mac yet. If no tab opens, or a different shortcut fires (for example Control+T), note exactly what happened.
8. **Button with no Mac shortcut.** Tap **Voice Type**. Expected: the app shows an error that the shortcut has no key combination for darwin, and nothing else happens.
9. **Bundled Mac shortcuts.** Tap **Screenshot**. Expected: the crosshair for an area screenshot appears; press Esc to cancel. Tap **Desktop**. Expected: the windows move aside and show the desktop. If F11 changes the volume instead, or Show Desktop is set to another key, note what happened.
10. **URL and app.** Tap **Gemini**. Expected: it opens in the default browser. Tap **Terminal**. Expected: Terminal comes to the front or opens.
11. **Unsupported panels.** Expected: the volume fader, mic, output switch and media controls show as unavailable or disabled, and nothing crashes.
12. **Lock.** Hold **Lock PC**. Expected: the display goes to sleep.
13. **Stability.** Leave the server running for two minutes while using the deck. Expected: no traceback in Terminal.

Send the results as a comment on the pull request or an issue, with the Terminal output of any step that failed.
