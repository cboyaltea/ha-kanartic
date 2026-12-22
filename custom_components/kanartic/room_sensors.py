"""The temperatures measured elsewhere in the home that a unit can regulate on."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from homeassistant.components.climate import ATTR_CURRENT_TEMPERATURE
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    EntityCategory,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar, device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

LOWEST, HIGHEST = 0, 50
# A steady room sends nothing new for hours, so only a very old reading counts as lost.
READING_VALID = timedelta(hours=6)


def read(hass: HomeAssistant, entity_id: str) -> float | None:
    """What a sensor or a thermostat measures, in °C, unless it is missing or absurd."""
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    if dt_util.utcnow() - state.last_reported > READING_VALID:
        return None
    if state.domain == "climate":
        value, unit = state.attributes.get(ATTR_CURRENT_TEMPERATURE), None
    else:
        value, unit = state.state, state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    try:
        celsius = TemperatureConverter.convert(
            float(value), unit or hass.config.units.temperature_unit, UnitOfTemperature.CELSIUS
        )
    except (TypeError, ValueError):
        return None
    return celsius if LOWEST <= celsius <= HIGHEST else None


def _measures(state: State) -> bool:
    if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return False
    if state.domain == "climate":
        return state.attributes.get(ATTR_CURRENT_TEMPERATURE) is not None
    return state.attributes.get(ATTR_DEVICE_CLASS) == "temperature"


def choices(hass: HomeAssistant, own_entry_id: str, chosen: str | None) -> dict[str, str]:
    """Name to show -> entity, for every usable temperature, and for the chosen one anyway."""
    entities, devices = er.async_get(hass), dr.async_get(hass)
    areas = ar.async_get(hass)
    kept: list[tuple[State, er.RegistryEntry | None]] = []
    for state in hass.states.async_all(("climate", "sensor")):
        entry = entities.async_get(state.entity_id)
        if state.entity_id != chosen:
            if not _measures(state):
                continue
            if entry and (
                entry.config_entry_id == own_entry_id
                or entry.hidden_by
                or entry.entity_category is EntityCategory.DIAGNOSTIC
                # A heat pump's coils and outdoor air say nothing about a room.
                or (entry.platform == "kanartic" and state.domain == "sensor")
            ):
                continue
        kept.append((state, entry))

    # A thermostat often repeats a sensor of the same device: one of them is enough.
    probes = Counter(e.device_id for s, e in kept if e and e.device_id and s.domain == "sensor")
    named: list[tuple[str, str]] = []
    for state, entry in kept:
        device = devices.async_get(entry.device_id) if entry and entry.device_id else None
        if state.domain == "climate" and device and probes[device.id]:
            if state.entity_id != chosen:
                continue
        name = state.name
        if device and probes[device.id] <= 1:
            name = device.name_by_user or device.name or name
        area_id = (entry and entry.area_id) or (device and device.area_id)
        area = areas.async_get_area(area_id) if area_id else None
        if area and area.name.casefold() not in name.casefold():
            name = f"{area.name} · {name}"
        named.append((name, state.entity_id))
    if chosen and not any(entity_id == chosen for _, entity_id in named):
        named.append((chosen, chosen))

    twice = Counter(name for name, _ in named)
    return {
        f"{name} ({entity_id})" if twice[name] > 1 else name: entity_id
        for name, entity_id in sorted(named, key=lambda pair: pair[0].casefold())
    }
