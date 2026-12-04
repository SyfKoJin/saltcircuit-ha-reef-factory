"""Mini-DNS-Server: beantwortet nur den Namen der Reef-Factory-Cloud mit der Adresse von Home Assistant.

Alle anderen Fragen werden unverändert an den normalen DNS-Server weitergereicht. Damit die ATO
den Vermittler findet, muss im Router nur ihr DNS-Server auf Home Assistant zeigen.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import struct

_LOGGER = logging.getLogger(__name__)

CLOUD_NAME = "api.reeffactory.com"
DNS_PORT = 53
FALLBACK_UPSTREAM = ("1.1.1.1", 53)
FORWARD_TIMEOUT = 4.0
TTL = 60


def parse_question(packet: bytes) -> tuple[str, int, int] | None:
    """(Name in Kleinbuchstaben, Typ, Ende der Frage) einer einfachen Anfrage, sonst None."""
    if len(packet) < 17 or packet[2] & 0x80:  # zu kurz oder schon eine Antwort
        return None
    qdcount = struct.unpack(">H", packet[4:6])[0]
    if qdcount != 1:
        return None
    labels, pos = [], 12
    while True:
        if pos >= len(packet):
            return None
        length = packet[pos]
        if length == 0:
            pos += 1
            break
        if length & 0xC0 or pos + 1 + length > len(packet):
            return None
        labels.append(packet[pos + 1:pos + 1 + length].decode("ascii", "replace").lower())
        pos += 1 + length
    if pos + 4 > len(packet):
        return None
    qtype = struct.unpack(">H", packet[pos:pos + 2])[0]
    return ".".join(labels), qtype, pos + 4


def build_answer(packet: bytes, end: int, qtype: int, address: str) -> bytes:
    """Antwort auf die Frage: A-Eintrag mit der Adresse, für andere Typen "keine Daten" (leer, ohne Fehler)."""
    header = packet[:2] + b"\x81\x80" + b"\x00\x01" + (b"\x00\x01" if qtype == 1 else b"\x00\x00") + b"\x00\x00\x00\x00"
    answer = b""
    if qtype == 1:
        answer = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, TTL, 4) + socket.inet_aton(address)
    return header + packet[12:end] + answer


def default_gateway(route_table: str | None = None) -> str | None:
    """Adresse des Routers (Standard-Gateway), meist der eigentliche DNS-Server im Heimnetz."""
    try:
        text = route_table if route_table is not None else open("/proc/net/route", encoding="ascii").read()
    except OSError:
        return None
    for line in text.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 3 and fields[1] == "00000000" and int(fields[3], 16) & 2:
            return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    return None


def system_resolvers(own_address: str, route_table: str | None = None, resolv_conf: str | None = None) -> list[tuple[str, int]]:
    """Wohin Fragen gehen: zuerst der Router, dann die DNS-Server des Hosts (ohne uns selbst und ohne das
    interne Netz von Home Assistant, das wieder zu uns führen könnte), zuletzt ein öffentlicher als Ersatz."""
    found: list[tuple[str, int]] = []

    def add(address: str | None) -> None:
        if address and ":" not in address and address != own_address \
                and not address.startswith(("127.", "172.30.")) and (address, 53) not in found:
            found.append((address, 53))

    add(default_gateway(route_table))
    try:
        text = resolv_conf if resolv_conf is not None else open("/etc/resolv.conf", encoding="utf-8").read()
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == "nameserver":
                add(parts[1])
    except OSError:
        pass
    return found + [FALLBACK_UPSTREAM]


class _Forward(asyncio.DatagramProtocol):
    def __init__(self, reply) -> None:
        self.reply = reply

    def datagram_received(self, data, addr) -> None:
        self.reply(data)


class DnsHelper(asyncio.DatagramProtocol):
    def __init__(self, address: str, name: str = CLOUD_NAME, upstream: list[tuple[str, int]] | None = None) -> None:
        self.address = address
        self.name = name
        self.upstream = upstream if upstream is not None else system_resolvers(address)
        self.transport: asyncio.DatagramTransport | None = None
        self._tasks: set[asyncio.Task] = set()

    async def start(self, host: str = "0.0.0.0", port: int = DNS_PORT) -> int:
        """Wirft OSError, wenn der Port belegt ist. Gibt den tatsächlichen Port zurück."""
        loop = asyncio.get_running_loop()
        self.transport, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=(host, port))
        return self.transport.get_extra_info("sockname")[1]

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def datagram_received(self, data: bytes, addr) -> None:
        question = parse_question(data)
        if question is None:
            return
        name, qtype, end = question
        if name == self.name:
            _LOGGER.debug("DNS: %s von %s mit %s beantwortet (Typ %d)", name, addr[0], self.address, qtype)
            self.transport.sendto(build_answer(data, end, qtype, self.address), addr)
            return
        task = asyncio.get_running_loop().create_task(self._forward(data, addr))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _forward(self, data: bytes, addr) -> None:
        loop = asyncio.get_running_loop()
        for server in self.upstream:
            answer: asyncio.Future[bytes] = loop.create_future()
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _Forward(lambda reply: answer.done() or answer.set_result(reply)), remote_addr=server)
            try:
                transport.sendto(data)
                async with asyncio.timeout(FORWARD_TIMEOUT):
                    reply = await answer
                if self.transport is not None:
                    self.transport.sendto(reply, addr)
                return
            except (TimeoutError, OSError):
                continue
            finally:
                transport.close()
        _LOGGER.debug("DNS: keine Antwort der weiterleitenden Server für eine Anfrage von %s", addr[0])
