"""Temperatures and running values."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry, KanarticCoordinator
from .entity import KanarticEntity

POWER_FACTOR = 0.95
FAN_POWER = 30


@dataclass(frozen=True, kw_only=True)
class KanarticSensorDescription(SensorEntityDescription):
    value: Callable[[dict[str, Any]], float | None]


def _temperature(key: str, field: str, diagnostic: bool = False) -> KanarticSensorDescription:
    return KanarticSensorDescription(
        key=key,
        value=lambda d: d.get(field),
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC if diagnostic else None,
    )


def _running(field: str) -> Callable[[dict[str, Any]], float | None]:
    """Zero when the unit is off; the dongle gives -1 or null then."""

    def value(data: dict[str, Any]) -> float | None:
        if not data["power"]:
            return 0
        reading = data.get(field)
        return None if reading is None or reading < 0 else reading

    return value


def _register(data: dict[str, Any], name: str, byte: int) -> int | None:
    """One byte of a register; the dongle's dump starts at the fifth."""
    values = ((data.get("raw") or {}).get(name) or "").split()
    return int(values[byte - 4], 16) if len(values) > byte - 4 else None


def _speed(name: str, byte: int) -> Callable[[dict[str, Any]], float | None]:
    def value(data: dict[str, Any]) -> float | None:
        if not data["power"]:
            return 0
        reading = _register(data, name, byte)
        return None if reading is None else reading * 8

    return value


def _watts(data: dict[str, Any]) -> int | None:
    """What the outdoor unit measures itself; some models leave it at zero."""
    low, high = _register(data, "47", 10), _register(data, "47", 11)
    return None if low is None or high is None else low + 256 * high


def _current(data: dict[str, Any]) -> float | None:
    """Current drawn by the outdoor unit, in whole amperes.

    Fourth byte of the unit's register 41, after the running and target frequencies.
    It rests at 1 with the compressor stopped.
    """
    if not data["power"] or data.get("fr") == 0:
        return 0
    return None if data.get("fr") is None else _register(data, "41", 7)


def _power(data: dict[str, Any]) -> float | None:
    """The unit's own measurement when it has one, otherwise voltage times current."""
    current, voltage = _current(data), data.get("uo")
    if not data["power"]:
        return 0
    if watts := _watts(data):
        return watts + FAN_POWER
    if current == 0:
        return FAN_POWER
    if current is None or not voltage:
        return None
    return round(current * voltage * POWER_FACTOR + FAN_POWER)


SENSORS = (
    _temperature("indoor_temperature", "t1"),
    _temperature("outdoor_temperature", "t4"),
    _temperature("indoor_coil_temperature", "t2", diagnostic=True),
    _temperature("outdoor_coil_temperature", "t3", diagnostic=True),
    _temperature("discharge_temperature", "tp", diagnostic=True),
    KanarticSensorDescription(
        key="electric_power",
        value=_power,
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    KanarticSensorDescription(
        key="compressor_frequency",
        value=_running("fr"),
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    KanarticSensorDescription(
        key="supply_voltage",
        value=lambda d: d.get("uo"),
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    KanarticSensorDescription(
        key="outdoor_unit_current",
        value=_current,
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    KanarticSensorDescription(
        key="indoor_fan_speed",
        value=_speed("42", 5),
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    KanarticSensorDescription(
        key="outdoor_fan_speed",
        value=_speed("45", 8),
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KanarticConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(KanarticSensor(entry.runtime_data, item) for item in SENSORS)


class KanarticSensor(KanarticEntity, SensorEntity):
    entity_description: KanarticSensorDescription

    def __init__(
        self, coordinator: KanarticCoordinator, description: KanarticSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | None:
        return self.entity_description.value(self.coordinator.data)
