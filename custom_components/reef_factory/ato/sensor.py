"""Sensoren der Dosing Pump ATO (nur lesen)."""
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfVolume
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..const import DOMAIN

SENSORS = (
    SensorEntityDescription(
        key="today_ml",
        name="Heute nachgefüllt",
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=0,
    ),
    SensorEntityDescription(
        key="remaining_ml",
        name="Restmenge laut Zähler",
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    SensorEntityDescription(
        key="fill_percent",
        name="Füllstand laut Zähler",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
    ),
    SensorEntityDescription(
        key="last_dose_ml",
        name="Letzte Nachfüllmenge",
        device_class=SensorDeviceClass.VOLUME,
        native_unit_of_measurement=UnitOfVolume.MILLILITERS,
        suggested_display_precision=1,
    ),
    SensorEntityDescription(
        key="last_dose",
        name="Letzte Nachfüllung",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="last_report",
        name="Letzte Meldung",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="water_level",
        name="Wasserstandsmeldung",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities(AtoSensor(coordinator, description) for description in SENSORS)


def device_info(serial: str, name: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, serial)},
        name=name,
        manufacturer="Reef Factory",
        model="Dosing Pump ATO",
        serial_number=serial,
    )


class AtoSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, description):
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        self._attr_device_info = device_info(coordinator.serial, coordinator.device_name)

    @property
    def native_value(self):
        return self.coordinator.data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self):
        if self.entity_description.key == "today_ml":
            return {"verlauf_30_tage": self.coordinator.data.get("history")}
        return None
