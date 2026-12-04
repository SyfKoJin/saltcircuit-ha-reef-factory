"""Betriebsart und Wartezeit der Dosing Pump ATO."""
from homeassistant.components.select import SelectEntity

from . import protocol as pr
from .control import AtoControl

AUTO = "Automatik"
UPPER = "Bis oberer Sensor"
MODES = {pr.MODE_AUTO: AUTO, pr.MODE_UPPER: UPPER}
DELAYS = {0: "Sofort", 10: "10 Minuten", 30: "30 Minuten", 60: "60 Minuten"}
REMINDERS = {7: "1 Woche", 14: "2 Wochen", 30: "1 Monat", 90: "3 Monate"}


def async_setup_entities(coordinator, async_add_entities):
    async_add_entities([
        AtoMode(coordinator, "mode", "Betriebsart"),
        AtoDelay(coordinator, "delay", "Wartezeit Automatik"),
        AtoCalibReminder(coordinator, "calib_reminder_days", "Kalibrier-Erinnerung"),
    ])


class AtoMode(AtoControl, SelectEntity):
    """Automatik (mit Wartezeit) oder Nachfüllen bis zum oberen Schwimmer. "Aus" zeigt die App an, wir schalten es nicht."""

    _attr_options = [AUTO, UPPER]

    @property
    def current_option(self) -> str | None:
        return MODES.get(self.coordinator.data.get("mode"))

    @property
    def extra_state_attributes(self) -> dict:
        return {"modus_rohwert": self.coordinator.data.get("mode")}

    async def async_select_option(self, option: str) -> None:
        if option == UPPER:
            payload = pr.cmd_mode_upper()
        else:
            delay = self.coordinator.data.get("delay")
            payload = pr.cmd_mode_auto(delay if delay in pr.DELAYS else 0)
        await self.coordinator.async_command("settings", payload)


class AtoDelay(AtoControl, SelectEntity):
    """Pause zwischen zwei Nachfüllungen; schaltet wie in der App auf Automatik."""

    _attr_options = list(DELAYS.values())

    @property
    def current_option(self) -> str | None:
        data = self.coordinator.data
        return DELAYS.get(data.get("delay")) if data.get("mode") == pr.MODE_AUTO else None

    async def async_select_option(self, option: str) -> None:
        delay = next(minutes for minutes, text in DELAYS.items() if text == option)
        await self.coordinator.async_command("settings", pr.cmd_mode_auto(delay))


class AtoCalibReminder(AtoControl, SelectEntity):
    """Nach wie vielen Tagen die App an die nächste Kalibrierung erinnert (wie in der App)."""

    _attr_options = list(REMINDERS.values())

    @property
    def current_option(self) -> str | None:
        return REMINDERS.get(self.coordinator.data.get("calib_reminder_days"))

    async def async_select_option(self, option: str) -> None:
        days = next(days for days, text in REMINDERS.items() if text == option)
        await self.coordinator.async_command("calibration", pr.cmd_calib_reminder(days))
