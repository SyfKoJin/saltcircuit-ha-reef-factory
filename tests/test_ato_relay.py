"""Vermittler der ATO-Integration mit simulierter Cloud und simuliertem Gerät (kein Netz nötig)."""
import asyncio
import time
import os
import socket
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch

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


class DebugLogTest(unittest.TestCase):
    """Debug-Log: Inhalt wird gezeigt, Zugangs- und WLAN-Daten bleiben draußen."""

    def test_describe_hides_credentials(self):
        text = pr.describe("dpReport", "all", b'{"waterLevel":-1,"settings":{"ssid":"SECRETSSID","mode":1}}\x00')
        self.assertIn('"waterLevel":-1', text)
        self.assertIn('"mode":1', text)
        self.assertNotIn("SECRETSSID", text)
        for topic, sub, data in (("geConnect", "login", LOGIN), ("geReport", "wifi", OTHER)):
            self.assertNotIn("SECRET", pr.describe(topic, sub, data))
        self.assertIn("kein JSON", pr.describe("x", "y", b"abc"))

    def test_cloud_direction_is_logged_at_debug(self):
        tap = rl._Tap("cloud", {}, None)
        tap.http_done = True
        command = frame("dpSet", "dose", b'{"value":10000,"password":"SECRETPW"}\x00')
        with self.assertLogs(rl._LOGGER, "DEBUG") as logs:
            tap.feed(ws(command, False))
        text = "\n".join(logs.output)
        self.assertIn("dpSet/dose", text)
        self.assertIn('"value":10000', text)
        self.assertNotIn("SECRETPW", text)


SERIAL = "RFDA010000000000"


def frame_j(topic: str, sub: str, join: str, data: bytes) -> bytes:
    return b"\x00".join((SERIAL.encode(), topic.encode(), sub.encode(), join.encode(), data))


class SendTest(unittest.IsolatedAsyncioTestCase):
    """Befehle aus Home Assistant an die ATO (simulierte Cloud und simuliertes Gerät)."""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cert, key = rl.ensure_certificate(self.tmp.name)
        server_ctx = rl.server_context(cert, key)
        self.client_ctx = ssl.create_default_context(cafile=cert)
        self.script = None
        self.release = asyncio.Event()

        async def cloud(reader, writer):
            try:
                await reader.readexactly(len(REQUEST))
                writer.write(RESPONSE)
                await self.script(reader, writer)
            except (ConnectionError, asyncio.IncompleteReadError):
                pass
            finally:
                writer.close()

        self.cloud = await asyncio.start_server(cloud, "127.0.0.1", 0, ssl=server_ctx)
        self.port = free_port()
        self.relay = rl.AtoRelay(
            server_ctx, ssl.create_default_context(cafile=cert), lambda *m: None, lambda s: None,
            upstream_ip="127.0.0.1", upstream_ports={444: self.cloud.sockets[0].getsockname()[1]})
        await self.relay.start("127.0.0.1", {444: self.port})

    async def asyncTearDown(self):
        self.relay.stop()
        self.cloud.close()
        self.tmp.cleanup()

    async def _device(self):
        reader, writer = await asyncio.open_connection(
            "127.0.0.1", self.port, ssl=self.client_ctx, server_hostname=rl.CLOUD_HOST)
        writer.write(REQUEST)
        await reader.readexactly(len(RESPONSE))
        return reader, writer

    @staticmethod
    async def _frame(reader):
        first, second = await asyncio.wait_for(reader.readexactly(2), 5)
        return first & 0x0F, await asyncio.wait_for(reader.readexactly(second & 0x7F), 5)

    async def _until_closed(self, reader, writer):
        try:
            await asyncio.wait_for(reader.read(), 10)
        except asyncio.TimeoutError:
            pass

    async def test_command_uses_the_session_id_of_the_cloud(self):
        async def script(reader, writer):
            writer.write(ws(frame_j("daConnect", "join", "J42", SERIAL.encode() + b"\x00"), False, opcode=1))
            await self._until_closed(reader, writer)

        self.script = script
        reader, writer = await self._device()
        self.assertEqual((await self._frame(reader))[0], 1)  # Join der Cloud kommt unverändert an
        writer.write(ws(REPORT, True))  # das Gerät meldet sich, damit die Seriennummer bekannt ist
        await writer.drain()
        await asyncio.sleep(0.2)
        self.assertTrue(await self.relay.send(SERIAL, "dpSet", "settings", {"lighting": 1}))
        opcode, payload = await self._frame(reader)
        self.assertEqual(opcode, 1)  # gleiche Frame-Art wie die Cloud
        self.assertEqual(payload, frame_j("dpSet", "settings", "J42", b'{"lighting":1}\x00'))
        self.assertTrue(await self.relay.send(SERIAL, "dpGet", "all", None))
        self.assertEqual((await self._frame(reader))[1], frame_j("dpGet", "all", "J42", b"\x00"))
        writer.close()

    async def test_own_session_without_session_id_of_the_cloud_and_no_command_for_unknown_device(self):
        async def script(reader, writer):
            await self._until_closed(reader, writer)  # die Cloud sagt nichts

        self.script = script
        reader, writer = await self._device()
        writer.write(ws(REPORT, True))
        await writer.drain()
        await asyncio.sleep(0.2)
        self.assertFalse(await self.relay.send("RFDA999999999999", "dpSet", "settings", {"lighting": 1}))
        self.assertTrue(await self.relay.send(SERIAL, "dpSet", "settings", {"lighting": 1}))
        _, joined = await self._frame(reader)  # erst die eigene Anmeldung, dann der Befehl mit derselben Kennung
        parts = joined.split(b"\x00")
        self.assertEqual((parts[1], parts[2]), (b"daConnect", b"join"))
        join = parts[3].decode()
        self.assertTrue(join)
        self.assertEqual((await self._frame(reader))[1], frame_j("dpSet", "settings", join, b'{"lighting":1}\x00'))
        writer.close()

    async def test_command_waits_until_the_cloud_frame_is_complete(self):
        join = ws(frame_j("daConnect", "join", "J42", SERIAL.encode() + b"\x00"), False)
        half = ws(frame_j("dpGet", "all", "J42", b"\x00"), False)

        async def script(reader, writer):
            writer.write(join + half[:5])  # ein Frame ist erst halb angekommen
            await writer.drain()
            await self.release.wait()
            writer.write(half[5:])
            await self._until_closed(reader, writer)

        self.script = script
        reader, writer = await self._device()
        writer.write(ws(REPORT, True))
        await writer.drain()
        await asyncio.sleep(0.2)
        task = asyncio.create_task(self.relay.send(SERIAL, "dpSet", "settings", {"lighting": 0}))
        await asyncio.sleep(0.3)
        self.assertFalse(task.done())  # wartet, statt in den halben Frame zu schreiben
        self.release.set()
        self.assertTrue(await task)
        await reader.readexactly(len(join) + len(half))
        self.assertEqual((await self._frame(reader))[1], frame_j("dpSet", "settings", "J42", b'{"lighting":0}\x00'))
        writer.close()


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
            try:
                self.cloud_got += await reader.readexactly(len(UPSTREAM))
            except asyncio.IncompleteReadError:
                pass  # das Gerät hat vorher getrennt
            await writer.drain()
            writer.close()

        self.cloud = await asyncio.start_server(cloud, "127.0.0.1", 0, ssl=self.server_ctx)
        cloud_port = self.cloud.sockets[0].getsockname()[1]
        self.cloud_port = cloud_port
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

    async def _local_device(self):
        """Gerät, das sich mit WebSocket-Handshake meldet, während die Cloud nicht erreichbar ist."""
        self.relay.upstream_ports = {444: free_port()}  # dort lauscht niemand
        reader, writer = await self._device()
        writer.write(b"GET /hardware32 HTTP/1.1\r\nHost: api.reeffactory.com\r\nUpgrade: websocket\r\n"
                     b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                     b"Sec-WebSocket-Protocol: reeffactory\r\n\r\n")
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        return reader, writer, head

    @staticmethod
    async def _server_frame(reader):
        first, second = await asyncio.wait_for(reader.readexactly(2), 5)
        payload = await reader.readexactly(second & 0x7F)
        return first & 0x0F, payload

    async def test_cloud_unreachable_is_served_locally(self):
        with patch.object(rl, "POLL_SECONDS", 0.2):
            reader, writer, head = await self._local_device()
            self.assertIn(b"101 Switching Protocols", head)
            self.assertIn(b"Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", head)  # Beispiel aus RFC 6455
            self.assertIn(b"Sec-WebSocket-Protocol: reeffactory", head)
            self.assertGreater(self.relay._cloud_down_until, time.monotonic())  # Cloud wird kurz nicht mehr versucht
            writer.write(ws(LOGIN, True))
            await writer.drain()
            topics = []
            for _ in range(2):
                opcode, payload = await self._server_frame(reader)
                self.assertEqual(opcode, 2)
                topics.append(tuple(payload.split(b"\x00")[1:3]))
            self.assertEqual(topics, [(b"geReport", b"login"), (b"geSet", b"time")])
            for _ in range(2):  # Anmeldung und Statusabfrage der echten Cloud
                _, payload = await self._server_frame(reader)
                topics.append(tuple(payload.split(b"\x00")[1:3]))
            self.assertEqual(topics[2:], [(b"daConnect", b"join"), (b"dpGet", b"all")])
            writer.write(ws(b"", True, opcode=9))  # ping wird beantwortet
            writer.write(ws(REPORT, True))
            writer.write(ws(OTHER, True))
            await writer.drain()
            await asyncio.sleep(0.5)
            self.assertEqual([m[1:3] for m in self.messages], [pr.REPORT])  # Zugangsdaten werden nie gelesen
            self.assertNotIn("SECRET", repr(self.messages))
            self.assertEqual(self.states, [True])
            writer.close()
            await asyncio.sleep(0.3)
            self.assertEqual(self.states, [True, False])

    async def test_cloud_forwarding_switched_off_is_served_locally(self):
        self.relay.upstream_ports = {444: self.cloud_port}  # die Cloud wäre erreichbar
        self.relay.set_cloud_enabled(False)
        reader = writer = None
        reader, writer = await self._device()
        writer.write(b"GET /hardware32 HTTP/1.1\r\nHost: api.reeffactory.com\r\nUpgrade: websocket\r\n"
                     b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        self.assertIn(b"101 Switching Protocols", head)  # sofort selbst beantwortet, ohne Cloud
        self.assertEqual(self.relay._cloud_down_until, 0.0)  # kein Fehlschlag gemerkt, die Cloud wurde nicht versucht
        writer.close()
        self.relay.set_cloud_enabled(True)
        self.assertTrue(self.relay.cloud_enabled)

    async def test_silent_connection_is_dropped(self):
        with patch.object(rl, "IDLE_SECONDS", 0.5):
            reader, writer, _ = await self._local_device()  # Notbetrieb: Gerät schweigt nach dem Handshake
            try:
                data = await asyncio.wait_for(reader.read(), 5)
            except ConnectionError:
                data = b""
            self.assertEqual(data, b"")
            # auch durchgereichte Verbindung ohne Meldung des Geräts
            self.relay.upstream_ports = {444: self.cloud_port}
            reader, writer = await self._device()
            writer.write(REQUEST)
            try:
                await asyncio.wait_for(reader.read(), 5)
            except ConnectionError:
                pass
            await asyncio.sleep(0.2)
            self.assertEqual(self.states[-1], False)

    async def test_serial_of_a_live_device_is_not_given_to_another_address(self):
        class Writer:
            transport = type("T", (), {"aborted": False, "abort": lambda self: setattr(self, "aborted", True)})()

            def get_extra_info(self, name):
                return None

        first, other = rl._Conn("192.168.10.5", Writer(), self.relay._claim), rl._Conn("192.168.10.9", Writer(), self.relay._claim)
        self.assertTrue(first.see("RFDA010000000000"))
        self.assertTrue(first.see("RFDA010000000000"))
        self.assertFalse(other.see("RFDA010000000000"))
        self.assertTrue(other.refused and other.writer.transport.aborted)
        first.last -= rl.LIVE_SECONDS + 1  # alte Verbindung ist still geworden
        third = rl._Conn("192.168.10.9", Writer(), self.relay._claim)
        self.assertTrue(third.see("RFDA010000000000"))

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
