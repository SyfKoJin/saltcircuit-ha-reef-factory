"""Read-only sensors."""
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import protocol as pr
from ..const import DOMAIN

SENSORS = (
    SensorEntityDescription(
        key="temperature",
        name="Gehäusetemperatur",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="mode",
        name="Modus",
        device_class=SensorDeviceClass.ENUM,
        options=["program", "manual", "off"],
    ),
    SensorEntityDescription(key="program", name="Programm"),
    SensorEntityDescription(
        key="intensity",
        name="Intensität",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


def async_setup_entities(coordinator, async_add_entities):
    entities = [FlareSensor(coordinator, d) for d in SENSORS]
    entities += [
        FlareChannelSensor(
            coordinator,
            SensorEntityDescription(
                key=f"channel_{key}",
                name=f"Kanal {name}",
                native_unit_of_measurement=PERCENTAGE,
                state_class=SensorStateClass.MEASUREMENT,
            ),
            index,
        )
        for index, (key, name) in enumerate(pr.CHANNELS)
    ]
    async_add_entities(entities)


class FlareSensor(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, description):
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.serial}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.serial)},
            name=coordinator.device_name,
            manufacturer="Reef Factory",
            model="Reef Flare",
            serial_number=coordinator.serial,
            configuration_url=f"http://{coordinator.host}",
        )

    @property
    def native_value(self):
        return self.coordinator.data.get(self.entity_description.key)

    @property
    def extra_state_attributes(self):
        if self.entity_description.key != "program":
            return None
        data = self.coordinator.data
        return {"channels": data.get("channels"), "points": data.get("points")}


class FlareChannelSensor(FlareSensor):
    """Calculated current output of one colour channel (not measured)."""

    def __init__(self, coordinator, description, index):
        super().__init__(coordinator, description)
        self._index = index

    @property
    def native_value(self):
        now = dt_util.now()
        minute = now.hour * 60 + now.minute + now.second / 60
        output = pr.channel_output(self.coordinator.data, minute)
        return None if output is None else output[self._index]
