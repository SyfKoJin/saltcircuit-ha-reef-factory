"""Reef Factory Dosing Pump ATO: Meldungen des Geräts an die Cloud (nur lesen).

Aufbau einer Nachricht: Seriennummer NUL topic NUL subtopic NUL joinid NUL Daten.
Die Daten sind JSON, Mengen stehen in 0,0001 ml. Analyse: claude/reef-ato-protokoll.md.
Nachrichten an das Gerät (`frame_*`) baut dieses Modul für den Notbetrieb ohne Cloud (Anmeldung
quittieren, Uhrzeit, Statusabfrage) und für Befehle aus Home Assistant (`dpSet/...`, Aufbau wie
bei der App, siehe Mitschnitt in claude/reef-ato-protokoll.md).
"""
from __future__ import annotations

import datetime
import json
import re

ATO_PREFIX = "RFDA"
UNITS_PER_ML = 10000

REPORT = ("dpReport", "all")  # kompletter Status
DOSE = ("dpLog", "dose")  # Menge einer einzelnen Nachfüllung
# Nur diese Nachrichten verlassen den Vermittler. Alles andere (Zugangsdaten, WLAN, ...)
# wird nur durchgereicht und nie gelesen.
WANTED = frozenset({REPORT, DOSE})
# Weitere Meldungen des Geräts (z. B. Warnungen wie "Maximale Nachfüllzeit überschritten") sind noch nicht
# bekannt. Sie werden als Ereignis weitergegeben, damit ihr Aufbau erkennbar wird. Nie weitergegeben werden
# Anmeldung und Zugangs-/WLAN-Daten (`geConnect`, "login", "wifi", ...).
PRIVATE_SUBTOPICS = frozenset({"login", "wifi", "network", "ota", "token", "mqtt"})


def forwarded(topic: str, subtopic: str) -> bool:
    """Ob der Vermittler diese Meldung des Geräts an Home Assistant weitergibt."""
    if (topic, subtopic) in WANTED:
        return True
    return topic.startswith("dp") and subtopic.lower() not in PRIVATE_SUBTOPICS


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


def frame_command(serial: str, topic: str, subtopic: str, joinid: str, payload: dict | None) -> bytes:
    """Befehl wie ihn die Cloud schickt: JSON mit abschließendem NUL, ohne Daten nur ein NUL."""
    body = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
    return _frame(serial, topic, subtopic, joinid, body + b"\x00")


# Betriebsarten (settings.mode): 1 = Automatik (mit Wartezeit), 2 = bis zum oberen Sensor füllen.
# 0 = Aus (off.time = Minuten bis zum automatischen Wiedereinschalten, 0 = dauerhaft aus),
# 3 = wieder einschalten (die ATO kehrt zur vorherigen Betriebsart zurück; Mitschnitt der App "Turn on").
MODE_OFF, MODE_AUTO, MODE_UPPER, MODE_RESUME = 0, 1, 2, 3
MAX_PAUSE_MINUTES = 1440
DELAYS = (0, 10, 30, 60)  # Wartezeit der Automatik in Minuten, 0 = sofort
# Erinnerung an die Kalibrierung (Tage); Auswahl der App: 1 Woche, 2 Wochen, 1 Monat, 3 Monate
CALIB_REMINDER_DAYS = (7, 14, 30, 90)
# calibration.state: 0 = bereit, 5 = Genauigkeitstest läuft, 6 = Test fertig (App wartet auf den Messwert)
CALIB_STATE_TEXT = {0: "bereit", 5: "Genauigkeitstest läuft", 6: "Genauigkeitstest abgeschlossen"}
MAX_MANUAL_ML = 50.0
MIN_MANUAL_ML = 0.1


def cmd_lighting(on: bool) -> dict:
    return {"lighting": 1 if on else 0}


def cmd_mode_auto(delay: int) -> dict:
    if delay not in DELAYS:
        raise ValueError(f"unknown delay {delay}")
    return {"mode": MODE_AUTO, "auto": {"delay": delay}}


def cmd_mode_upper() -> dict:
    return {"mode": MODE_UPPER}


def cmd_off(minutes: int = 0) -> dict:
    """Ausschalten wie die App: 0 = dauerhaft, sonst Pause, danach schaltet die ATO sich selbst wieder ein."""
    if not 0 <= minutes <= MAX_PAUSE_MINUTES:
        raise ValueError(f"unknown pause {minutes}")
    return {"mode": MODE_OFF, "off": {"time": minutes}}


def cmd_resume() -> dict:
    return {"mode": MODE_RESUME}


def cmd_calib_reminder(days: int) -> dict:
    if days not in CALIB_REMINDER_DAYS:
        raise ValueError(f"unknown reminder {days}")
    return {"reminderDays": days}


def cmd_manual_dose(ml: float) -> dict:
    """Manuell dosieren (wie die App); Mengen in 0,0001 ml."""
    if not MIN_MANUAL_ML <= ml <= MAX_MANUAL_ML:
        raise ValueError(f"amount {ml} ml out of range")
    return {"command": 0, "refill": {"value": round(ml * UNITS_PER_ML), "days": 0, "delay": 0, "interval": 0}}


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


def _date(value) -> datetime.date | None:
    """`{"day":4,"month":12,"year":26}`; 0.0.0 heißt: nie kalibriert."""
    if not isinstance(value, dict):
        return None
    try:
        return datetime.date(2000 + int(value["year"]), int(value["month"]), int(value["day"]))
    except (KeyError, TypeError, ValueError):
        return None


# Wasserstand (waterLevel): -1 = unter dem unteren Sensor, 0 = ok, 1 = über dem oberen Sensor.
# Die Zuordnung -1 / 1 ist noch nicht mit den Schwimmern geprüft.
WATER_TEXT = {-1: "unter", 0: "ok", 1: "über"}


REPORT_KEYS = frozenset({"waterLevel", "todayDosed", "settings", "container", "manual", "calibration", "history"})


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
    settings = data.get("settings")
    if isinstance(settings, dict):
        if isinstance(settings.get("mode"), int):
            out["mode"] = settings["mode"]
            out["off_minutes"] = None
        off = settings.get("off")
        if settings.get("mode") == MODE_OFF and isinstance(off, dict) and isinstance(off.get("time"), int):
            out["off_minutes"] = off["time"]
        auto = settings.get("auto")
        if isinstance(auto, dict) and isinstance(auto.get("delay"), int):
            out["delay"] = auto["delay"]
        if isinstance(settings.get("maxRefillTime"), int):
            out["max_refill"] = settings["maxRefillTime"]
        if isinstance(settings.get("lighting"), int):
            out["lighting"] = bool(settings["lighting"])
    if isinstance(container, dict):
        if isinstance(container.get("status"), int):
            out["container_status"] = bool(container["status"])
        if isinstance(container.get("reminderDays"), int):
            out["container_reminder_days"] = container["reminderDays"]
    calibration = data.get("calibration")
    if isinstance(calibration, dict):
        if isinstance(calibration.get("state"), int):
            out["calib_state"] = calibration["state"]
        if isinstance(calibration.get("calibCoeff"), int):
            out["calib_coeff"] = calibration["calibCoeff"]
        if isinstance(calibration.get("reminderDays"), int):
            out["calib_reminder_days"] = calibration["reminderDays"]
        if isinstance(calibration.get("daysToNextCalib"), int):
            out["days_to_calib"] = calibration["daysToNextCalib"]
        if "calibDate" in calibration:  # Teilmeldungen wie {"calibration":{"state":6}} lassen das Datum unberührt
            out["calib_date"] = _date(calibration["calibDate"])
    history = data.get("history")
    if isinstance(history, list):
        days = [
            {"date": item["d"], "ml": _ml(item.get("v"))}
            for item in history
            if isinstance(item, dict) and isinstance(item.get("d"), str)
        ]
        out["history"] = days
    if extra := {k: v for k, v in data.items() if k not in REPORT_KEYS}:
        out["unknown"] = _hide(extra)  # unbekannte Felder (z. B. eine Warnung) werden als Ereignis gemeldet
    return out


def decode_dose(blob: bytes) -> float | None:
    """Menge in ml aus `dpLog/dose`."""
    data = _json(blob)
    return None if data is None else _ml(data.get("value"))


# --- Protokoll für die Fehlersuche (nur im Debug-Log) --------------------------------------
_HIDDEN_SUBTOPICS = PRIVATE_SUBTOPICS
_HIDDEN_KEY = re.compile(r"pass|pwd|token|secret|ssid|auth|mail|user|key|cert|url|host|mac|ip$|login", re.I)
DESCRIBE_LIMIT = 1500


def _hide(value):
    if isinstance(value, dict):
        return {k: ("***" if _HIDDEN_KEY.search(str(k)) else _hide(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide(v) for v in value[:60]]
    return value


def describe_data(blob: bytes):
    """Inhalt einer Meldung für das Ereignis: JSON mit geschwärzten Zugangsdaten, sonst nur die Länge."""
    data = _json(blob)
    return f"<{len(blob)} Bytes, kein JSON>" if data is None else _hide(data)


def describe(topic: str, subtopic: str, blob: bytes) -> str:
    """Inhalt einer Meldung als Text fürs Debug-Log; Zugangs- und WLAN-Daten werden nie ausgegeben."""
    if subtopic.lower() in _HIDDEN_SUBTOPICS or topic.lower().startswith("geconnect"):
        return f"<{len(blob)} Bytes, nicht protokolliert>"
    data = _json(blob)
    if data is None:
        return f"<{len(blob)} Bytes, kein JSON>"
    text = json.dumps(_hide(data), ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= DESCRIBE_LIMIT else text[:DESCRIBE_LIMIT] + "…"
