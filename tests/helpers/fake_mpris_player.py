"""A minimal MPRIS player for tests: serves PlaybackStatus/Metadata and Player methods.

Run as ``python fake_mpris_player.py NAME TITLE STATUS [MODE]``; it prints READY once its
bus name is registered and serves until it is terminated. MODE ``refuse`` answers Next with
a D-Bus error, and ``hang`` never answers GetAll.
"""

import sys

from jeepney import HeaderFields, MessageType, new_error, new_method_return
from jeepney.bus_messages import message_bus
from jeepney.io.blocking import open_dbus_connection

PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"


def main() -> None:
    name, title, status = sys.argv[1], sys.argv[2], sys.argv[3]
    mode = sys.argv[4] if len(sys.argv) > 4 else ""
    tracks = [title, f"{title} (next)"]
    state: dict[str, str] = {"status": status}
    track = [0]

    conn = open_dbus_connection(bus="SESSION")
    conn.send_and_get_reply(message_bus.RequestName(f"org.mpris.MediaPlayer2.{name}"))
    print("READY", flush=True)

    def props() -> dict[str, tuple[str, object]]:
        metadata = {"xesam:title": ("s", tracks[track[0] % len(tracks)])}
        return {
            "PlaybackStatus": ("s", state["status"]),
            "Metadata": ("a{sv}", metadata),
        }

    while True:
        try:
            msg = conn.receive()
        except Exception:
            return
        if msg.header.message_type != MessageType.method_call:
            continue
        member = msg.header.fields.get(HeaderFields.member)
        if member == "GetAll" and mode == "hang":
            continue
        if member == "GetAll":
            reply = new_method_return(msg, "a{sv}", (props(),))
        elif member == "Next" and mode == "refuse":
            reply = new_error(msg, "org.mpris.MediaPlayer2.Player.Error.NotSupported")
        elif member == "PlayPause":
            state["status"] = "Paused" if state["status"] == "Playing" else "Playing"
            reply = new_method_return(msg)
        elif member == "Next":
            track[0] += 1
            reply = new_method_return(msg)
        elif member == "Previous":
            track[0] = max(0, track[0] - 1)
            reply = new_method_return(msg)
        else:
            reply = new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod")
        conn.send(reply)


if __name__ == "__main__":
    main()
