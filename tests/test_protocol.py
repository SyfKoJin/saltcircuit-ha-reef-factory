"""Synthetic frames plus one real frame (Reef Flare Pro M, firmware 1.0.0)."""
import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "reef_factory" / "flare"))
import protocol as pr


def precise(channels):
    plist = bytes([1]) + "Test".encode("utf-16-be") + b"\0\0" + b"\x01"
    pts = b"".join(m.to_bytes(2, "big") + bytes([v] * channels) for m, v in ((0, 0), (720, 80), (1440, 0)))
    blob = bytes([35, 0]) + len(plist).to_bytes(2, "big") + plist + bytes(4) + bytes([3]) + pts + bytes([90]) + bytes(5)
    return pr.parse_frame(pr.build_frame("rfRefresh", "preciseData", blob, "RFRFS0000000000X"))


REAL = "380200430800470065006d0069007300630068007400000100470065006d0069007300630068007400650020004e006500750000000000000000000000000000000000000000000000e3d00900000000000000000001e00000000000000002583250645005050a0474325064500505090492415a645a00000004ce415a645a00000004dd2846503c00000004ec0000000000000005a0000000000000003c0000000016"


class T(unittest.TestCase):
    def test_real_frame(self):
        f = pr.parse_frame(pr.build_frame("rfRefresh", "preciseData", bytes.fromhex(REAL), "RFRFM0000000000X"))
        f.blob = bytes.fromhex(REAL)
        d = pr.decode_flare(f)
        self.assertEqual((d["temperature"], d["program"], d["channels"], d["intensity"]), (56, "Gemischt", 7, 60))
        self.assertEqual(len(d["points"]), 9)
        self.assertEqual(d["points"][2], {"time": "10:00", "levels": [50, 80, 100, 80, 5, 5, 10]})

    def test_channel_output(self):
        f = pr.parse_frame(pr.build_frame("rfRefresh", "preciseData", b"x", "RFRFM0000000000X"))
        f.blob = bytes.fromhex(REAL)
        d = pr.decode_flare(f)
        self.assertEqual(pr.channel_output(d, 12 * 60), [30.0, 48.0, 60.0, 48.0, 3.0, 3.0, 5.9])
        self.assertEqual(pr.channel_output(d, 9 * 60)[2], 30.0)
        self.assertEqual(pr.channel_output(d, 23 * 60), [0.0] * 7)
        self.assertIsNone(pr.channel_output({"mode": "manual"}, 0))

    def test_channel_counts(self):
        for n in (7, 8):
            d = pr.decode_flare(precise(n))
            self.assertEqual((d["channels"], d["intensity"], d["program"], d["temperature"]), (n, 90, "Test", 35))

    def test_truncated_gives_no_points(self):
        f = precise(7)
        f.blob = f.blob[:25]
        self.assertNotIn("points", pr.decode_flare(f))

    def test_other_topic(self):
        self.assertIsNone(pr.decode_flare(pr.parse_frame(pr.build_frame("refresh", "user"))))

    def test_no_write_commands(self):
        self.assertEqual([n for n in dir(pr) if n.startswith("frame_")], ["frame_get_config", "frame_subscribe"])


if __name__ == "__main__":
    unittest.main()
