"""Kanartic heat pumps, through their dongle on the local network."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.typing import ConfigType

from . import services
from .api import KanarticError
from .coordinator import FOLLOW_ME, KanarticConfigEntry, KanarticCoordinator

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema("kanartic")
ROOM_SENSOR_CHECK = timedelta(minutes=1)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    services.async_register(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KanarticConfigEntry) -> bool:
    coordinator = KanarticCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    try:
        await coordinator.async_read_capabilities()
    except KanarticError as err:
        _LOGGER.warning("Extra settings of %s left out: %s", entry.title, err)
    entry.runtime_data = coordinator
    if entry.data.get(FOLLOW_ME):
        coordinator.end_follow_me_later()
    entry.async_on_unload(
        async_track_time_interval(
            hass, coordinator.async_keep_following, ROOM_SENSOR_CHECK, cancel_on_shutdown=True
        )
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KanarticConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
