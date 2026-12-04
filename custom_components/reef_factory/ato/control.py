"""Gemeinsame Grundlage der Bedienelemente der Dosing Pump ATO."""
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .sensor import device_info


class AtoControl(CoordinatorEntity):
    """Bedienelement: nur nutzbar, solange die ATO verbunden ist."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, key: str, name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.serial}_{key}"
        self._attr_name = name
        self._attr_device_info = device_info(coordinator.serial, coordinator.device_name)

    @property
    def available(self) -> bool:
        return super().available and bool(self.coordinator.data.get("connected"))
