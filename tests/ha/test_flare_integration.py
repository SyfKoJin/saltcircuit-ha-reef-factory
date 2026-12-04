"""Lampe in der gemeinsamen Integration: Entity-IDs bleiben wie in der alten Integration."""
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.reef_factory.const import CONF_TYPE, DOMAIN, TYPE_FLARE
from homeassistant.const import CONF_HOST, CONF_NAME

SERIAL = "RFRFS000000000001"


async def test_flare_entities_keep_their_ids(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_TYPE: TYPE_FLARE, CONF_HOST: "192.0.2.10", CONF_NAME: "Aquarium_Reef_Flare"},
        unique_id=SERIAL,
    )
    entry.add_to_hass(hass)
    # kein echtes Netzwerk: die Abfrageschleife der Lampe wird übersprungen
    with patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run"):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    ids = {state.entity_id for state in hass.states.async_all("sensor")}
    expected = {
        "sensor.aquarium_reef_flare_gehausetemperatur",
        "sensor.aquarium_reef_flare_modus",
        "sensor.aquarium_reef_flare_programm",
        "sensor.aquarium_reef_flare_intensitat",
        "sensor.aquarium_reef_flare_kanal_uv",
        "sensor.aquarium_reef_flare_kanal_weiss",
    }
    assert expected <= ids
    assert len(ids) == 11
    assert await hass.config_entries.async_unload(entry.entry_id)


@patch("custom_components.reef_factory.flare.coordinator.FlareCoordinator.async_run")
async def test_flare_flow_rejects_wrong_device(_run, hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    form = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "flare"})
    with patch(
        "custom_components.reef_factory.config_flow.ReefFactoryFlow._flare_serial",
        return_value="RFDA000000000001",
    ):
        bad = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_HOST: "192.0.2.10"})
    assert bad["errors"] == {"base": "unsupported"}
    with patch(
        "custom_components.reef_factory.config_flow.ReefFactoryFlow._flare_serial",
        return_value=SERIAL,
    ):
        ok = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_HOST: "192.0.2.10"})
    assert ok["data"][CONF_TYPE] == TYPE_FLARE
    assert ok["title"] == "Aquarium_Reef_Flare"
