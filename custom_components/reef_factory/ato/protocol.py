"""Reef Factory Dosing Pump ATO: Meldungen des Geräts an die Cloud (nur lesen).

Aufbau einer Nachricht: Seriennummer NUL topic NUL subtopic NUL joinid NUL Daten.
Die Daten sind JSON, Mengen stehen in 0,0001 ml. Analyse: claude/reef-ato-protokoll.md.
Schreibbefehle gibt es nicht. Nachrichten baut dieses Modul nur für den Notbetrieb ohne Cloud
(`frame_*`): Anmeldung quittieren, Uhrzeit, Statusabfrage, wie sie auch die echte Cloud schickt.
"""
from __future__ import annotations

import json
import re

ATO_PREFIX = "RFDA"
UNITS_PER_ML = 10000

REPORT = ("dpReport", "all")  # kompletter Status
DOSE = ("dpLog", "dose")  # Menge einer einzelnen Nachfüllung
# Nur diese Nachrichten verlassen den Vermittler. Alles andere (Zugangsdaten, WLAN, ...)
# wird nur durchgereicht und nie gelesen.
WANTED = frozenset({REPORT, DOSE})


def _frame(serial: str, topic: str, subtopic: str, joinid: str, data: bytes) -> bytes:
    return b"\x00".join((serial.encode(), topic.encode(), subtopic.encode(), joinid.encode(), data))


def frame_login_ok(serial: str, ping_interval: int = 20) -> bytes:
    """Antwort der Cloud auf `geConnect/login`."""
    body = json.dumps({"status": "success", "pingInterval": ping_interval}).encode()
    return _frame(serial, "geReport", "login", "", body + b"\x00")


def frame_time(serial: str, when) -> bytes:
    """`geSet/time`, wie die Cloud die Uhrzeit setzt (zweistelliges Jahr, Montag = 1)."""
    body = json.dumps({
        "year": when.year % 100, "month": when.month, "day": when.day, "weekday": when.isoweekday(),
        "hour": when.hour, "minutes": when.minute, "seconds": when.second,
    }).encode()
    return _frame(serial, "geSet", "time", "", body + b"\x00")


def frame_join(serial: str, joinid: str) -> bytes:
    """`daConnect/join`: meldet die Cloud beim Gerät an."""
    return _frame(serial, "daConnect", "join", joinid, serial.encode() + b"\x00")


def frame_get_all(serial: str, joinid: str) -> bytes:
    """`dpGet/all`: fragt den kompletten Status ab."""
    return _frame(serial, "dpGet", "all", joinid, b"\x00")


def split_message(payload: bytes) -> tuple[str, str, str, bytes] | None:
    """(Seriennummer, topic, subtopic, Daten) oder None bei unbekanntem Aufbau."""
    parts = payload.split(b"\x00", 4)
    if len(parts) < 5:
        return None
    serial, topic, subtopic = (p.decode("latin1") for p in parts[:3])
    return serial, topic, subtopic, parts[4]


def _json(blob: bytes) -> dict | None:
    try:
        data = json.loads(blob.rstrip(b"\x00").decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _ml(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(value / UNITS_PER_ML, 2)


def decode_report(blob: bytes) -> dict | None:
    """Werte aus `dpReport/all`; fehlende Felder fehlen auch im Ergebnis."""
    data = _json(blob)
    if data is None:
        return None
    out: dict = {}
    water = data.get("waterLevel")
    if isinstance(water, int) and not isinstance(water, bool):
        out["water_level"] = water
    if (today := _ml(data.get("todayDosed"))) is not None:
        out["today_ml"] = today
    container = data.get("container")
    if isinstance(container, dict):
        remaining, capacity = _ml(container.get("value")), _ml(container.get("capacity"))
        if remaining is not None:
            out["remaining_ml"] = remaining
        if remaining is not None and capacity:
            out["fill_percent"] = round(min(max(remaining / capacity * 100, 0), 100), 2)
    history = data.get("history")
    if isinstance(history, list):
        days = [
            {"date": item["d"], "ml": _ml(item.get("v"))}
            for item in history
            if isinstance(item, dict) and isinstance(item.get("d"), str)
        ]
        out["history"] = days
    return out


def decode_dose(blob: bytes) -> float | None:
    """Menge in ml aus `dpLog/dose`."""
    data = _json(blob)
    return None if data is None else _ml(data.get("value"))


# --- Protokoll für die Fehlersuche (nur im Debug-Log) --------------------------------------
_HIDDEN_SUBTOPICS = frozenset({"login", "wifi", "network", "ota", "token", "mqtt"})
_HIDDEN_KEY = re.compile(r"pass|pwd|token|secret|ssid|auth|mail|user|key|cert|url|host|mac|ip$|login", re.I)
DESCRIBE_LIMIT = 1500


def _hide(value):
    if isinstance(value, dict):
        return {k: ("***" if _HIDDEN_KEY.search(str(k)) else _hide(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide(v) for v in value[:60]]
    return value


def describe(topic: str, subtopic: str, blob: bytes) -> str:
    """Inhalt einer Meldung als Text fürs Debug-Log; Zugangs- und WLAN-Daten werden nie ausgegeben."""
    if subtopic.lower() in _HIDDEN_SUBTOPICS or topic.lower().startswith("geconnect"):
        return f"<{len(blob)} Bytes, nicht protokolliert>"
    data = _json(blob)
    if data is None:
        return f"<{len(blob)} Bytes, kein JSON>"
    text = json.dumps(_hide(data), ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= DESCRIBE_LIMIT else text[:DESCRIBE_LIMIT] + "…"
