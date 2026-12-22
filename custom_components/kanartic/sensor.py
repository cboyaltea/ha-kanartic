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
    EntityCategory,
    UnitOfElectricPotential,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KanarticConfigEntry, KanarticCoordinator
from .entity import KanarticEntity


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


def _power(data: dict[str, Any]) -> float | None:
    """Unknown while the compressor runs and the dongle has nothing to count from.

    It subtracts the current seen with the compressor stopped: 255 until it has seen a
    stop, and sometimes a value read too early. Its figure is then that of the fan alone.
    """
    if data["power"] and data.get("fr") and (data.get("ir") or 0) <= data["iroff"]:
        return None
    return _running("pw")(data)


def _raw(key: str, field: str) -> KanarticSensorDescription:
    """An unscaled reading behind the power estimate, off unless someone needs it."""
    return KanarticSensorDescription(
        key=key,
        value=lambda d: d.get(field),
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    )


SENSORS = (
    _temperature("indoor_temperature", "t1"),
    _temperature("outdoor_temperature", "t4"),
    _temperature("indoor_coil_temperature", "t2", diagnostic=True),
    _temperature("outdoor_coil_temperature", "t3", diagnostic=True),
    _temperature("discharge_temperature", "tp", diagnostic=True),
    KanarticSensorDescription(
        key="estimated_power",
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
    _raw("raw_current", "ir"),
    _raw("raw_current_offset", "iroff"),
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

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """The unit's undecoded registers, so that a new reading can be traced in them."""
        if self.entity_description.key != "raw_current":
            return None
        registers = self.coordinator.data.get("raw") or {}
        return {f"register_{name.lower()}": value.strip() for name, value in registers.items()}
