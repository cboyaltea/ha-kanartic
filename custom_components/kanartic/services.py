"""Actions: give the room temperature, and try a setting by its number."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .coordinator import KanarticCoordinator

DOMAIN = "kanartic"


def _hex(value: Any) -> bytes:
    try:
        return bytes.fromhex(cv.string(value))
    except ValueError as err:
        raise vol.Invalid("expected hexadecimal bytes, such as 01") from err


def _number(value: Any) -> int:
    raw = _hex(value)
    if len(raw) != 2:
        raise vol.Invalid("expected four hexadecimal digits, such as 0009")
    return int.from_bytes(raw, "big")


ENTRY = {vol.Required("config_entry_id"): cv.string}


def _coordinator(call: ServiceCall) -> KanarticCoordinator:
    entry = call.hass.config_entries.async_get_entry(call.data["config_entry_id"])
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError("Thermopompe Kanartic introuvable ou non chargée")
    return entry.runtime_data


async def _set_room_temperature(call: ServiceCall) -> None:
    await _coordinator(call).async_follow_me(call.data["temperature"])


async def _property(call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(call)
    number = call.data["number"]
    if "value" in call.data:
        found = await coordinator.async_write_property(number, call.data["value"])
    else:
        found = await coordinator.async_read_property(number)
    return {
        "answered": found is not None,
        "refused": bool(found and found.refused),
        "value": found.value.hex() if found else None,
    }


def async_register(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "set_room_temperature",
        _set_room_temperature,
        vol.Schema(
            {
                **ENTRY,
                vol.Required("temperature"): vol.All(vol.Coerce(float), vol.Range(0, 50)),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "property",
        _property,
        vol.Schema(
            {
                **ENTRY,
                vol.Required("number"): _number,
                vol.Optional("value"): vol.All(_hex, vol.Length(1, 13)),
            }
        ),
        SupportsResponse.OPTIONAL,
    )
