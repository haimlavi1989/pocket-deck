"""Opens one X11 window and marks it active the way an EWMH window manager would.

Usage: x11_window.py DISPLAY TITLE WM_CLASS. Prints READY, then waits until killed.
Xvfb runs no window manager, so the helper sets _NET_ACTIVE_WINDOW on the root
window itself, which is the property every EWMH window manager maintains.
"""

import os
import signal
import sys
import time

from Xlib import X, Xatom, display


def main() -> None:
    disp = display.Display(sys.argv[1])
    title, wm_class = sys.argv[2], sys.argv[3]
    root = disp.screen().root
    window = root.create_window(0, 0, 200, 100, 0, disp.screen().root_depth)
    utf8 = disp.intern_atom("UTF8_STRING")
    window.change_property(disp.intern_atom("_NET_WM_NAME"), utf8, 8, title.encode())
    window.change_property(Xatom.WM_NAME, Xatom.STRING, 8, b"legacy title")
    window.change_property(
        Xatom.WM_CLASS, Xatom.STRING, 8, f"{wm_class.lower()}\0{wm_class}\0".encode()
    )
    window.change_property(disp.intern_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
    window.map()
    active = disp.intern_atom("_NET_ACTIVE_WINDOW")
    previous = root.get_full_property(active, X.AnyPropertyType)
    root.change_property(active, Xatom.WINDOW, 32, [window.id])
    disp.sync()

    def _close(*_: object) -> None:
        restore = [int(previous.value[0])] if previous and len(previous.value) else [0]
        root.change_property(active, Xatom.WINDOW, 32, restore)
        window.destroy()
        disp.sync()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _close)
    print("READY", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
