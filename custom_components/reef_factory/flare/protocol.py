"""Reef Factory local WebSocket protocol, read-only subset for the Reef Flare.

Frame layout derived from patrickk88/reef-factory-local (MIT, see
THIRD_PARTY_LICENSE_reef-factory-local). Decoding checked on a Reef Flare Pro M, firmware 1.0.0.
This module deliberately contains no write commands.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

WS_PATH = "/controler"
WS_SUBPROTOCOL = "arduino"
NULL_ID = "0000000000000000"
RESUBSCRIBE_SECONDS = 15
WATCHDOG_SECONDS = 60
FLARE_PREFIXES = ("RFRFS", "RFRFM", "RFRFL")
MODES = {"preciseData": "program", "manualData": "manual", "offData": "off"}
# 7 is the reference layout; 8 is tried in case the Pro differs
CHANNEL_COUNTS = (7, 8)
# order as named on the device web page (according to the reference project)
CHANNELS = (
    ("uv", "UV"), ("violet", "Violett"), ("indigo", "Indigo"), ("blue", "Blau"),
    ("green", "Grün"), ("red", "Rot"), ("white", "Weiß"),
)
_FW_RE = re.compile(rb"(\d+\.\d+\.\d+)")


@dataclass
class Frame:
    serial: str
    topic: str
    subtopic: str
    joinid: str
    blob: bytes


def build_frame(topic, subtopic="", data=b"", clientid=NULL_ID, joinid="") -> bytes:
    return b"\x00".join(
        (clientid.encode(), topic.encode(), subtopic.encode(), joinid.encode(), data)
    ) + b"\x00"


def frame_get_config() -> bytes:
    return build_frame("get", "config")


def frame_subscribe(serial: str) -> bytes:
    joinid = f"join_{int(time.time() * 1000)}"
    return build_frame("rfConnect", "join", serial.encode() + b"\x00", serial, joinid)


def parse_frame(raw: bytes) -> Frame | None:
    parts = raw.split(b"\x00", 4)
    if len(parts) < 5:
        return None
    head = (p.decode("latin1") for p in parts[:4])
    return Frame(*head, parts[4])


def parse_config(frame: Frame) -> dict | None:
    if frame.topic != "refresh" or frame.subtopic != "config":
        return None
    serial_raw, _, rest = frame.blob.partition(b"\x00")
    info = {"serial": serial_raw.decode("latin1") or frame.serial}
    if match := _FW_RE.search(rest):
        info["firmware"] = match.group(1).decode()
    return info


def _name(blob: bytes, pos: int):
    """UTF-16BE string terminated by 0x0000."""
    out = []
    while pos + 1 < len(blob):
        code = (blob[pos] << 8) | blob[pos + 1]
        pos += 2
        if code == 0:
            return "".join(out), pos
        out.append(chr(code))
    return None


def _programs(blob: bytes, pos: int):
    if pos >= len(blob) or not 0 < blob[pos] <= 8:
        return None
    count, pos = blob[pos], pos + 1
    items = []
    for _ in range(count):
        res = _name(blob, pos)
        if res is None or res[1] >= len(blob):
            return None
        name, pos = res
        items.append((name, blob[pos] != 0))
        pos += 1
    return items


def _points(blob: bytes, pos: int, channels: int):
    """Return (points, end) only if the data is plausible for this channel count."""
    if pos + 5 > len(blob):
        return None
    count, pos = blob[pos + 4], pos + 5
    points, last = [], -1
    for _ in range(count):
        if pos + 2 + channels > len(blob):
            return None
        minute = (blob[pos] << 8) | blob[pos + 1]
        levels = list(blob[pos + 2 : pos + 2 + channels])
        if not last < minute <= 1440 or max(levels) > 100:
            return None
        points.append({"time": f"{minute // 60:02d}:{minute % 60:02d}", "levels": levels})
        last, pos = minute, pos + 2 + channels
    if len(points) < 2 or points[0]["time"] != "00:00" or last != 1440:
        return None
    return points, pos


def decode_flare(frame: Frame) -> dict | None:
    """Values contained in one rfRefresh frame; unknown parts are left out."""
    if frame.topic != "rfRefresh":
        return None
    blob, sub = frame.blob, frame.subtopic
    if sub == "dashboardData":
        return {"temperature": blob[1]} if len(blob) > 1 else None
    if not blob or (sub != "temp" and sub not in MODES):
        return None
    data: dict = {"temperature": blob[0]}
    if sub in MODES:
        data["mode"] = MODES[sub]
    if sub == "preciseData" and len(blob) >= 5:
        if programs := _programs(blob, 4):
            data["program"] = next((n for n, act in programs if act), programs[0][0]) or None
        start = 4 + int.from_bytes(blob[2:4], "big")
        for channels in CHANNEL_COUNTS:
            if res := _points(blob, start, channels):
                points, end = res
                data["channels"], data["points"] = channels, points
                if end < len(blob) and blob[end] <= 100:
                    data["intensity"] = blob[end]
                break
    return data


def channel_output(data: dict, minute: float) -> list[float] | None:
    """Calculated output per channel in percent (program x intensity), or None.

    Linear fade between program points; acclimation is not taken into account.
    """
    if data.get("mode") == "off":
        return [0.0] * len(CHANNELS)
    points, intensity = data.get("points"), data.get("intensity")
    if data.get("mode") != "program" or not points or intensity is None:
        return None
    if data.get("channels") != len(CHANNELS):
        return None
    times = [int(p["time"][:2]) * 60 + int(p["time"][3:]) for p in points]
    for i in range(len(times) - 1):
        if times[i] <= minute <= times[i + 1]:
            share = (minute - times[i]) / (times[i + 1] - times[i])
            return [
                round((a + (b - a) * share) * intensity / 100, 1)
                for a, b in zip(points[i]["levels"], points[i + 1]["levels"])
            ]
    return None
