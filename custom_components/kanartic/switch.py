"""On/off settings, for the units that say they have them, and Follow Me."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import protocol
from .coordinator import KanarticConfigEntry, KanarticCoordinator
from .entity import KanarticEntity

# number -> (name, value for on, value for off)
SWITCHES = {
    protocol.BREEZELESS: ("breezeless", 1, 0),
    protocol.BREEZE_AWAY: ("breeze_away", 2, 1),
    protocol.JET_COOL: ("jet_cool", 1, 0),
    protocol.OUTDOOR_SILENT: ("outdoor_silent", 3, 0),
    protocol.IECO: ("ieco", 1, 0),
    protocol.SOUND: ("sound", 1, 0),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    has = coordinator.capabilities
    numbers = [number for number in SWITCHES if any(has.get(number, b""))]
    if any(has.get(protocol.BREEZE_CONTROL, b"")):  # one setting then covers both
        numbers = [n for n in numbers if n not in (protocol.BREEZELESS, protocol.BREEZE_AWAY)]
    switches: list[SwitchEntity] = [KanarticSwitch(coordinator, number) for number in numbers]
    switches.append(KanarticFollowMe(coordinator, "follow_me"))
    if any(has.get(protocol.ION, b"")):
        switches.append(KanarticIon(coordinator, "ion"))
    async_add_entities(switches)


class KanarticSwitch(KanarticEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: KanarticCoordinator, number: int) -> None:
        key, self._on, self._off = SWITCHES[number]
        super().__init__(coordinator, key)
        self._number = number
        coordinator.watched.add(number)

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.properties.get(self._number)
        if not value:
            return None
        if self._number == protocol.IECO:
            return len(value) > 1 and bool(value[1])
        return value[0] == self._on

    async def _async_write(self, on: bool) -> None:
        raw = bytes([self._on if on else self._off])
        if self._number == protocol.IECO:
            end = (self.coordinator.capabilities[self._number] + b"\0")[1]
            kind = 8 if end == 8 else 3 if end in (1, 2, 3) else 1
            raw = bytes([0, kind, on]) + bytes(10)
        await self.coordinator.async_write_property(self._number, raw)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_write(False)


class KanarticFollowMe(KanarticEntity, SwitchEntity):
    """Whether the unit is to regulate on a temperature measured elsewhere.

    It stays on while the unit is off or the chosen sensor silent; "regulating" tells
    whether the unit is really on that temperature now.
    """

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.room_sensor_on or self._regulating

    @property
    def _regulating(self) -> bool | None:
        status = self.coordinator.status()
        return bool(status[8] & protocol.FOLLOW_ME_BIT) if len(status) > 8 else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "room_sensor": self.coordinator.room_sensor,
            "regulating": self._regulating,
            "sent_temperature": self.coordinator.sent_temperature,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_use_room_sensor()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_follow_me(None)


class KanarticIon(KanarticEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool | None:
        status = self.coordinator.status()
        return bool(status[9] & protocol.ION_BIT) if len(status) > 9 else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_ion(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_ion(False)
