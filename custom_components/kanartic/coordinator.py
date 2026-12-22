"""Polling, and commands that are checked against the unit's own answer."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import KanarticClient, KanarticError

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(seconds=10)
MISSES_TOLERATED = 2
CONFIRM_DELAY = 1.0
CONFIRM_POLLS = 4

type KanarticConfigEntry = ConfigEntry[KanarticCoordinator]


class KanarticCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: KanarticConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=SCAN_INTERVAL
        )
        self.client = KanarticClient(async_get_clientsession(hass), entry.data[CONF_HOST])
        self._misses = 0
        self._command_lock = asyncio.Lock()

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.client.data()
        except KanarticError as err:
            self._misses += 1
            if self.data and self._misses <= MISSES_TOLERATED:
                return self.data
            raise UpdateFailed(str(err)) from err
        self._misses = 0
        return data

    async def async_command(
        self, command: str, confirmed: Callable[[dict[str, Any]], bool] | None = None
    ) -> None:
        """Send a command; send it once more if the unit does not show the change.

        The dongle answers OK before the heat pump has accepted anything, and drops a
        command that arrives while another one is on its way to the heat pump.
        """
        async with self._command_lock:
            data = None
            for _ in range(2 if confirmed else 1):
                try:
                    await self.client.command(command)
                except KanarticError as err:
                    raise HomeAssistantError(f"Dongle injoignable : {err}") from err
                for _ in range(CONFIRM_POLLS if confirmed else 1):
                    await asyncio.sleep(CONFIRM_DELAY)
                    try:
                        data = await self.client.data()
                    except KanarticError:
                        continue
                    if confirmed and confirmed(data):
                        self.async_set_updated_data(data)
                        return
            if data is not None:
                self.async_set_updated_data(data)
            if confirmed:
                raise HomeAssistantError(
                    f"{self.name} n'a pas confirmé la commande « {command} »"
                )
