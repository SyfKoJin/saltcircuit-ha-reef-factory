"""LED-Hintergrundbeleuchtung der Dosing Pump ATO."""
import datetime

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF
from homeassistant.helpers.restore_state import RestoreEntity

from . import protocol as pr
from .control import AtoControl


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([
        AtoPump(coordinator, "pump", "Pumpe"),
        AtoLighting(coordinator, "lighting", "LED-Hintergrundbeleuchtung"),
        AtoCloud(coordinator, "cloud_forward", "Cloud-Weiterleitung"),
    ])


class AtoPump(AtoControl, SwitchEntity):
    """Pumpe ein/aus wie "Turn on" und "Ausschalten" der App. Ausschalten gilt dauerhaft;
    eine Pause mit Wiedereinschalten startet der Knopf "Pause starten"."""

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.get("mode") is not None

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.get("mode") != pr.MODE_OFF

    @property
    def extra_state_attributes(self) -> dict:
        data = self.coordinator.data
        if data.get("mode") != pr.MODE_OFF:
            return {}
        since, minutes = data.get("off_since"), data.get("off_minutes")
        attrs = {"aus_seit": since.isoformat() if since else None, "pause_minuten": minutes or None}
        if since and minutes:
            attrs["pause_ende"] = (since + datetime.timedelta(minutes=minutes)).isoformat()
        return attrs

    async def async_turn_on(self, **kwargs) -> None:
        if not self.is_on:
            await self.coordinator.async_command("settings", pr.cmd_resume())

    async def async_turn_off(self, **kwargs) -> None:
        if self.is_on:
            await self.coordinator.async_command("settings", pr.cmd_off(0))


class AtoLighting(AtoControl, SwitchEntity):
    @property
    def available(self) -> bool:
        return super().available and "lighting" in self.coordinator.data

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.get("lighting"))

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_command("settings", pr.cmd_lighting(True))

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_command("settings", pr.cmd_lighting(False))


class AtoCloud(AtoControl, SwitchEntity, RestoreEntity):
    """Gibt die Verbindung der ATO an die Reef-Factory-Cloud weiter (an) oder beantwortet die ATO nur selbst (aus).
    Aus: die App sieht die ATO nicht mehr; Home Assistant steuert sie weiter. Nützlich zum Testen des Notbetriebs."""

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.cloud_forward

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_OFF:
            self.coordinator.set_cloud_forward(False)

    async def async_turn_on(self, **kwargs) -> None:
        self.coordinator.set_cloud_forward(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        self.coordinator.set_cloud_forward(False)
        self.async_write_ha_state()
