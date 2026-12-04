"""Menge für "Manuell dosieren" (wird nur im Eingabefeld gemerkt, nichts gesendet)."""
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import UnitOfVolume

from . import protocol as pr
from .control import AtoControl


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([AtoDoseAmount(coordinator, "dose_amount", "Dosiermenge manuell")])


class AtoDoseAmount(AtoControl, RestoreNumber):
    _attr_native_unit_of_measurement = UnitOfVolume.MILLILITERS
    _attr_native_min_value = pr.MIN_MANUAL_ML
    _attr_native_max_value = pr.MAX_MANUAL_ML
    _attr_native_step = 0.1
    _attr_mode = NumberMode.BOX

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_number_data()) is not None and last.native_value is not None:
            self.coordinator.dose_ml = float(last.native_value)

    @property
    def native_value(self) -> float:
        return self.coordinator.dose_ml

    async def async_set_native_value(self, value: float) -> None:
        self.coordinator.dose_ml = float(value)
        self.async_write_ha_state()
