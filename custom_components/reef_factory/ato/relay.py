"""Vermittler zwischen Reef-Factory-Geräten und der echten Cloud (läuft in Home Assistant).

Das Gerät verbindet sich dank DNS-Umschreibung von api.reeffactory.com mit diesem Rechner.
Der Vermittler leitet alle Bytes unverändert an die echte Cloud weiter und liest nur den
Status des Geräts mit (`protocol.WANTED`). Er ändert oder verwirft keine Nachricht der Cloud oder
des Geräts. Eigene Befehle aus Home Assistant (`send`) schiebt er nur zwischen zwei Cloud-Frames ein.
Dieses Modul benötigt kein Home Assistant und ist einzeln testbar.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import hashlib
import ipaddress
import logging
import os
import random
import socket
import ssl
import struct
import time
import zlib
from collections.abc import Callable

from . import protocol as pr
from .protocol import forwarded, split_message

_LOGGER = logging.getLogger(__name__)

CLOUD_HOST = "api.reeffactory.com"
DECODE_PORT = 444  # ESP32-Geräte (z. B. Dosing Pump ATO): TLS, hier wird mitgelesen
RAW_PORTS = (442, 80, 443, 445, 446)  # Klartext bzw. App: nur durchgereicht, nie gelesen
REQUIRED_PORTS = (442, 444)  # ohne diese verlöre ein Gerät seine Cloud-Verbindung
LIMIT = 1 << 20
IDLE_SECONDS = 120  # ohne jede Meldung (Geräte melden sich mindestens alle ~20 s) gilt die Verbindung als tot
LIVE_SECONDS = 60  # so lange gehört eine Seriennummer der bestehenden Verbindung
RETRY_CLOUD_SECONDS = 120  # im Notbetrieb: so oft wird geprüft, ob die Cloud wieder da ist
CLOUD_BUDGET_SECONDS = 4  # so lange darf der Verbindungsaufbau zur Cloud insgesamt dauern (das Gerät wartet nicht lange)
CLOUD_DOWN_SECONDS = 60  # nach einem Fehlschlag wird die Cloud so lange nicht versucht (Notbetrieb sofort)
POLL_SECONDS = 30  # im Notbetrieb: so oft wird der Status abgefragt
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

MessageCallback = Callable[[str, str, str, bytes], None]


class _Conn:
    """Zustand einer Geräteverbindung: Adresse, Seriennummer, letzte Meldung."""

    def __init__(self, peer: str, writer, claim) -> None:
        self.peer, self.writer, self._claim = peer, writer, claim
        self.serial: str | None = None
        self.last = time.monotonic()
        self.refused = False
        self.join: str | None = None  # Sitzungskennung, die die Cloud in ihren Befehlen verwendet
        self.opcode = 2  # Frame-Art der Cloud (Text oder Binär), wird übernommen
        self.cloud_tap: _Tap | None = None

    def at_boundary(self) -> bool:
        """Ein eigener Befehl darf nur zwischen zwei Cloud-Frames eingeschoben werden."""
        return self.cloud_tap is None or self.cloud_tap.at_boundary()

    def see(self, serial: str) -> bool:
        """Meldet die Seriennummer aus einer Nachricht; False, wenn sie einem anderen Gerät gehört."""
        self.last = time.monotonic()
        return self._claim(self, serial)


# --- Mitlesen ---------------------------------------------------------------------

class _Tap:
    """Liest eine Richtung einer WebSocket-Verbindung mit."""

    def __init__(self, direction: str, shared: dict, on_message: MessageCallback | None,
                 on_serial: Callable[[str], None] | None = None, on_frame: Callable | None = None) -> None:
        self.direction, self.shared, self.on_message = direction, shared, on_message
        self.on_serial, self.on_frame = on_serial, on_frame
        self.data_opcode = 2
        self.buf = bytearray()
        self.message = bytearray()
        self.compressed = False
        self.inflater = None
        self.http_done = False
        self.broken = False

    def feed(self, data: bytes) -> None:
        if self.broken:
            return
        try:
            self.buf += data
            if not self.http_done and not self._http():
                return
            if self.on_message is None and self.on_frame is None and not _LOGGER.isEnabledFor(logging.DEBUG):
                self.buf.clear()  # ohne Debug-Log ist nur der Kopf der Cloud-Antwort interessant
                return
            while self._frame():
                pass
            if len(self.buf) > LIMIT or len(self.message) > LIMIT:
                raise ValueError("message too large")
        except Exception as err:  # Mitlesen darf die Verbindung nie stören
            self.broken = True
            _LOGGER.debug("Mitlesen (%s) beendet: %s", self.direction, type(err).__name__)

    def at_boundary(self) -> bool:
        """Kein halber Frame und keine halbe Nachricht im Puffer."""
        return not self.broken and not self.buf and not self.message

    def _http(self) -> bool:
        end = self.buf.find(b"\r\n\r\n")
        if end < 0:
            if len(self.buf) > 8192:
                raise ValueError("no HTTP header")
            return False
        lines = bytes(self.buf[:end]).decode("latin1").split("\r\n")
        del self.buf[:end + 4]
        headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
        # Kopfzeilen können Zugangsdaten enthalten: nur die Kompression wird ausgewertet
        if "permessage-deflate" in headers.get("sec-websocket-extensions", ""):
            self.shared["deflate"] = True
        self.http_done = True
        return True

    def _frame(self) -> bool:
        b = self.buf
        if len(b) < 2:
            return False
        fin, rsv1, opcode = b[0] & 0x80, b[0] & 0x40, b[0] & 0x0F
        masked, size, pos = b[1] & 0x80, b[1] & 0x7F, 2
        if size >= 126:
            extra = 2 if size == 126 else 8
            if len(b) < pos + extra:
                return False
            size, pos = int.from_bytes(b[pos:pos + extra], "big"), pos + extra
        if size > LIMIT:
            raise ValueError("frame too large")
        mask = b""
        if masked:
            mask, pos = bytes(b[pos:pos + 4]), pos + 4
        if len(b) < pos + size:
            return False
        payload = bytes(b[pos:pos + size])
        del self.buf[:pos + size]
        if mask:
            payload = bytes(c ^ mask[i & 3] for i, c in enumerate(payload))
        if opcode >= 8:  # Steuerframes (ping, pong, close)
            return True
        if opcode:
            self.message = bytearray()
            self.compressed = bool(rsv1)
            self.data_opcode = opcode
        self.message += payload
        if fin:
            data = bytes(self.message)
            self.message = bytearray()
            if self.compressed and self.shared.get("deflate"):
                self.inflater = self.inflater or zlib.decompressobj(-15)
                data = self.inflater.decompress(data + b"\x00\x00\xff\xff", LIMIT)
            self._deliver(data)
        return True

    def _deliver(self, data: bytes) -> None:
        message = split_message(data)
        if message is not None:
            # Debug-Log: Meldungstyp und Inhalt (Zugangs- und WLAN-Daten werden geschwärzt)
            _LOGGER.debug("ATO-Meldung %s %s: %s/%s %s", self.direction, message[0], message[1], message[2],
                          pr.describe(message[1], message[2], message[3]))
        if message is not None and self.on_frame is not None:
            try:
                self.on_frame(*message[:3], data.split(b"\x00", 4)[3].decode("latin1"), self.data_opcode)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Auswertung der Cloud-Meldung fehlgeschlagen")
        if self.on_message is None:
            return
        if message is not None and self.on_serial is not None:
            try:
                self.on_serial(message[0])  # nur die Seriennummer, nie der Inhalt
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Auswertung der Seriennummer fehlgeschlagen")
        if message is None or not forwarded(message[1], message[2]):
            return
        try:
            self.on_message(*message)
        except Exception:  # noqa: BLE001 - Fehler der Auswertung dürfen den Vermittler nicht stoppen
            _LOGGER.exception("Auswertung der Meldung %s/%s fehlgeschlagen", message[1], message[2])


# --- echte Cloud finden -----------------------------------------------------------

def resolve_public(host: str, server: str, timeout: float = 4.0) -> list[str]:
    """A-Einträge von einem öffentlichen DNS-Server, damit die Umschreibung keine Schleife auslöst."""
    qid = random.getrandbits(16)
    query = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)
    query += b"".join(bytes([len(p)]) + p.encode() for p in host.split(".")) + b"\x00"
    query += struct.pack(">HH", 1, 1)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.connect((server, 53))
        sock.send(query)
        reply = sock.recv(4096)
    rid, _, questions, answers = struct.unpack(">HHHH", reply[:8])
    if rid != qid:
        raise OSError("DNS reply does not match")

    def skip_name(pos: int) -> int:
        while reply[pos]:
            if reply[pos] & 0xC0:
                return pos + 2
            pos += reply[pos] + 1
        return pos + 1

    pos = 12
    for _ in range(questions):
        pos = skip_name(pos) + 4
    found = []
    for _ in range(answers):
        pos = skip_name(pos)
        rtype, _, _, size = struct.unpack(">HHIH", reply[pos:pos + 10])
        pos += 10
        if rtype == 1 and size == 4:
            address = socket.inet_ntoa(reply[pos:pos + 4])
            if ipaddress.ip_address(address).is_global:  # nie zurück ins eigene Netz verbinden
                found.append(address)
        pos += size
    if not found:
        raise OSError(f"no public address for {host}")
    return found


# --- Zertifikat -------------------------------------------------------------------

def ensure_certificate(directory: str) -> tuple[str, str]:
    """Selbst erstelltes Zertifikat für api.reeffactory.com (die ATO prüft es nicht streng)."""
    cert_path, key_path = os.path.join(directory, "relay.crt"), os.path.join(directory, "relay.key")
    if os.path.exists(cert_path) and os.path.exists(key_path):
        return cert_path, key_path
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CLOUD_HOST)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(CLOUD_HOST)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                          data_encipherment=False, key_agreement=False, key_cert_sign=True,
                          crl_sign=False, encipher_only=False, decipher_only=False),
            critical=True)
        .sign(key, hashes.SHA256())
    )
    os.makedirs(directory, exist_ok=True)
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    with open(cert_path, "wb") as out:
        out.write(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def server_context(cert: str, key: str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


# --- Vermittler -------------------------------------------------------------------

def reset(writer) -> None:
    """Verbindung mit TCP-Reset beenden.

    Laut Referenzprojekt verbindet sich die Firmware nach einem vom Server ausgehenden
    Close nicht neu, nach einem Reset aber schon.
    """
    try:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    except OSError:
        pass
    writer.transport.abort()


class _PausedProtocol(asyncio.StreamReaderProtocol):
    """Liest nichts, bis TLS steht, damit kein Byte des Handshakes verloren geht."""

    def connection_made(self, transport):
        transport.pause_reading()
        super().connection_made(transport)


class AtoRelay:
    def __init__(self, server_ctx: ssl.SSLContext, upstream_ctx: ssl.SSLContext,
                 on_message: MessageCallback, on_state: Callable[[bool], None], *,
                 dns: str = "1.1.1.1", upstream_ip: str | None = None,
                 upstream_ports: dict[int, int] | None = None,
                 on_serial: Callable[[str], None] | None = None) -> None:
        self.on_serial = on_serial
        self.server_ctx, self.upstream_ctx = server_ctx, upstream_ctx
        self.on_message, self.on_state = on_message, on_state
        self.dns, self.upstream_ip = dns, upstream_ip
        self.upstream_ports = upstream_ports or {}
        self._cache: tuple[float, list[str]] = (0.0, [])
        self._cloud_down_until = 0.0  # monotone Zeit, bis zu der die Cloud als nicht erreichbar gilt
        self.cloud_enabled = True  # False: nichts an die Cloud weitergeben, das Gerät wird immer selbst beantwortet
        self._warned_tls = False
        self.writers: set = set()
        self.servers: list = []
        self._live: dict[str, _Conn] = {}
        self._refused: set = set()

    async def start(self, host: str = "0.0.0.0", ports: dict[int, int] | None = None) -> list[int]:
        """Lauscht auf den Cloud-Ports; `ports` ordnet Cloud-Port einem lokalen Port zu (Tests)."""
        wanted = ports or {port: port for port in (DECODE_PORT, *RAW_PORTS)}
        opened = []
        for port, local in wanted.items():
            try:
                await self._listen(host, port, local)
            except OSError as err:
                if port in REQUIRED_PORTS:
                    self.stop()
                    raise
                _LOGGER.warning("Port %s nicht verfügbar (%s): Dienste, die ihn nutzen, "
                                "erreichen die Cloud nicht", port, err)
            else:
                opened.append(port)
        return opened

    async def _listen(self, host: str, port: int, local: int) -> None:
        loop = asyncio.get_running_loop()
        decode = port == DECODE_PORT

        def factory():
            protocol = _PausedProtocol if decode else asyncio.StreamReaderProtocol
            return protocol(asyncio.StreamReader(), lambda r, w: self._handle(port, decode, r, w))

        self.servers.append(await loop.create_server(factory, host, local))

    async def send(self, serial: str, topic: str, subtopic: str, payload: dict | None) -> bool:
        """Schickt einen Befehl an das Gerät, als käme er von der Cloud. False, wenn das nicht möglich ist.

        Hat die Cloud noch keine Sitzungskennung geschickt (sie tut das nur, wenn die App die ATO abfragt, z. B. nach
        einem Neustart von Home Assistant), meldet sich Home Assistant selbst an (`daConnect/join` mit eigener
        Kennung, wie im Notbetrieb). Schickt die Cloud später ihre Kennung, gilt wieder deren Kennung."""
        conn = self._live.get(serial)
        if conn is None or conn.refused or conn.writer.is_closing():
            return False
        for _ in range(20):  # höchstens 1 s auf das Ende eines laufenden Cloud-Frames warten
            if conn.at_boundary():
                break
            await asyncio.sleep(0.05)
        else:
            _LOGGER.warning("Befehl %s/%s nicht gesendet: Datenstrom zur ATO ist nicht frei", topic, subtopic)
            return False
        if self._live.get(serial) is not conn or conn.writer.is_closing():
            return False
        data = b""
        if conn.join is None:
            conn.join = str(int(time.time() * 1000))
            data = _ws_frame(conn.opcode, pr.frame_join(serial, conn.join))
            _LOGGER.info("Keine Sitzungskennung der Cloud für %s: Home Assistant meldet sich selbst an", conn.peer)
        conn.writer.write(data + _ws_frame(conn.opcode, pr.frame_command(serial, topic, subtopic, conn.join, payload)))
        await conn.writer.drain()
        _LOGGER.debug("ATO-Befehl an %s: %s/%s %s", serial, topic, subtopic, payload)
        return True

    def set_cloud_enabled(self, enabled: bool) -> None:
        """Schaltet die Weiterleitung an die Cloud ein oder aus. Die Verbindung des Geräts wird getrennt,
        damit es sich neu verbindet (dann direkt im Notbetrieb oder wieder über die Cloud)."""
        if enabled == self.cloud_enabled:
            return
        self.cloud_enabled = enabled
        self._cloud_down_until = 0.0
        _LOGGER.info("Weiterleitung an die Reef-Factory-Cloud %s", "eingeschaltet" if enabled else "ausgeschaltet")
        for conn in list(self._live.values()):
            reset(conn.writer)

    def stop(self) -> None:
        for server in self.servers:
            server.close()
        self.servers.clear()
        for writer in list(self.writers):
            reset(writer)

    async def _addresses(self) -> list[str]:
        if self.upstream_ip:
            return [self.upstream_ip]
        stamp, known = self._cache
        if known and time.monotonic() - stamp < 60:
            return known
        try:
            known = await asyncio.get_running_loop().run_in_executor(
                None, resolve_public, CLOUD_HOST, self.dns)
            self._cache = (time.monotonic(), known)
        except (OSError, IndexError, struct.error):
            if not known:
                raise
        return known

    async def _connect_cloud(self, port: int, tls: bool):
        """Verbindung zur Cloud; Namensauflösung und alle Adressen zusammen höchstens CLOUD_BUDGET_SECONDS."""
        async def attempt():
            last: Exception = OSError("no address")
            for address in await self._addresses():
                try:
                    extra = {"ssl": self.upstream_ctx, "server_hostname": CLOUD_HOST} if tls else {}
                    return await asyncio.open_connection(address, self.upstream_ports.get(port, port), **extra)
                except OSError as err:
                    last = err
            raise last

        return await asyncio.wait_for(attempt(), CLOUD_BUDGET_SECONDS)

    def _state(self, connected: bool) -> None:
        try:
            self.on_state(connected)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Statusmeldung fehlgeschlagen")

    def _claim(self, conn: _Conn, serial: str) -> bool:
        """Eine Seriennummer gehört der Verbindung, die sie gerade benutzt: ein anderes Gerät kommt nur herein,
        wenn die bestehende Verbindung eine Minute still war (ein Gerät mit neuer Adresse darf es dann)."""
        if conn.serial == serial:
            return True
        holder = self._live.get(serial)
        if holder is not None and holder is not conn and holder.peer != conn.peer \
                and time.monotonic() - holder.last < LIVE_SECONDS:
            if (serial, conn.peer) not in self._refused:
                self._refused.add((serial, conn.peer))
                _LOGGER.warning("Verbindung für %s von %s abgelehnt: das Gerät ist von %s verbunden",
                                serial, conn.peer, holder.peer)
            conn.refused = True
            reset(conn.writer)
            return False
        conn.serial = serial
        self._live[serial] = conn
        return True

    async def _handle(self, port: int, decode: bool, reader, writer) -> None:
        peer = (writer.get_extra_info("peername") or ("?",))[0]
        _LOGGER.debug("Verbindung von %s auf Port %s", peer, port)
        self.writers.add(writer)
        conn = _Conn(peer, writer, self._claim) if decode else None
        up = None
        announced = False
        try:
            if decode:
                try:
                    await asyncio.wait_for(writer.start_tls(self.server_ctx), 20)
                except (OSError, asyncio.TimeoutError) as err:
                    if not self._warned_tls:
                        self._warned_tls = True
                        _LOGGER.warning("TLS-Handshake mit %s fehlgeschlagen: %s", peer, str(err)[:120])
                    return
            try:
                if decode and not self.cloud_enabled:
                    raise ConnectionRefusedError("Cloud-Weiterleitung ausgeschaltet")  # gleich Notbetrieb
                if decode and time.monotonic() < self._cloud_down_until:
                    raise ConnectionRefusedError("Cloud kurz zuvor nicht erreichbar")  # gleich Notbetrieb
                try:
                    up_reader, up = await self._connect_cloud(port, tls=decode)
                except (OSError, asyncio.TimeoutError):
                    if decode:
                        self._cloud_down_until = time.monotonic() + CLOUD_DOWN_SECONDS
                    raise
                self._cloud_down_until = 0.0
            except (OSError, asyncio.TimeoutError) as err:
                _LOGGER.debug("Cloud nicht erreichbar (Port %s): %s", port, str(err)[:120])
                if decode:
                    _LOGGER.warning("Reef-Factory-Cloud nicht erreichbar (%s): Notbetrieb für %s, Home Assistant "
                                    "beantwortet das Gerät selbst", str(err)[:80] or type(err).__name__, peer)
                    announced = True
                    self._state(True)
                    await self._serve_locally(reader, writer, conn, port)
                return
            self.writers.add(up)
            if decode:
                announced = True
                self._state(True)
            shared: dict = {}
            def cloud_frame(_serial, topic, _subtopic, joinid, opcode) -> None:
                if topic in ("daConnect", "dpGet", "dpSet") and joinid and joinid != conn.join:
                    if conn.join is None:
                        _LOGGER.info("Sitzungskennung der Cloud für %s erhalten (%s Zeichen)", conn.peer, len(joinid))
                    conn.join = joinid
                if opcode in (1, 2):
                    conn.opcode = opcode

            taps = (
                _Tap("device", shared, lambda *m: None if conn.refused else self.on_message(*m), conn.see),
                _Tap("cloud", shared, None, on_frame=cloud_frame),
            ) if decode else (None, None)
            if decode:
                conn.cloud_tap = taps[1]
            if decode and self.on_serial is not None:
                inner_see = conn.see

                def see(serial: str, _inner=inner_see) -> bool:
                    ok = _inner(serial)
                    if ok:
                        self.on_serial(serial)
                    return ok

                taps[0].on_serial = see

            async def pipe(source, target, tap, idle=None) -> None:
                while True:
                    try:
                        data = await (asyncio.wait_for(source.read(65536), idle) if idle else source.read(65536))
                    except asyncio.TimeoutError:
                        _LOGGER.warning("Keine Meldung von %s seit %s s: Verbindung wird beendet", peer, idle)
                        return
                    if not data:
                        return
                    if conn is not None and tap is taps[0]:
                        conn.last = time.monotonic()
                    if tap:
                        tap.feed(data)  # vor dem Weiterreichen: so sieht `send` immer den Stand des Datenstroms
                    target.write(data)
                    await target.drain()

            tasks = [asyncio.create_task(pipe(reader, up, taps[0], IDLE_SECONDS if decode else None)),
                     asyncio.create_task(pipe(up_reader, writer, taps[1]))]
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            _LOGGER.debug("Verbindung von %s auf Port %s beendet", peer, port)
            if conn is not None and conn.serial and self._live.get(conn.serial) is conn:
                del self._live[conn.serial]
            if announced and not (conn is not None and conn.refused):
                self._state(False)
            for w in (writer, up):
                if w is not None:
                    self.writers.discard(w)
                    if decode and w is writer:
                        reset(w)
                    else:
                        w.close()

    # --- Notbetrieb: die echte Cloud ist nicht erreichbar ---------------------------

    async def _serve_locally(self, reader, writer, conn: _Conn, port: int) -> None:
        """Nimmt das Gerät selbst an (WebSocket), quittiert die Anmeldung und fragt den Status ab."""
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 20)
        lines = head.decode("latin1").split("\r\n")
        headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
        key = headers.get("sec-websocket-key")
        if not key:
            return
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        offered = [p.strip() for p in headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
        answer = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                  f"Sec-WebSocket-Accept: {accept}\r\n")
        if offered:
            answer += f"Sec-WebSocket-Protocol: {offered[0]}\r\n"
        writer.write((answer + "\r\n").encode())
        await writer.drain()
        retry = asyncio.create_task(self._retry_cloud(writer, port))
        poll: asyncio.Task | None = None
        message = bytearray()
        try:
            while True:
                try:
                    opcode, fin, payload = await asyncio.wait_for(_read_frame(reader), IDLE_SECONDS)
                except asyncio.TimeoutError:
                    _LOGGER.warning("Keine Meldung von %s seit %s s: Verbindung wird beendet", conn.peer, IDLE_SECONDS)
                    return
                conn.last = time.monotonic()
                if opcode == 8:
                    return
                if opcode == 9:
                    writer.write(_ws_frame(10, payload))
                    continue
                if opcode == 10:
                    continue
                message = bytearray(payload) if opcode in (1, 2) else message + payload
                if not fin:
                    continue
                data, message = bytes(message), bytearray()
                parsed = split_message(data)
                if parsed is None or not conn.see(parsed[0]):
                    if conn.refused:
                        return
                    continue
                serial = parsed[0]
                if self.on_serial is not None:
                    self.on_serial(serial)
                if parsed[1:3] == ("geConnect", "login"):
                    writer.write(_ws_frame(2, pr.frame_login_ok(serial)))
                    writer.write(_ws_frame(2, pr.frame_time(serial, datetime.datetime.now())))
                    if poll is None:
                        poll = asyncio.create_task(self._poll(writer, serial, conn))
                elif forwarded(parsed[1], parsed[2]):
                    try:
                        self.on_message(*parsed)
                    except Exception:  # noqa: BLE001
                        _LOGGER.exception("Auswertung der Meldung %s/%s fehlgeschlagen", parsed[1], parsed[2])
                await writer.drain()
        finally:
            retry.cancel()
            if poll is not None:
                poll.cancel()

    async def _poll(self, writer, serial: str, conn: _Conn) -> None:
        joinid = conn.join = str(int(time.time() * 1000))
        await asyncio.sleep(1.0)
        while True:
            writer.write(_ws_frame(2, pr.frame_join(serial, joinid)))
            writer.write(_ws_frame(2, pr.frame_get_all(serial, joinid)))
            await writer.drain()
            await asyncio.sleep(POLL_SECONDS)

    async def _retry_cloud(self, writer, port: int) -> None:
        """Ist die Cloud wieder erreichbar, wird das Gerät getrennt; es verbindet sich dann über die Cloud neu."""
        while True:
            await asyncio.sleep(RETRY_CLOUD_SECONDS)
            if not self.cloud_enabled:
                continue
            try:
                _, probe = await self._connect_cloud(port, tls=True)
            except (OSError, asyncio.TimeoutError):
                continue
            probe.close()
            self._cloud_down_until = 0.0
            _LOGGER.info("Reef-Factory-Cloud wieder erreichbar: Gerät verbindet sich neu")
            reset(writer)
            return


async def _read_frame(reader) -> tuple[int, bool, bytes]:
    """Ein WebSocket-Frame vom Gerät (maskiert), ohne Erweiterungen."""
    first, second = await reader.readexactly(2)
    size = second & 0x7F
    if first & 0x70:
        raise ValueError("unexpected WebSocket extension")
    if size == 126:
        size = int.from_bytes(await reader.readexactly(2), "big")
    elif size == 127:
        size = int.from_bytes(await reader.readexactly(8), "big")
    if size > LIMIT:
        raise ValueError("frame too large")
    mask = await reader.readexactly(4) if second & 0x80 else b""
    payload = await reader.readexactly(size)
    if mask:
        payload = bytes(c ^ mask[i & 3] for i, c in enumerate(payload))
    return first & 0x0F, bool(first & 0x80), payload


def _ws_frame(opcode: int, payload: bytes) -> bytes:
    """Ein WebSocket-Frame vom Server (nicht maskiert)."""
    size = len(payload)
    if size < 126:
        head = bytes([0x80 | opcode, size])
    elif size < 1 << 16:
        head = bytes([0x80 | opcode, 126]) + size.to_bytes(2, "big")
    else:
        head = bytes([0x80 | opcode, 127]) + size.to_bytes(8, "big")
    return head + payload
