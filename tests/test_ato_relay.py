"""Vermittler der ATO-Integration mit simulierter Cloud und simuliertem Gerät (kein Netz nötig)."""
import asyncio
import os
import socket
import ssl
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from ato_import import protocol as pr  # noqa: E402
from ato_import import relay as rl  # noqa: E402


def ws(payload: bytes, masked: bool, opcode=2, fin=True) -> bytes:
    head = bytes([(0x80 if fin else 0) | opcode])
    size = len(payload)
    bit = 0x80 if masked else 0
    head += bytes([bit | size]) if size < 126 else bytes([bit | 126]) + size.to_bytes(2, "big")
    if not masked:
        return head + payload
    mask = os.urandom(4)
    return head + mask + bytes(c ^ mask[i & 3] for i, c in enumerate(payload))


def frame(topic: str, sub: str, data: bytes) -> bytes:
    return b"\x00".join((b"RFDA010000000000", topic.encode(), sub.encode(), b"", data))


REPORT = frame("dpReport", "all", b'{"waterLevel":0,"todayDosed":1500000}\x00')
DOSE = frame("dpLog", "dose", b'{"value": 20000}\x00')
LOGIN = frame("geConnect", "login", b'{"email":"a@example.org","token":"SECRETTOKEN"}\x00')
OTHER = frame("geReport", "wifi", b'{"ssid":"SECRETSSID"}\x00')
REQUEST = (b"GET /hardware32 HTTP/1.1\r\nHost: api.reeffactory.com\r\nAuthorization: Basic SECRETHEADER\r\n"
           b"Sec-WebSocket-Protocol: reeffactory\r\n\r\n")
RESPONSE = b"HTTP/1.1 101 Switching Protocols\r\n\r\n"
# Nachrichten in beliebigen Stücken, eine davon auf zwei Frames verteilt
UPSTREAM = (ws(LOGIN, True) + ws(REPORT[:30], True, fin=False) + ws(REPORT[30:], True, opcode=0)
            + ws(OTHER, True) + ws(DOSE, True) + ws(b"no reef frame", True) + ws(b"", True, opcode=9))
DOWNSTREAM = ws(frame("dpGet", "all", b"\x00"), False)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class RelayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cert, key = rl.ensure_certificate(self.tmp.name)
        self.cert = cert
        self.server_ctx = rl.server_context(cert, key)
        self.client_ctx = ssl.create_default_context(cafile=cert)
        self.messages, self.states, self.serials, self.cloud_got = [], [], [], bytearray()

        async def cloud(reader, writer):
            self.cloud_got += await reader.readexactly(len(REQUEST))
            writer.write(RESPONSE + DOWNSTREAM)
            self.cloud_got += await reader.readexactly(len(UPSTREAM))
            await writer.drain()
            writer.close()

        self.cloud = await asyncio.start_server(cloud, "127.0.0.1", 0, ssl=self.server_ctx)
        cloud_port = self.cloud.sockets[0].getsockname()[1]
        self.port = free_port()
        self.relay = rl.AtoRelay(
            self.server_ctx, ssl.create_default_context(cafile=self.cert),
            lambda *msg: self.messages.append(msg), self.states.append,
            upstream_ip="127.0.0.1", upstream_ports={444: cloud_port}, on_serial=self.serials.append)
        await self.relay.start("127.0.0.1", {444: self.port})

    async def asyncTearDown(self):
        self.relay.stop()
        self.cloud.close()
        self.tmp.cleanup()

    async def _device(self):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", self.port, ssl=self.client_ctx, server_hostname=rl.CLOUD_HOST)
        return reader, writer

    async def test_bytes_unchanged_and_only_status_is_read(self):
        reader, writer = await self._device()
        writer.write(REQUEST)
        self.assertEqual(await reader.readexactly(len(RESPONSE + DOWNSTREAM)), RESPONSE + DOWNSTREAM)
        for i in range(0, len(UPSTREAM), 37):
            writer.write(UPSTREAM[i:i + 37])
            await writer.drain()
        try:
            await asyncio.wait_for(reader.read(), 5)
        except ConnectionError:
            pass
        await asyncio.sleep(0.2)
        self.assertEqual(bytes(self.cloud_got), REQUEST + UPSTREAM)  # nichts verändert
        self.assertEqual([m[1:3] for m in self.messages], [pr.REPORT, pr.DOSE])
        self.assertEqual(self.messages[0][0], "RFDA010000000000")
        self.assertEqual(pr.decode_report(self.messages[0][3])["today_ml"], 150.0)
        self.assertEqual(pr.decode_dose(self.messages[1][3]), 2.0)
        # Zugangsdaten und WLAN-Daten erreichen die Auswertung nie
        text = repr(self.messages)
        for secret in ("SECRET", "example.org", "geConnect", "wifi"):
            self.assertNotIn(secret, text)
        self.assertEqual(self.states, [True, False])
        # die Seriennummer wird für die Suche gemeldet, sonst nichts
        self.assertEqual(set(self.serials), {"RFDA010000000000"})

    async def test_rejected_certificate_does_not_announce_a_connection(self):
        with self.assertRaises(ssl.SSLError):
            await asyncio.open_connection("127.0.0.1", self.port, ssl=ssl.create_default_context(),
                                          server_hostname=rl.CLOUD_HOST)
        await asyncio.sleep(0.3)
        self.assertEqual(self.states, [])

    async def test_cloud_unreachable_closes_device_connection(self):
        self.relay.upstream_ports = {444: free_port()}  # dort lauscht niemand
        reader, writer = await self._device()
        writer.write(REQUEST)
        try:
            data = await asyncio.wait_for(reader.read(), 5)
        except ConnectionError:
            data = b""
        self.assertEqual(data, b"")
        self.assertEqual(self.states, [])

    async def test_required_port_in_use_raises(self):
        busy = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        port = busy.sockets[0].getsockname()[1]
        relay = rl.AtoRelay(self.server_ctx, ssl.create_default_context(), lambda *m: None, lambda s: None)
        try:
            with self.assertRaises(OSError):
                await relay.start("127.0.0.1", {444: port})
        finally:
            busy.close()
        self.assertEqual(relay.servers, [])

    async def test_optional_port_in_use_is_skipped(self):
        busy = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        busy_port = busy.sockets[0].getsockname()[1]
        relay = rl.AtoRelay(self.server_ctx, ssl.create_default_context(), lambda *m: None, lambda s: None)
        try:
            opened = await relay.start("127.0.0.1", {444: free_port(), 445: busy_port})
        finally:
            busy.close()
            relay.stop()
        self.assertEqual(opened, [444])

    def test_certificate_is_reused(self):
        cert, key = rl.ensure_certificate(self.tmp.name)
        with open(cert, "rb") as f:
            first = f.read()
        rl.ensure_certificate(self.tmp.name)
        with open(cert, "rb") as f:
            self.assertEqual(f.read(), first)
        self.assertEqual(os.stat(key).st_mode & 0o077, 0)  # Schlüssel nur für den Besitzer


if __name__ == "__main__":
    unittest.main()
