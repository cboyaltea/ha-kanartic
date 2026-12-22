"""Fault reported by the heat pump."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry
from .entity import KanarticEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        [
            KanarticFault(entry.runtime_data, "fault"),
            *(KanarticFlag(entry.runtime_data, key) for key in FLAGS),
        ]
    )


class KanarticFault(KanarticEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data
        return data["err"] > 0 or bool(data.get("errf"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"error_code": self.coordinator.data["err"]}


# name -> (register, place in the dongle's dump, bit), as msmart-ng reads them
FLAGS = {
    "defrost": ("45", 6, 0xFF),
    "condensate_pump": ("42", 4, 0x10),
    "filter_alert": ("c0", 13, 0x20),
}


class KanarticFlag(KanarticEntity, BinarySensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        name, place, bit = FLAGS[self.translation_key]
        register = ((self.coordinator.data.get("raw") or {}).get(name) or "").split()
        return bool(int(register[place], 16) & bit) if len(register) > place else None
