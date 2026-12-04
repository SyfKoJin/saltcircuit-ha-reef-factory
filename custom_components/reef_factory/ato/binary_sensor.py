"""Verbindungsstatus der Dosing Pump ATO."""
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .sensor import device_info

CONNECTION = BinarySensorEntityDescription(
    key="connected",
    name="Verbindung",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
)


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([AtoConnection(coordinator, CONNECTION)])


class AtoConnection(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, description):
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        self._attr_device_info = device_info(coordinator.serial, coordinator.device_name)

    @property
    def available(self) -> bool:
        return True  # "aus" ist hier eine gültige Aussage

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.get("connected"))
