"""The unit's display can only be toggled; its state is not reported."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry
from .entity import KanarticEntity
from .protocol import SELF_CLEAN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    buttons: list[ButtonEntity] = [KanarticDisplayButton(coordinator, "toggle_display")]
    if any(coordinator.capabilities.get(SELF_CLEAN, b"")):
        buttons.append(KanarticCleanButton(coordinator, "self_clean"))
    async_add_entities(buttons)


class KanarticDisplayButton(KanarticEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.coordinator.async_command("led")


class KanarticCleanButton(KanarticEntity, ButtonEntity):
    """Start cleaning the indoor coil; the unit stops heating or cooling meanwhile."""

    _attr_entity_category = EntityCategory.CONFIG

    async def async_press(self) -> None:
        await self.coordinator.async_command("clean on")
