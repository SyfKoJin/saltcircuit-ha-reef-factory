"""Ereignis der Dosing Pump ATO: eine Nachfüllung wurde abgeschlossen."""
from homeassistant.components.event import EventEntity
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .sensor import device_info

REFILL = "refill"
MESSAGE = "message"


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([AtoRefillEvent(coordinator), AtoMessageEvent(coordinator)])


class AtoRefillEvent(CoordinatorEntity, EventEntity):
    """Löst nur bei einer neuen Nachfüllung aus, nicht beim Start oder nach einer neuen Verbindung."""

    _attr_has_entity_name = True
    _attr_name = "Nachfüllung"
    _attr_event_types = [REFILL]

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.serial}_refill_event"
        self._attr_device_info = device_info(coordinator.serial, coordinator.device_name)
        self._seen = coordinator.data.get("last_dose")

    @callback
    def _handle_coordinator_update(self) -> None:
        stamp = self.coordinator.data.get("last_dose")
        if stamp is not None and stamp != self._seen:
            self._seen = stamp
            self._trigger_event(REFILL, {"ml": self.coordinator.data.get("last_dose_ml")})
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        return True


class AtoMessageEvent(CoordinatorEntity, EventEntity):
    """Meldungen der ATO, die diese Integration noch nicht kennt (z. B. "Maximale Nachfüllzeit überschritten").

    Das Ereignis trägt `topic`, `subtopic` und `data` der Rohmeldung, damit sich daraus später ein eigener
    Sensor machen lässt.
    """

    _attr_has_entity_name = True
    _attr_name = "Meldung"
    _attr_event_types = [MESSAGE]

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.serial}_message_event"
        self._attr_device_info = device_info(coordinator.serial, coordinator.device_name)
        self._seen = coordinator.data.get("last_message_at")

    @callback
    def _handle_coordinator_update(self) -> None:
        stamp = self.coordinator.data.get("last_message_at")
        if stamp is not None and stamp != self._seen:
            self._seen = stamp
            self._trigger_event(MESSAGE, dict(self.coordinator.data.get("last_message") or {}))
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        return True
