"""The unit's display can only be toggled; its state is not reported."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
    async_add_entities([KanarticDisplayButton(entry.runtime_data, "toggle_display")])


class KanarticDisplayButton(KanarticEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.coordinator.async_command("led")
