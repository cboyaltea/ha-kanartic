"""The thermostat."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry
from .entity import KanarticEntity

# Home Assistant value -> (command word, value shown by the dongle)
MODES = {
    HVACMode.HEAT: ("heat", "HEAT"),
    HVACMode.COOL: ("cool", "COOL"),
    HVACMode.HEAT_COOL: ("auto", "AUTO"),
    HVACMode.DRY: ("dry", "DRY"),
    HVACMode.FAN_ONLY: ("fan", "FAN"),
}
FANS = {
    "auto": ("auto", "AUTO"),
    "silent": ("silent", "SILENT"),
    "low": ("low", "LOW"),
    "medium": ("med", "MED"),
    "high": ("high", "HIGH"),
    "turbo": ("turbo", "TURBO"),
}
SWINGS = {
    "off": ("off", "OFF"),
    "vertical": ("vert", "VERT"),
    "horizontal": ("horiz", "HORIZ"),
    "both": ("both", "BOTH"),
}
PRESETS = {
    "none": ("none", "NONE"),
    "boost": ("boost", "TURBO"),
    "sleep": ("sleep", "SLEEP"),
    "eco": ("eco", "ECO"),
    "frost": ("gel", "GEL"),
}


def _from_dongle(table: dict[Any, tuple[str, str]], shown: str | None) -> Any:
    return next((key for key, (_, value) in table.items() if value == shown), None)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([KanarticClimate(entry.runtime_data, "thermostat")])


class KanarticClimate(KanarticEntity, ClimateEntity):
    _attr_name = None
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1
    _attr_min_temp = 16
    _attr_max_temp = 30
    _attr_hvac_modes = [HVACMode.OFF, *MODES]
    _attr_fan_modes = list(FANS)
    _attr_swing_modes = list(SWINGS)
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    @property
    def hvac_mode(self) -> HVACMode | None:
        data = self.coordinator.data
        return _from_dongle(MODES, data["mode"]) if data["power"] else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        data = self.coordinator.data
        mode = self.hvac_mode
        if mode is HVACMode.OFF:
            return HVACAction.OFF
        if mode is HVACMode.FAN_ONLY:
            return HVACAction.FAN
        if data.get("fr") is None:
            return None
        if data["fr"] == 0:
            return HVACAction.IDLE
        if mode is HVACMode.HEAT_COOL:
            coil, room = data.get("t2"), data.get("t1")
            if coil is None or room is None:
                return None
            return HVACAction.HEATING if coil > room else HVACAction.COOLING
        return {
            HVACMode.HEAT: HVACAction.HEATING,
            HVACMode.COOL: HVACAction.COOLING,
            HVACMode.DRY: HVACAction.DRYING,
        }.get(mode)

    @property
    def native_current_temperature(self) -> float | None:
        return self.coordinator.data.get("t1")

    @property
    def native_target_temperature(self) -> float | None:
        return self.coordinator.data["cons"]

    @property
    def fan_mode(self) -> str | None:
        return _from_dongle(FANS, self.coordinator.data.get("fan"))

    @property
    def swing_mode(self) -> str | None:
        return _from_dongle(SWINGS, self.coordinator.data.get("swing"))

    @property
    def preset_mode(self) -> str | None:
        return _from_dongle(PRESETS, self.coordinator.data.get("preset"))

    @property
    def preset_modes(self) -> list[str]:
        """Eco and frost protection would force cooling and heating: only offer them there."""
        modes = ["none", "boost", "sleep"]
        if self.hvac_mode is HVACMode.COOL:
            modes.append("eco")
        if self.hvac_mode is HVACMode.HEAT:
            modes.append("frost")
        return modes

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode is HVACMode.OFF:
            await self.coordinator.async_command("off", lambda d: not d["power"])
            return
        word, shown = MODES[hvac_mode]
        await self.coordinator.async_command(
            f"mode {word}", lambda d: bool(d["power"]) and d["mode"] == shown
        )

    async def async_turn_on(self) -> None:
        await self.coordinator.async_command("on", lambda d: bool(d["power"]))

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (mode := kwargs.get(ATTR_HVAC_MODE)) and mode != self.hvac_mode:
            await self.async_set_hvac_mode(HVACMode(mode))
        if (wanted := kwargs.get(ATTR_TEMPERATURE)) is not None:
            value = round(wanted)
            await self.coordinator.async_command(
                f"temp {value}", lambda d: abs(d["cons"] - value) < 0.5
            )

    async def _async_choose(self, table: dict, command: str, field: str, choice: str) -> None:
        word, shown = table[choice]
        await self.coordinator.async_command(
            f"{command} {word}", lambda d: d.get(field) == shown
        )

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        await self._async_choose(FANS, "fan", "fan", fan_mode)

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        await self._async_choose(SWINGS, "swing", "swing", swing_mode)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self._async_choose(PRESETS, "preset", "preset", preset_mode)
