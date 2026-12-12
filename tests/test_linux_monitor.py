import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from pocket_deck.backends import NullContextMonitor, build_default_backends
from pocket_deck.backends.linux import monitor as linux_monitor
from pocket_deck.backends.linux.monitor import X11ContextMonitor, build_linux_monitor
from pocket_deck.state import ForegroundApp

HELPER = Path(__file__).parent / "helpers" / "x11_window.py"


class _Reply:
    def __init__(self, value: Any) -> None:
        self.value = value


class _FakeWindow:
    def __init__(self, props: dict[int, Any]) -> None:
        self.props = props

    def get_full_property(self, prop: int, prop_type: int) -> _Reply | None:
        del prop_type
        value = self.props.get(prop)
        if isinstance(value, Exception):
            raise value
        return None if value is None else _Reply(value)


def _monitor_with(root: _FakeWindow, windows: dict[int, _FakeWindow]) -> X11ContextMonitor:
    mon = X11ContextMonitor.__new__(X11ContextMonitor)
    NullContextMonitor.__init__(mon)

    class _Display:
        def create_resource_object(self, kind: str, window_id: int) -> _FakeWindow:
            assert kind == "window"
            return windows[window_id]

    import threading

    mon._display = _Display()
    mon._lock = threading.Lock()
    mon._root = root
    mon._any_type = 0
    (
        mon._net_active_window,
        mon._net_wm_name,
        mon._net_wm_pid,
        mon._utf8_string,
        mon._wm_name,
        mon._wm_class,
    ) = (1, 2, 3, 4, 5, 6)
    return mon


def test_reads_title_and_process_from_pid() -> None:
    window = _FakeWindow({2: "Inbox – Mozilla Firefox".encode(), 3: [os.getpid()]})
    mon = _monitor_with(_FakeWindow({1: [42]}), {42: window})
    fg = mon.get_foreground_app()
    assert fg == ForegroundApp(
        process=psutil.Process(os.getpid()).name().lower(), title="Inbox – Mozilla Firefox"
    )


def test_falls_back_to_wm_name_and_wm_class_when_pid_unusable() -> None:
    window = _FakeWindow({5: b"Old Title", 3: [2**31 - 7], 6: b"Code\0Code\0"})
    mon = _monitor_with(_FakeWindow({1: [7]}), {7: window})
    assert mon.get_foreground_app() == ForegroundApp(process="code", title="Old Title")


@pytest.mark.parametrize("active", [None, [], [0]])
def test_no_active_window_returns_empty(active: Any) -> None:
    mon = _monitor_with(_FakeWindow({1: active}), {})
    assert mon.get_foreground_app() == ForegroundApp()


def test_x_errors_return_empty_instead_of_raising() -> None:
    window = _FakeWindow({2: RuntimeError("BadWindow")})
    mon = _monitor_with(_FakeWindow({1: [9]}), {9: window})
    assert mon.get_foreground_app() == ForegroundApp()


def test_build_linux_monitor_without_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    mon = build_linux_monitor()
    assert type(mon) is NullContextMonitor
    assert mon.supports_foreground is False


def test_build_linux_monitor_with_unreachable_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPLAY", ":987")
    mon = build_linux_monitor()
    assert type(mon) is NullContextMonitor


def test_build_linux_monitor_uses_x11_when_display_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Fake(NullContextMonitor):
        supports_foreground = True

    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setattr(linux_monitor, "X11ContextMonitor", _Fake)
    assert isinstance(build_linux_monitor(), _Fake)


def test_build_default_backends_uses_x11_monitor_on_linux_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Fake(NullContextMonitor):
        supports_foreground = True

    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setattr(linux_monitor, "X11ContextMonitor", _Fake)
    assert isinstance(build_default_backends("Linux").monitor, _Fake)
    assert type(build_default_backends("Darwin").monitor) is NullContextMonitor


@pytest.fixture
def xvfb_display(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    if not sys.platform.startswith("linux") or shutil.which("Xvfb") is None:
        pytest.skip("needs Linux with Xvfb")
    pytest.importorskip("Xlib")
    # Xvfb runs without access control, but older Xlib releases fail to connect
    # at all when no Xauthority file exists (as on CI runners), so give them an empty one.
    xauthority = tmp_path / "Xauthority"
    xauthority.touch()
    monkeypatch.setenv("XAUTHORITY", str(xauthority))
    display = ":73"
    proc = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", "800x600x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        while not Path(f"/tmp/.X11-unix/X{display[1:]}").exists():
            if time.monotonic() > deadline or proc.poll() is not None:
                pytest.skip("Xvfb did not start")
            time.sleep(0.05)
        yield display
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def _open_window(display: str, title: str, wm_class: str) -> subprocess.Popen[str]:
    proc = subprocess.Popen(
        [sys.executable, str(HELPER), display, title, wm_class],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    # Old Xlib releases print an xauth warning on stdout before READY.
    for _ in range(5):
        if proc.stdout.readline().strip() == "READY":
            break
    else:
        pytest.fail("x11_window helper did not start")
    return proc


def test_x11_monitor_follows_the_active_window(xvfb_display: str) -> None:
    mon = X11ContextMonitor(xvfb_display)
    assert mon.supports_foreground is True
    assert mon.get_foreground_app() == ForegroundApp()

    editor = _open_window(xvfb_display, "notes.txt – Editor ✎", "Gedit")
    try:
        fg = mon.get_foreground_app()
        assert fg.title == "notes.txt – Editor ✎"
        assert fg.process == psutil.Process(editor.pid).name().lower()

        browser = _open_window(xvfb_display, "Docs – Browser", "Firefox")
        try:
            assert mon.get_foreground_app().title == "Docs – Browser"
        finally:
            browser.terminate()
            browser.wait(timeout=10)
        time.sleep(0.2)
        assert mon.get_foreground_app().title in {"", "notes.txt – Editor ✎"}
    finally:
        editor.terminate()
        editor.wait(timeout=10)
