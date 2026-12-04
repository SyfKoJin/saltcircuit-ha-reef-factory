"""Sensor-Plattform: verteilt je nach Gerätetyp auf die Lampe oder die ATO."""
from .ato.sensor import async_setup_entities as setup_ato
from .const import CONF_TYPE, TYPE_ATO
from .flare.sensor import async_setup_entities as setup_flare


async def async_setup_entry(hass, entry, async_add_entities):
    setup = setup_ato if entry.data[CONF_TYPE] == TYPE_ATO else setup_flare
    setup(entry.runtime_data, async_add_entities)
