"""What the unit says it can do, and its undecoded registers."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import KanarticConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: KanarticConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "data": coordinator.data,
        "capabilities": {f"{n:04X}": v.hex() for n, v in coordinator.capabilities.items()},
        "properties": {f"{n:04X}": v.hex() for n, v in coordinator.properties.items()},
    }
