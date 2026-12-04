import asyncio
import os
import socket
import sys
import struct
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from ato_import import dns  # noqa: E402


def query(name, qtype=1, qid=0x1234):
    body = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\x00"
    return struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0) + body + struct.pack(">HH", qtype, 1)


class DnsTest(unittest.IsolatedAsyncioTestCase):
    async def _ask(self, port, packet):
        loop = asyncio.get_running_loop()
        got = loop.create_future()

        class P(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                got.done() or got.set_result(data)

        transport, _ = await loop.create_datagram_endpoint(P, remote_addr=("127.0.0.1", port))
        transport.sendto(packet)
        try:
            return await asyncio.wait_for(got, 5)
        finally:
            transport.close()

    async def asyncSetUp(self):
        loop = asyncio.get_running_loop()
        self.forwarded = []

        class Upstream(asyncio.DatagramProtocol):
            def connection_made(s, transport):
                s.transport = transport

            def datagram_received(s, data, addr):
                outer.forwarded.append(data)
                s.transport.sendto(data[:2] + b"\x81\x80" + data[4:], addr)  # irgendeine Antwort

        outer = self
        self.up, _ = await loop.create_datagram_endpoint(Upstream, local_addr=("127.0.0.1", 0))
        up_port = self.up.get_extra_info("sockname")[1]
        self.helper = dns.DnsHelper("192.168.10.10", upstream=[("127.0.0.1", up_port)])
        self.port = await self.helper.start("127.0.0.1", 0)

    async def asyncTearDown(self):
        self.helper.stop()
        self.up.close()

    async def test_cloud_name_gets_our_address(self):
        reply = await self._ask(self.port, query("API.ReefFactory.com"))
        self.assertEqual(reply[:2], b"\x12\x34")
        self.assertEqual(struct.unpack(">H", reply[6:8])[0], 1)
        self.assertEqual(reply[-4:], socket.inet_aton("192.168.10.10"))
        self.assertEqual(self.forwarded, [])

    async def test_aaaa_gets_empty_answer(self):
        reply = await self._ask(self.port, query("api.reeffactory.com", qtype=28))
        self.assertEqual(struct.unpack(">H", reply[6:8])[0], 0)  # keine Antworten, aber kein Fehler
        self.assertEqual(reply[3] & 0x0F, 0)

    async def test_other_names_are_forwarded(self):
        packet = query("example.org", qid=0x4321)
        reply = await self._ask(self.port, packet)
        self.assertEqual(self.forwarded, [packet])
        self.assertEqual(reply[:2], b"\x43\x21")

    def test_garbage_is_ignored(self):
        self.assertIsNone(dns.parse_question(b"\x00" * 5))
        self.assertIsNone(dns.parse_question(b"\x00" * 12 + b"\xc0\x0c\x00\x01\x00\x01\x00"))

    def test_upstream_prefers_router_and_avoids_loops(self):
        route = ("Iface\tDestination\tGateway\tFlags\n"
                 "eth0\t00000000\t010AA8C0\t0003\neth0\t000AA8C0\t00000000\t0001\n")
        self.assertEqual(dns.default_gateway(route), "192.168.10.1")
        resolv = "nameserver 172.30.32.3\nnameserver 192.168.10.10\nnameserver 192.168.10.1\nnameserver 9.9.9.9\n"
        self.assertEqual(dns.system_resolvers("192.168.10.10", route, resolv),
                         [("192.168.10.1", 53), ("9.9.9.9", 53), ("1.1.1.1", 53)])

    async def test_busy_port_raises(self):
        with self.assertRaises(OSError):
            await dns.DnsHelper("192.168.10.10", upstream=[]).start("127.0.0.1", self.port)


if __name__ == "__main__":
    unittest.main()
