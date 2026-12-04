"""Sensoren der Dosing Pump ATO (nur lesen)."""
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime, UnitOfVolume
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..const import DOMAIN
from . import protocol as pr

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
        name="Wasserstand",
        device_class=SensorDeviceClass.ENUM,
        options=sorted(set(pr.WATER_TEXT.values())),
    ),
    SensorEntityDescription(
        key="days_to_calib",
        name="Tage bis Kalibrierung",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="calib_date",
        name="Kalibrierdatum",
        device_class=SensorDeviceClass.DATE,
    ),
    SensorEntityDescription(
        key="calib_state",
        name="Kalibrierstatus",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    SensorEntityDescription(
        key="calib_coeff",
        name="Kalibrierfaktor",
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
        value = self.coordinator.data.get(self.entity_description.key)
        if self.entity_description.key == "water_level":
            return pr.WATER_TEXT.get(value)  # unbekannte Zahlen: Wert "unbekannt", Zahl steht im Attribut
        if self.entity_description.key == "calib_state" and value is not None:
            return pr.CALIB_STATE_TEXT.get(value, f"Zustand {value}")
        return value

    @property
    def extra_state_attributes(self):
        key = self.entity_description.key
        if key == "today_ml":
            return {"verlauf_30_tage": self.coordinator.data.get("history")}
        if key in ("water_level", "calib_state"):
            return {"rohwert": self.coordinator.data.get(key)}
        return None
