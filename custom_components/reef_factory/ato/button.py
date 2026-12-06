"""Manuell dosieren: fördert die eingestellte Menge (wie "Manuell" in der Smart-Reef-App)."""
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import ServiceValidationError

from . import protocol as pr
from .control import AtoControl


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([
        AtoDoseButton(coordinator, "dose_now", "Manuell dosieren"),
        AtoPauseButton(coordinator, "pause_start", "Pause starten"),
    ])


class AtoDoseButton(AtoControl, ButtonEntity):
    async def async_press(self) -> None:
        try:
            payload = pr.cmd_manual_dose(self.coordinator.dose_ml)
        except ValueError as err:
            raise ServiceValidationError(
                f"Menge außerhalb von {pr.MIN_MANUAL_ML} bis {pr.MAX_MANUAL_ML} ml") from err
        await self.coordinator.async_command("manual", payload)


class AtoPauseButton(AtoControl, ButtonEntity):
    """Pumpe für die Dauer von "Pausendauer" ausschalten; danach schaltet die ATO sich selbst wieder ein."""

    async def async_press(self) -> None:
        await self.coordinator.async_command("settings", pr.cmd_off(self.coordinator.pause_min))
