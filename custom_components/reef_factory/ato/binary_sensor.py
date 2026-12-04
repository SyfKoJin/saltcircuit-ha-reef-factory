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


CONTAINER_LOW = BinarySensorEntityDescription(
    key="container_low",
    name="Behälter fast leer",
    device_class=BinarySensorDeviceClass.PROBLEM,
    # Der Zähler stimmt nur, wenn er in der Reef-Factory-App gepflegt wird: standardmäßig aus
    entity_registry_enabled_default=False,
)
LOW_PERCENT = 10

CALIBRATION_DUE = BinarySensorEntityDescription(
    key="calibration_due",
    name="Kalibrierung fällig",
    device_class=BinarySensorDeviceClass.PROBLEM,
)


HIGH_WATER = BinarySensorEntityDescription(
    key="high_water",
    name="Wasserstand hoch",
    device_class=BinarySensorDeviceClass.PROBLEM,
)


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([
        AtoConnection(coordinator, CONNECTION),
        AtoContainerLow(coordinator, CONTAINER_LOW),
        AtoCalibrationDue(coordinator, CALIBRATION_DUE),
        AtoHighWater(coordinator, HIGH_WATER),
    ])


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


class AtoContainerLow(AtoConnection):
    """Zählerstand des Behälters unter 10 %."""

    @property
    def available(self) -> bool:
        return self.coordinator.data.get("fill_percent") is not None

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["fill_percent"] < LOW_PERCENT


class AtoCalibrationDue(AtoConnection):
    """Die App zeigt "Kalibrierung erforderlich": nie kalibriert oder die Erinnerungsfrist ist abgelaufen."""

    @property
    def available(self) -> bool:
        return "days_to_calib" in self.coordinator.data

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data
        return data.get("calib_date") is None or data["days_to_calib"] <= 0


class AtoHighWater(AtoConnection):
    """Die App meldet "Hoher Wasserstand entdeckt. Beide Level-Sensoren sind unter dem Wasserstand"."""

    @property
    def available(self) -> bool:
        return self.coordinator.data.get("water_level") is not None

    @property
    def is_on(self) -> bool:
        return self.coordinator.data["water_level"] > 0
