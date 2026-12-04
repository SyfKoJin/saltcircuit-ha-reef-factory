"""Reef Factory Dosing Pump ATO: Meldungen des Geräts an die Cloud (nur lesen).

Aufbau einer Nachricht: Seriennummer NUL topic NUL subtopic NUL joinid NUL Daten.
Die Daten sind JSON, Mengen stehen in 0,0001 ml. Analyse: claude/reef-ato-protokoll.md.
Dieses Modul enthält keine Schreibbefehle und baut keine Nachrichten.
"""
from __future__ import annotations

import json

ATO_PREFIX = "RFDA"
UNITS_PER_ML = 10000

REPORT = ("dpReport", "all")  # kompletter Status
DOSE = ("dpLog", "dose")  # Menge einer einzelnen Nachfüllung
# Nur diese Nachrichten verlassen den Vermittler. Alles andere (Zugangsdaten, WLAN, ...)
# wird nur durchgereicht und nie gelesen.
WANTED = frozenset({REPORT, DOSE})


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
