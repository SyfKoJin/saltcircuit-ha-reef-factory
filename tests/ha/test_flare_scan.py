"""Suche nach der Lampe im Heimnetz."""
import asyncio
from unittest.mock import patch

import aiohttp
from aiohttp import web
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.reef_factory.const import CONF_TYPE, DOMAIN, TYPE_FLARE
from custom_components.reef_factory.flare import protocol as pr
from custom_components.reef_factory.flare import scan
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.data_entry_flow import FlowResultType

FLOW = "custom_components.reef_factory.flare.scan.find_flares"


async def fake_lamp(aiohttp_server, serial):
    async def handler(request):
        ws = web.WebSocketResponse(protocols=(pr.WS_SUBPROTOCOL,))
        await ws.prepare(request)
        async for msg in ws:
            if msg.type is aiohttp.WSMsgType.BINARY:
                await ws.send_bytes(pr.build_frame("refresh", "config", serial.encode() + b"\x00fw 1.2.3", serial))
        return ws

    app = web.Application()
    app.router.add_get(pr.WS_PATH, handler)
    server = await aiohttp_server(app)
    return f"127.0.0.1:{server.port}"


async def test_probe_finds_only_lamps(hass, aiohttp_server, socket_enabled):
    session = aiohttp.ClientSession()
    try:
        lamp = await fake_lamp(aiohttp_server, "RFRFM000000000001")
        other = await fake_lamp(aiohttp_server, "RFDA000000000001")
        assert (await scan.probe(session, lamp))["serial"] == "RFRFM000000000001"
        assert await scan.probe(session, other) is None
        assert await scan.probe(session, "127.0.0.1:9") is None  # nichts erreichbar
        found = await scan.scan(session, [lamp, other, "127.0.0.1:9"])
        assert [f["host"] for f in found] == [lamp]
    finally:
        await session.close()


def test_scan_hosts():
    hosts = scan.scan_hosts([("192.168.10.10", 24), ("192.168.10.10", 16), ("127.0.0.1", 8), ("fe80::1", 64)])
    assert len(hosts) == 253 and "192.168.10.10" not in hosts and "192.168.10.1" in hosts
    assert len(scan.scan_hosts([("10.1.2.3", 8)])) == 253  # nie größer als ein /24


async def start_flare_flow(hass, found):
    """Menü -> Reef Flare; die Suche liefert `found`."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    with patch(FLOW, return_value=found):
        return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "flare"})


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_flow_shows_only_found_lamps(_run, hass):
    # nichts gefunden: Menü mit "Erneut suchen" und "Adresse selbst eintragen"
    none = await start_flare_flow(hass, [])
    assert none["type"] is FlowResultType.MENU and none["step_id"] == "flare_none"
    assert none["menu_options"] == ["flare", "flare_manual"]
    with patch(FLOW, return_value=[{"host": "192.0.2.10", "serial": "RFRFM000000000001"}]):
        pick = await hass.config_entries.flow.async_configure(none["flow_id"], {"next_step_id": "flare"})
    # auch ein einzelner Treffer wird angezeigt und bestätigt
    assert pick["step_id"] == "flare_pick"
    assert set(pick["data_schema"].schema) == {CONF_HOST, "name"}
    assert pick["data_schema"].schema[CONF_HOST].container == {"192.0.2.10": "RFRFM000000000001 (192.0.2.10)"}
    done = await hass.config_entries.flow.async_configure(pick["flow_id"], {CONF_HOST: "192.0.2.10"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"][CONF_HOST] == "192.0.2.10" and done["title"] == "Aquarium_Reef_Flare"
    assert done["result"].unique_id == "RFRFM000000000001"


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_flow_skips_known_and_lets_you_pick(_run, hass):
    MockConfigEntry(
        domain=DOMAIN, unique_id="RFRFM000000000001",
        data={CONF_TYPE: TYPE_FLARE, CONF_HOST: "192.0.2.10", "name": "Aquarium_Reef_Flare"},
    ).add_to_hass(hass)
    found = [{"host": f"192.0.2.{n}", "serial": f"RFRFS00000000010{n}"} for n in (11, 12)]
    found.append({"host": "192.0.2.10", "serial": "RFRFM000000000001"})  # schon eingerichtet
    pick = await start_flare_flow(hass, found)
    options = pick["data_schema"].schema[CONF_HOST].container
    assert set(options) == {"192.0.2.11", "192.0.2.12"}
    done = await hass.config_entries.flow.async_configure(
        pick["flow_id"], {CONF_HOST: "192.0.2.12", "name": "Aquarium_Lampe_2"}
    )
    assert done["title"] == "Aquarium_Lampe_2" and done["data"][CONF_HOST] == "192.0.2.12"


FOUND = {"host": "192.0.2.20", "serial": "RFRFM000000000009"}


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_background_discovery_offers_new_lamp(_run, hass):
    from custom_components.reef_factory import async_setup

    with patch(FLOW, return_value=[FOUND]):
        assert await async_setup(hass, {})
        await hass.async_block_till_done()
        await asyncio.sleep(0.2)  # die Entdeckung läuft als eigene Aufgabe
        await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["integration_discovery"]
    assert flows[0]["context"]["title_placeholders"] == {"serial": FOUND["serial"]}

    form = await hass.config_entries.flow.async_configure(flows[0]["flow_id"])
    assert form["step_id"] == "discovery_confirm"
    done = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["result"].unique_id == FOUND["serial"] and done["data"][CONF_HOST] == FOUND["host"]


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_discovery_skips_known_lamp_and_updates_address(_run, hass):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=FOUND["serial"],
        data={CONF_TYPE: TYPE_FLARE, CONF_HOST: "192.0.2.1", "name": "Aquarium_Reef_Flare"},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "integration_discovery"}, data=FOUND
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == FOUND["host"]


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_address_follows_serial(_run, hass):
    from custom_components.reef_factory.flare import coordinator as co

    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=FOUND["serial"],
        data={CONF_TYPE: TYPE_FLARE, CONF_HOST: "192.0.2.1", "name": "Aquarium_Reef_Flare"},
    )
    entry.add_to_hass(hass)
    coordinator = co.FlareCoordinator(hass, entry, "192.0.2.1", FOUND["serial"], "Aquarium_Reef_Flare")
    with patch("custom_components.reef_factory.flare.scan.locate", return_value="192.0.2.77"):
        await coordinator._relocate()
        assert coordinator.host == "192.0.2.77" and entry.data[CONF_HOST] == "192.0.2.77"
        # zweite Suche sofort danach wird übersprungen (Pause)
    with patch("custom_components.reef_factory.flare.scan.locate", return_value="192.0.2.88") as locate:
        await coordinator._relocate()
        locate.assert_not_called()
    assert coordinator.host == "192.0.2.77"


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_manual_address_only_after_empty_search(_run, hass):
    menu = await start_flare_flow(hass, [])
    form = await hass.config_entries.flow.async_configure(menu["flow_id"], {"next_step_id": "flare_manual"})
    assert form["step_id"] == "flare_manual"
    probe = "custom_components.reef_factory.flare.scan.probe"
    with patch(probe, return_value=None):  # unter der Adresse antwortet keine Lampe
        bad = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_HOST: "192.0.2.50"})
    assert bad["errors"] == {"base": "cannot_connect"}
    with patch(probe, return_value={"host": "192.0.2.50", "serial": "RFRFL000000000007"}):
        done = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_HOST: "192.0.2.50"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["result"].unique_id == "RFRFL000000000007" and done["data"][CONF_HOST] == "192.0.2.50"

    # mit Treffer gibt es keinen Menüpunkt für die manuelle Eingabe
    pick = await start_flare_flow(hass, [{"host": "192.0.2.51", "serial": "RFRFS000000000008"}])
    assert pick["step_id"] == "flare_pick" and "host" in [str(k) for k in pick["data_schema"].schema]
