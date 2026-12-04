"""LED-Hintergrundbeleuchtung der Dosing Pump ATO."""
from homeassistant.components.switch import SwitchEntity

from . import protocol as pr
from .control import AtoControl


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([AtoLighting(coordinator, "lighting", "LED-Hintergrundbeleuchtung")])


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
