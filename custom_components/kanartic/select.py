"""Settings with several positions, for the units that say they have them."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import protocol, room_sensors
from .coordinator import KanarticConfigEntry, KanarticCoordinator
from .entity import KanarticEntity

ANGLES = {"off": 0, "1": 1, "2": 25, "3": 50, "4": 75, "5": 100}
SELECTS = {
    protocol.SWING_VERTICAL: ("vertical_louver", ANGLES),
    protocol.SWING_HORIZONTAL: ("horizontal_louver", ANGLES),
    protocol.BREEZE_CONTROL: ("breeze", {"off": 1, "away": 2, "mild": 3, "breezeless": 4}),
    protocol.BREEZE_DIRECTION: ("breeze_direction", {"off": 0, "up": 2, "down": 3}),
    protocol.CASCADE: ("cascade", {"off": 0, "up": 1, "down": 2}),
}
# The swing modes that move each louver
AXES = {
    protocol.SWING_VERTICAL: {"OFF": "vert", "HORIZ": "both", "VERT": "off", "BOTH": "horiz"},
    protocol.SWING_HORIZONTAL: {"OFF": "horiz", "VERT": "both", "HORIZ": "off", "BOTH": "vert"},
}
SWING_WORDS = {"OFF": "off", "VERT": "vert", "HORIZ": "horiz", "BOTH": "both"}
TWO_LIMITS = {"off": 100, "75": 75, "50": 50}
FIVE_LIMITS = {"off": 100, "80": 80, "60": 60, "40": 40, "20": 20, "1": 1}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    has = coordinator.capabilities
    found: list[SelectEntity] = [
        KanarticSelect(coordinator, number, key, options)
        for number, (key, options) in SELECTS.items()
        if any(has.get(number, b""))
    ]
    if any(limit := has.get(protocol.POWER_LIMIT, b"")):
        options = TWO_LIMITS if limit[0] == 1 else FIVE_LIMITS
        found.append(KanarticSelect(coordinator, protocol.POWER_LIMIT, "power_limit", options))
    found.append(KanarticRoomSensor(coordinator, "room_sensor"))
    async_add_entities(found)


class KanarticSelect(KanarticEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: KanarticCoordinator, number: int, key: str, values: dict[str, int]
    ) -> None:
        super().__init__(coordinator, key)
        self._number = number
        self._values = values
        self._attr_options = list(values)
        coordinator.watched.add(number)

    @property
    def current_option(self) -> str | None:
        value = self.coordinator.properties.get(self._number)
        if not value:
            return None
        shown = value[0]
        if self._number == protocol.CASCADE and len(value) > 1:
            shown = value[1] if value[0] else 0
        return next((key for key, number in self._values.items() if number == shown), None)

    async def async_select_option(self, option: str) -> None:
        value = self._values[option]
        if not value and self._number in AXES:
            await self._release()
            return
        raw = bytes([value])
        if self._number == protocol.CASCADE:
            raw = bytes([bool(value), value])
        await self.coordinator.async_write_property(self._number, raw)

    async def _release(self) -> None:
        """The unit refuses position 0, but a change of swing lets go of the louver."""
        before = self.coordinator.data["swing"]
        for word in (AXES[self._number][before], SWING_WORDS[before]):
            await self.coordinator.async_command(
                f"swing {word}", lambda d, word=word: SWING_WORDS.get(d["swing"]) == word
            )
        await self.coordinator.async_read_property(self._number)
        self.async_write_ha_state()


class KanarticRoomSensor(KanarticEntity, SelectEntity):
    """The temperature Follow Me uses: any sensor or thermostat of the home."""

    _attr_entity_category = EntityCategory.CONFIG

    def _choices(self) -> dict[str, str]:
        coordinator = self.coordinator
        return room_sensors.choices(
            self.hass, coordinator.config_entry.entry_id, coordinator.room_sensor
        )

    @property
    def options(self) -> list[str]:
        return list(self._choices())

    @property
    def current_option(self) -> str | None:
        chosen = self.coordinator.room_sensor
        return next((name for name, entity in self._choices().items() if entity == chosen), None)

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_choose_room_sensor(self._choices()[option])
