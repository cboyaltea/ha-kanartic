"""Fault reported by the heat pump."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry
from .entity import KanarticEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([KanarticFault(entry.runtime_data, "fault")])


class KanarticFault(KanarticEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        data = self.coordinator.data
        return data["err"] > 0 or bool(data.get("errf"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"error_code": self.coordinator.data["err"]}
