"""Die ATO-Integration in einem echten Home Assistant, mit simulierter Cloud und simulierter ATO.

Ausführen (braucht pytest-homeassistant-custom-component): `pytest` im Hauptordner.
"""
import asyncio
import os
import socket
import ssl

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.reef_factory.ato import coordinator as coordinator_module
from custom_components.reef_factory.ato import discovery as discovery_module
from custom_components.reef_factory.ato import relay as rl
from custom_components.reef_factory.const import CONF_SERIAL, CONF_TYPE, DOMAIN, TYPE_ATO
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

SERIAL = "RFDA010000000000"
REPORT = (b'{"waterLevel":0,"todayDosed":42268139,"container":{"status":1,"capacity":160000000,'
          b'"value":60998},"history":[{"d":"2026-12-01","v":42268139},{"d":"2026-11-30","v":31395438}]}\x00')
DOSE = b'{"value": 123456}\x00'
REQUEST = b"GET /hardware32 HTTP/1.1\r\nHost: api.reeffactory.com\r\n\r\n"
RESPONSE = b"HTTP/1.1 101 Switching Protocols\r\n\r\n"


def ws(payload: bytes) -> bytes:
    mask = os.urandom(4)
    head = bytes([0x82, 0x80 | 126]) + len(payload).to_bytes(2, "big")
    return head + mask + bytes(c ^ mask[i & 3] for i, c in enumerate(payload))


def message(topic: str, sub: str, data: bytes, serial: str = SERIAL) -> bytes:
    return b"\x00".join((serial.encode(), topic.encode(), sub.encode(), b"", data))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
async def simulation(socket_enabled, tmp_path):
    """Falsche Cloud und ein Vermittler, der nur auf einem freien Testport lauscht."""
    cert, key = rl.ensure_certificate(str(tmp_path))
    server_ctx = rl.server_context(cert, key)

    async def cloud(reader, writer):
        await reader.readexactly(len(REQUEST))
        writer.write(RESPONSE)
        await writer.drain()
        try:
            await reader.read()
        except ConnectionError:
            pass  # der Vermittler hat die Verbindung beendet
        finally:
            writer.close()

    cloud_server = await asyncio.start_server(cloud, "127.0.0.1", 0, ssl=server_ctx)
    cloud_port = cloud_server.sockets[0].getsockname()[1]
    device_port = free_port()

    class TestRelay(rl.AtoRelay):
        def __init__(self, server, upstream, on_message, on_state, **kwargs):
            super().__init__(server, ssl.create_default_context(cafile=cert), on_message, on_state,
                             upstream_ip="127.0.0.1", upstream_ports={444: cloud_port}, **kwargs)

        async def start(self, host="127.0.0.1", ports=None):
            return await super().start(host, {444: device_port})

    original = coordinator_module.AtoRelay
    original_discovery = discovery_module.AtoRelay
    coordinator_module.AtoRelay = TestRelay
    discovery_module.AtoRelay = TestRelay
    device_ctx = ssl.create_default_context()  # die ATO prüft das Zertifikat nicht
    device_ctx.check_hostname = False
    device_ctx.verify_mode = ssl.CERT_NONE
    yield {"port": device_port, "client_ctx": device_ctx}
    coordinator_module.AtoRelay = original
    discovery_module.AtoRelay = original_discovery
    cloud_server.close()


async def connect_device(sim):
    reader, writer = await asyncio.open_connection(
        "127.0.0.1", sim["port"], ssl=sim["client_ctx"], server_hostname=rl.CLOUD_HOST)
    writer.write(REQUEST)
    await reader.readexactly(len(RESPONSE))
    return reader, writer


async def settle(hass):
    await asyncio.sleep(0.3)
    await hass.async_block_till_done()


async def test_setup_values_and_unload(hass, simulation):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL}, unique_id=SERIAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # vor der ersten Meldung: nicht verbunden, Werte nicht verfügbar
    assert hass.states.get("binary_sensor.aquarium_ato_verbindung").state == "off"
    assert hass.states.get("sensor.aquarium_ato_heute_nachgefullt").state == "unavailable"

    reader, writer = await connect_device(simulation)
    await settle(hass)
    assert hass.states.get("binary_sensor.aquarium_ato_verbindung").state == "on"

    writer.write(ws(message("geConnect", "login", b'{"token":"SECRETTOKEN"}\x00')))
    writer.write(ws(message("dpReport", "all", REPORT)))
    writer.write(ws(message("dpLog", "dose", DOSE)))
    await writer.drain()
    await settle(hass)

    today = hass.states.get("sensor.aquarium_ato_heute_nachgefullt")
    assert today.state == "4226.81"
    assert today.attributes["unit_of_measurement"] == "mL"
    assert today.attributes["verlauf_30_tage"][1] == {"date": "2026-11-30", "ml": 3139.54}
    assert hass.states.get("sensor.aquarium_ato_restmenge_laut_zahler").state == "6.1"
    assert hass.states.get("sensor.aquarium_ato_fullstand_laut_zahler").state == "0.04"
    assert hass.states.get("sensor.aquarium_ato_letzte_nachfullmenge").state == "12.35"
    assert hass.states.get("sensor.aquarium_ato_wasserstandsmeldung").state == "0"
    for name in ("letzte_nachfullung", "letzte_meldung"):
        assert hass.states.get(f"sensor.aquarium_ato_{name}").state not in ("unknown", "unavailable")
    assert "SECRETTOKEN" not in repr([state.attributes for state in hass.states.async_all()])

    writer.close()
    await settle(hass)
    assert hass.states.get("binary_sensor.aquarium_ato_verbindung").state == "off"
    # die letzten Werte bleiben stehen
    assert hass.states.get("sensor.aquarium_ato_heute_nachgefullt").state == "4226.81"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", simulation["port"])


async def test_other_device_is_ignored(hass, simulation):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL}, unique_id=SERIAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    reader, writer = await connect_device(simulation)
    writer.write(ws(message("dpReport", "all", REPORT, serial="RFDA999999999999")))
    await writer.drain()
    await settle(hass)
    assert hass.states.get("sensor.aquarium_ato_heute_nachgefullt").state == "unavailable" \
        or hass.states.get("sensor.aquarium_ato_heute_nachgefullt").state == "unknown"
    writer.close()
    await settle(hass)


async def test_busy_port_retries_later(hass, socket_enabled):
    class Busy(rl.AtoRelay):
        def __init__(self, *args):
            super().__init__(*args)

        async def start(self, host="127.0.0.1", ports=None):
            raise OSError(98, "address already in use")

    original = coordinator_module.AtoRelay
    coordinator_module.AtoRelay = Busy
    try:
        entry = MockConfigEntry(domain=DOMAIN, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL}, unique_id=SERIAL)
        entry.add_to_hass(hass)
        assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state.name == "SETUP_RETRY"
    finally:
        coordinator_module.AtoRelay = original


async def start_ato_flow(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "ato"})


async def test_flow_finds_ato_by_its_traffic(hass, simulation):
    progress = await start_ato_flow(hass)
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    await asyncio.sleep(0.3)  # der Vermittler lauscht jetzt (kein block_till_done: die Suche läuft noch)
    # die ATO verbindet sich (Seriennummer steht in jeder Nachricht, hier die Anmeldung)
    reader, writer = await connect_device(simulation)
    writer.write(ws(message("geConnect", "login", b'{"token":"SECRETTOKEN"}\x00')))
    await writer.drain()
    await asyncio.sleep(0.3)
    form = await hass.config_entries.flow.async_configure(progress["flow_id"])
    assert form["type"] is FlowResultType.FORM and form["step_id"] == "ato_confirm"
    assert form["description_placeholders"] == {"serial": SERIAL}
    done = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"] == {CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL, "name": "Aquarium_ATO"}
    assert "SECRETTOKEN" not in repr(done)
    writer.close()
    await hass.async_block_till_done()


async def test_flow_ignores_other_devices(hass, simulation):
    progress = await start_ato_flow(hass)
    await asyncio.sleep(0.3)
    reader, writer = await connect_device(simulation)
    writer.write(ws(message("geConnect", "login", b"{}\x00", serial="XYZ123")))  # keine ATO
    await writer.drain()
    await asyncio.sleep(0.3)
    again = await hass.config_entries.flow.async_configure(progress["flow_id"])
    assert again["type"] is FlowResultType.SHOW_PROGRESS
    hass.config_entries.flow.async_abort(progress["flow_id"])  # beendet die Suche
    writer.close()
    await hass.async_block_till_done()


@pytest.mark.parametrize("found", [None])
async def test_flow_manual_serial_only_when_none_found(hass, found):
    with patch.object(discovery_module, "wait_for_serial", AsyncMock(return_value=found)):
        progress = await start_ato_flow(hass)
        await hass.async_block_till_done()
        menu = await hass.config_entries.flow.async_configure(progress["flow_id"])
    assert menu["type"] is FlowResultType.MENU and menu["step_id"] == "ato_none"
    assert menu["menu_options"] == ["ato", "ato_manual"]
    form = await hass.config_entries.flow.async_configure(menu["flow_id"], {"next_step_id": "ato_manual"})
    bad = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_SERIAL: "RFRFS123"})
    assert bad["errors"] == {"base": "invalid_serial"}
    ok = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_SERIAL: " rfda000000000001 "})
    assert ok["type"] is FlowResultType.CREATE_ENTRY and ok["data"][CONF_SERIAL] == "RFDA000000000001"
    # eine zweite ATO ist nicht möglich
    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    second = await hass.config_entries.flow.async_configure(again["flow_id"], {"next_step_id": "ato"})
    assert second["type"] is FlowResultType.ABORT and second["reason"] == "single_ato"


async def test_flow_port_busy(hass):
    with patch.object(discovery_module, "wait_for_serial", AsyncMock(side_effect=OSError(98, "in use"))):
        progress = await start_ato_flow(hass)
        await hass.async_block_till_done()
    # der Dialog wurde automatisch beendet, es bleibt kein offener Vorgang
    assert hass.config_entries.flow.async_progress() == []
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_busy_dns_port_creates_repair_issue(hass, simulation):
    from homeassistant.helpers import issue_registry as ir

    from custom_components.reef_factory.ato import dns

    async def busy(self, host="0.0.0.0", port=53):
        raise OSError(98, "address in use")

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL}, unique_id=SERIAL)
    entry.add_to_hass(hass)
    with patch.object(dns.DnsHelper, "start", busy):
        assert await hass.config_entries.async_setup(entry.entry_id)  # alles andere läuft weiter
        await hass.async_block_till_done()
        issue = ir.async_get(hass).async_get_issue(DOMAIN, "dns_port_busy")
        assert issue is not None and issue.translation_placeholders["address"]
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "dns_port_busy") is None


async def test_dns_helper_runs_with_entry(hass, simulation):
    from homeassistant.helpers import issue_registry as ir

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL}, unique_id=SERIAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.dns is not None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "dns_port_busy") is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_refill_event_and_container_low(hass, simulation):
    from homeassistant.helpers import entity_registry as er

    entry = MockConfigEntry(domain=DOMAIN, data={CONF_TYPE: TYPE_ATO, CONF_SERIAL: SERIAL}, unique_id=SERIAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    event_id = registry.async_get_entity_id("event", DOMAIN, f"{SERIAL}_refill_event")
    low_id = registry.async_get_entity_id("binary_sensor", DOMAIN, f"{SERIAL}_container_low")
    assert event_id and low_id
    assert registry.async_get(low_id).disabled_by is not None  # standardmäßig aus (Zähler nicht verlässlich)
    registry.async_update_entity(low_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    reader, writer = await connect_device(simulation)
    await settle(hass)
    # ein Bericht allein löst kein Ereignis aus, auch nicht beim ersten Mal
    writer.write(ws(message("dpReport", "all", REPORT)))
    await writer.drain()
    await settle(hass)
    assert hass.states.get(event_id).state == "unknown"
    assert hass.states.get(low_id).state == "on"  # 0,04 % laut Zähler

    writer.write(ws(message("dpLog", "dose", DOSE)))
    await writer.drain()
    await settle(hass)
    state = hass.states.get(event_id)
    assert state.attributes["event_type"] == "refill" and state.attributes["ml"] == 12.35

    writer.close()
    await settle(hass)
    assert hass.states.get(event_id).state == state.state  # Trennen löst nichts aus
