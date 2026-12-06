"""Auswertung der Meldungen der Dosing Pump ATO.

REPORT ist eine gekürzte Kopie einer echten Meldung (01.12.2026, Firmware 1.2.5): gleiche
Felder und Werte, nur der Verlauf hat 5 statt 30 Tage.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from ato_import import protocol as pr  # noqa: E402

REPORT = {
    "waterLevel": 0,
    "todayDosed": 42268139,
    "settings": {"mode": 1, "auto": {"delay": 0}, "maxRefillTime": 20, "lighting": 0, "motorSpeed": 300},
    "container": {"status": 1, "capacity": 160000000, "value": 60998, "reminderDays": 2, "daysToReplace": 0},
    "manual": {},
    "calibration": {"state": 0, "calibCoeff": 29013, "calibDate": {"day": 0, "month": 0, "year": 0},
                    "reminderDays": 30, "daysToNextCalib": 0},
    "history": [
        {"d": "2026-12-01", "v": 42268139}, {"d": "2026-11-30", "v": 31395438},
        {"d": "2026-11-29", "v": 40725854}, {"d": "2026-11-28", "v": 35176855},
        {"d": "2026-11-27", "v": 28708963},
    ],
}


def message(topic, sub, data: bytes) -> bytes:
    return b"\x00".join((b"RFDA000000000001", topic.encode(), sub.encode(), b"", data))


class ProtocolTest(unittest.TestCase):
    def test_report(self):
        blob = json.dumps(REPORT, separators=(",", ":")).encode() + b"\x00"
        values = pr.decode_report(blob)
        self.assertEqual(values["today_ml"], 4226.81)
        self.assertEqual(values["remaining_ml"], 6.1)
        self.assertEqual(values["fill_percent"], 0.04)
        self.assertEqual(values["water_level"], 0)
        self.assertEqual(values["history"][0], {"date": "2026-12-01", "ml": 4226.81})
        self.assertEqual(len(values["history"]), 5)

    def test_report_with_missing_or_odd_fields(self):
        self.assertEqual(pr.decode_report(b'{"waterLevel":-1}\x00'), {"water_level": -1})
        self.assertEqual(pr.decode_report(b'{"todayDosed":"x","container":5,"history":[1,{"d":3}]}'),
                         {"history": []})
        self.assertIsNone(pr.decode_report(b"no json"))
        self.assertIsNone(pr.decode_report(b"[1,2]"))
        # leerer Behälter: keine Division durch null
        self.assertNotIn("fill_percent", pr.decode_report(b'{"container":{"value":5,"capacity":0}}'))

    def test_fill_percent_is_limited(self):
        values = pr.decode_report(b'{"container":{"value":200000000,"capacity":160000000}}')
        self.assertEqual(values["fill_percent"], 100)

    def test_off_and_resume(self):
        self.assertEqual(pr.cmd_off(0), {"mode": 0, "off": {"time": 0}})
        self.assertEqual(pr.cmd_off(10), {"mode": 0, "off": {"time": 10}})
        self.assertEqual(pr.cmd_resume(), {"mode": 3})
        with self.assertRaises(ValueError):
            pr.cmd_off(-1)
        with self.assertRaises(ValueError):
            pr.cmd_off(pr.MAX_PAUSE_MINUTES + 1)

    def test_off_report(self):
        off = json.loads(json.dumps(REPORT))
        off["settings"] = {"mode": 0, "off": {"time": 2}, "maxRefillTime": 10, "lighting": 0, "motorSpeed": 300}
        values = pr.decode_report(json.dumps(off).encode() + b"\x00")
        self.assertEqual((values["mode"], values["off_minutes"]), (0, 2))
        self.assertNotIn("unknown", values)
        on = pr.decode_report(json.dumps(REPORT).encode() + b"\x00")
        self.assertEqual((on["mode"], on["off_minutes"]), (1, None))

    def test_dose(self):
        self.assertEqual(pr.decode_dose(b'{"value": 123456}\x00'), 12.35)
        self.assertIsNone(pr.decode_dose(b'{"value": true}'))
        self.assertIsNone(pr.decode_dose(b"x"))

    def test_partial_report_keeps_other_values(self):
        # die ATO schickt nach Änderungen auch nur Teile des Status
        values = pr.decode_report(b'{"calibration":{"state":6}}\x00')
        self.assertEqual(values, {"calib_state": 6})
        self.assertNotIn("calib_date", values)
        self.assertIsNone(pr.decode_report(b'{"calibration":{"calibDate":{"day":0,"month":0,"year":0}}}')["calib_date"])
        self.assertEqual(pr.cmd_calib_reminder(90), {"reminderDays": 90})
        with self.assertRaises(ValueError):
            pr.cmd_calib_reminder(5)

    def test_forwarded_and_unknown_fields(self):
        self.assertTrue(pr.forwarded("dpReport", "all") and pr.forwarded("dpLog", "dose"))
        self.assertTrue(pr.forwarded("dpLog", "alarm") and pr.forwarded("dpAlarm", "refill"))
        for private in (("geConnect", "login"), ("dpLog", "wifi"), ("dpSet", "token"), ("geSet", "time")):
            self.assertFalse(pr.forwarded(*private))
        values = pr.decode_report(b'{"waterLevel":1,"alarm":{"code":3,"token":"X"}}\x00')
        self.assertEqual(values["unknown"], {"alarm": {"code": 3, "token": "***"}})
        self.assertNotIn("unknown", pr.decode_report(b'{"waterLevel":1,"history":[]}\x00'))
        self.assertEqual(pr.describe_data(b'{"ssid":"S","code":2}'), {"ssid": "***", "code": 2})
        self.assertEqual(pr.describe_data(b"\x01\x02"), "<2 Bytes, kein JSON>")

    def test_split_and_wanted(self):
        serial, topic, sub, blob = pr.split_message(message("dpLog", "dose", b'{"value":1}'))
        self.assertEqual((serial, topic, sub, blob), ("RFDA000000000001", "dpLog", "dose", b'{"value":1}'))
        self.assertIn((topic, sub), pr.WANTED)
        self.assertIsNone(pr.split_message(b"too\x00short"))
        for secret in (("geConnect", "login"), ("user", "wifi"), ("geSet", "time")):
            self.assertNotIn(secret, pr.WANTED)


if __name__ == "__main__":
    unittest.main()
