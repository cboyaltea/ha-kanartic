"""Indoor fan speed, by the percent."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry
from .entity import KanarticEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([KanarticFanPercent(entry.runtime_data, "fan_percent")])


def _percent(data: dict) -> int | None:
    status = ((data.get("raw") or {}).get("c0") or "").split()
    value = int(status[3], 16) & 0x7F if len(status) > 3 else None
    return None if value is None or value > 100 else value  # 102 is automatic


class KanarticFanPercent(KanarticEntity, NumberEntity):
    _attr_native_min_value = 1
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    @property
    def native_value(self) -> int | None:
        return _percent(self.coordinator.data)

    async def async_set_native_value(self, value: float) -> None:
        wanted = round(value)
        await self.coordinator.async_command(f"fanp {wanted}", lambda d: _percent(d) == wanted)
