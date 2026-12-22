"""Polling, and commands that are checked against the unit's own answer."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import protocol
from .api import KanarticClient, KanarticError

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(seconds=10)
MISSES_TOLERATED = 2
CONFIRM_DELAY = 1.0
CONFIRM_POLLS = 4
FRAME_ATTEMPTS = 3
PROPERTIES_EVERY = 300
ROOM_TEMPERATURE_VALID = 15 * 60
FOLLOW_ME = "follow_me"

type KanarticConfigEntry = ConfigEntry[KanarticCoordinator]


class KanarticCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: KanarticConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=entry.title, update_interval=SCAN_INTERVAL
        )
        self.client = KanarticClient(async_get_clientsession(hass), entry.data[CONF_HOST])
        self._misses = 0
        self._command_lock = asyncio.Lock()
        self.capabilities: dict[int, bytes] = {}
        self.properties: dict[int, bytes] = {}
        self.watched: set[int] = set()
        self._properties_due = 0.0
        self._stop_follow_me: CALLBACK_TYPE | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        if self.watched and self.hass.loop.time() >= self._properties_due:
            self._properties_due = self.hass.loop.time() + PROPERTIES_EVERY
            try:
                async with self._command_lock:
                    await self._read_properties(self.watched)
            except KanarticError as err:
                _LOGGER.debug("Settings of %s not read: %s", self.name, err)
        try:
            data = await self.client.data()
        except KanarticError as err:
            self._misses += 1
            if self.data and self._misses <= MISSES_TOLERATED:
                return self.data
            raise UpdateFailed(str(err)) from err
        self._misses = 0
        return data

    async def _ask(self, frame: bytes, answer: tuple[int, ...]) -> bytes:
        """Send a frame until the unit gives the expected kind of answer."""
        for _ in range(FRAME_ATTEMPTS):
            for body in await self.client.exchange(frame):
                if body[0] in answer:
                    return body
            await asyncio.sleep(CONFIRM_DELAY)
        raise KanarticError(f"{self.name}: no answer from the unit")

    async def async_read_capabilities(self) -> None:
        async with self._command_lock:
            found, more = protocol.capabilities(
                await self._ask(protocol.read_capabilities(), (0xB5,))
            )
            if more:
                try:
                    body = await self._ask(protocol.read_capabilities(more=True), (0xB5,))
                    found |= protocol.capabilities(body)[0]
                except KanarticError as err:
                    _LOGGER.debug("Second page of capabilities: %s", err)
        self.capabilities = found

    async def _read_properties(self, numbers: Iterable[int]) -> dict[int, protocol.Property]:
        body = await self._ask(protocol.read_properties(sorted(numbers)), (0xB1,))
        found = protocol.properties(body)
        self.properties |= {n: p.value for n, p in found.items() if p.value and not p.refused}
        return found

    async def async_read_property(self, number: int) -> protocol.Property | None:
        try:
            async with self._command_lock:
                return (await self._read_properties([number])).get(number)
        except KanarticError as err:
            raise HomeAssistantError(f"Pas de réponse : {err}") from err

    async def async_write_property(self, number: int, value: bytes) -> protocol.Property | None:
        """Change a setting without a beep, then read it back from the unit."""
        frame = protocol.write_properties({number: value, protocol.BUZZER: b"\0"})
        try:
            async with self._command_lock:
                body = await self._ask(frame, (0xB0,))
                answer = protocol.properties(body).get(number)
                if answer and answer.refused:
                    raise HomeAssistantError(f"{self.name} refuse ce réglage")
                result = (await self._read_properties([number])).get(number)
        except KanarticError as err:
            raise HomeAssistantError(f"{self.name} n'a pas répondu : {err}") from err
        self.async_update_listeners()
        return result

    def status(self) -> bytes:
        """The unit's last C0 body, as the dongle shows it."""
        return bytes.fromhex((self.data.get("raw") or {}).get("c0") or "")

    async def _fresh_status(self) -> bytes:
        self.data = await self.client.data()
        status = self.status()
        if len(status) < 14:
            raise HomeAssistantError(f"{self.name} n'a pas encore donné son état")
        return status

    async def async_ion(self, on: bool) -> None:
        try:
            async with self._command_lock:
                await self._ask(protocol.state(await self._fresh_status(), ion=on), (0xC0,))
                for _ in range(CONFIRM_POLLS):
                    await asyncio.sleep(CONFIRM_DELAY)
                    if bool((await self._fresh_status())[9] & protocol.ION_BIT) == on:
                        self.async_set_updated_data(self.data)
                        return
        except KanarticError as err:
            raise HomeAssistantError(f"{self.name} n'a pas répondu : {err}") from err
        raise HomeAssistantError(f"{self.name} n'a pas confirmé l'ioniseur")

    async def async_follow_me(self, temperature: float | None) -> None:
        """Regulate on this temperature, or on the unit's own sensor again with None.

        The unit goes back to its own sensor when no newer temperature comes for a while.
        """
        if self._stop_follow_me:
            self._stop_follow_me()
            self._stop_follow_me = None
        try:
            async with self._command_lock:
                status = await self._fresh_status()
                on = temperature is not None
                if bool(status[8] & protocol.FOLLOW_ME_BIT) != on:
                    await self._ask(protocol.state(status, follow_me=on), (0xC0,))
                if temperature is not None:
                    await self._ask(protocol.room_temperature(temperature), (0xC0,))
        except KanarticError as err:
            raise HomeAssistantError(f"{self.name} n'a pas répondu : {err}") from err
        self._remember_follow_me(temperature is not None)
        if temperature is not None:
            self.end_follow_me_later()
        await asyncio.sleep(CONFIRM_DELAY)
        await self.async_request_refresh()

    def _remember_follow_me(self, active: bool) -> None:
        """Kept with the entry, so that a restart does not leave the unit on an old reading."""
        data = {k: v for k, v in self.config_entry.data.items() if k != FOLLOW_ME}
        if active:
            data[FOLLOW_ME] = True
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)

    def end_follow_me_later(self) -> None:
        async def expired(_: Any) -> None:
            self._stop_follow_me = None
            _LOGGER.warning("%s: no room temperature any more, Follow Me ends", self.name)
            try:
                await self.async_follow_me(None)
            except HomeAssistantError as err:
                _LOGGER.warning("%s, trying again later", err)
                self.end_follow_me_later()

        self._stop_follow_me = async_call_later(self.hass, ROOM_TEMPERATURE_VALID, expired)

    async def async_shutdown(self) -> None:
        if self._stop_follow_me:
            self._stop_follow_me()
            self._stop_follow_me = None
        await super().async_shutdown()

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
