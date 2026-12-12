"""Linux media transport backend over MPRIS (D-Bus).

Desktop players and browsers on Linux publish ``org.mpris.MediaPlayer2.*`` services on the
session bus. This backend picks the most relevant one (playing first, then paused) and
calls its ``Player`` interface, which is what GNOME and KDE media controls use too.
"""

import asyncio
import logging
import time
from contextlib import closing
from typing import Any

from pocket_deck.backends.protocols import UnsupportedPlatformError
from pocket_deck.state import MediaState, MediaStatus

logger = logging.getLogger(__name__)

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
DBUS_TIMEOUT_S = 1.0
# A player that does not answer is skipped for this long, so one hung player cannot
# stall every 0.6 s poll by the full D-Bus timeout.
UNRESPONSIVE_COOLDOWN_S = 30.0

_STATUS_MAP: dict[str, MediaStatus] = {
    "Playing": "playing",
    "Paused": "paused",
    "Stopped": "stopped",
}
_STATUS_RANK = {"Playing": 0, "Paused": 1, "Stopped": 2}


def jeepney_available() -> bool:
    try:
        import jeepney  # noqa: F401
    except ImportError:
        return False
    return True


def _variant_value(variant: Any) -> Any:
    # jeepney returns D-Bus variants as (signature, value) tuples.
    if isinstance(variant, tuple) and len(variant) == 2 and isinstance(variant[0], str):
        return variant[1]
    return variant


class _Player:
    def __init__(self, bus_name: str, props: dict[str, Any]) -> None:
        self.bus_name = bus_name
        self.status = str(_variant_value(props.get("PlaybackStatus", "Stopped")) or "Stopped")
        metadata = _variant_value(props.get("Metadata", {})) or {}
        self.title = ""
        if isinstance(metadata, dict):
            self.title = str(_variant_value(metadata.get("xesam:title", "")) or "").strip()


class MprisMediaBackend:
    """Play/pause and track skipping for the active MPRIS player on the session bus."""

    def __init__(self) -> None:
        self._skip_until: dict[str, float] = {}

    def _call(self, conn: Any, address: Any, method: str) -> Any:
        from jeepney import new_method_call
        from jeepney.wrappers import unwrap_msg

        reply = conn.send_and_get_reply(new_method_call(address, method), timeout=DBUS_TIMEOUT_S)
        return unwrap_msg(reply)

    def _players(self, conn: Any) -> list[_Player]:
        from jeepney import DBusAddress, Properties
        from jeepney.bus_messages import message_bus
        from jeepney.wrappers import unwrap_msg

        names = unwrap_msg(
            conn.send_and_get_reply(message_bus.ListNames(), timeout=DBUS_TIMEOUT_S)
        )[0]
        players: list[_Player] = []
        now = time.monotonic()
        for name in sorted(n for n in names if n.startswith(MPRIS_PREFIX)):
            if self._skip_until.get(name, 0.0) > now:
                continue
            address = DBusAddress(MPRIS_PATH, bus_name=name, interface=PLAYER_IFACE)
            try:
                props = unwrap_msg(
                    conn.send_and_get_reply(Properties(address).get_all(), timeout=DBUS_TIMEOUT_S)
                )[0]
            except Exception:
                logger.debug("Skipping unresponsive MPRIS player %s", name, exc_info=True)
                self._skip_until[name] = now + UNRESPONSIVE_COOLDOWN_S
                continue
            self._skip_until.pop(name, None)
            players.append(_Player(name, props))
        players.sort(key=lambda p: _STATUS_RANK.get(p.status, 3))
        return players

    def _with_connection(self, action: str | None) -> MediaState:
        try:
            from jeepney import DBusAddress
            from jeepney.io.blocking import open_dbus_connection

            conn_cm = closing(open_dbus_connection(bus="SESSION"))
        except Exception as exc:
            logger.debug("Could not open the D-Bus session bus", exc_info=True)
            if action is None:
                return MediaState(supported=False, status="unavailable")
            raise UnsupportedPlatformError(
                "Media control needs a D-Bus session bus (MPRIS) in the desktop session"
            ) from exc

        with conn_cm as conn:
            players = self._players(conn)
            if action is not None and players:
                target = DBusAddress(
                    MPRIS_PATH, bus_name=players[0].bus_name, interface=PLAYER_IFACE
                )
                try:
                    self._call(conn, target, action)
                except Exception as exc:
                    player = players[0].bus_name.removeprefix(MPRIS_PREFIX)
                    raise UnsupportedPlatformError(
                        f"The media player '{player}' did not accept the {action} command"
                    ) from exc
                time.sleep(0.1)  # players apply the command asynchronously
                players = self._players(conn)

        if not players:
            return MediaState(supported=True, status="idle", has_session=False)
        top = players[0]
        return MediaState(
            supported=True,
            is_playing=top.status == "Playing",
            status=_STATUS_MAP.get(top.status, "idle"),
            title=top.title,
            has_session=True,
        )

    async def get_state(self) -> MediaState:
        try:
            return await asyncio.to_thread(self._with_connection, None)
        except Exception:
            logger.debug("Failed reading MPRIS media state", exc_info=True)
            return MediaState(supported=True, status="idle")

    async def toggle_play_pause(self) -> MediaState:
        return await asyncio.to_thread(self._with_connection, "PlayPause")

    async def next_track(self) -> MediaState:
        return await asyncio.to_thread(self._with_connection, "Next")

    async def prev_track(self) -> MediaState:
        return await asyncio.to_thread(self._with_connection, "Previous")
