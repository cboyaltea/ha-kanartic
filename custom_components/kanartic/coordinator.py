"""Polling, and commands that are checked against the unit's own answer."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import protocol, room_sensors
from .api import KanarticClient, KanarticError

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(seconds=10)
MISSES_TOLERATED = 2
CONFIRM_DELAY = 1.0
CONFIRM_POLLS = 4
FRAME_ATTEMPTS = 3
PROPERTIES_EVERY = 300
ROOM_TEMPERATURE_VALID = 15 * 60
ROOM_TEMPERATURE_EVERY = 5 * 60
FOLLOW_ME = "follow_me"  # the unit is on a given temperature right now
ROOM_SENSOR = "room_sensor"  # the chosen sensor: registry id, or entity id without one
ROOM_SENSOR_ON = "room_sensor_on"  # that sensor is to be used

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
        self._follow_lock = asyncio.Lock()
        self.sent_temperature: float | None = None
        self._sent_at = 0.0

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

    @property
    def room_sensor(self) -> str | None:
        """The entity chosen to measure the room."""
        if not (chosen := self.config_entry.data.get(ROOM_SENSOR)):
            return None
        return er.async_resolve_entity_id(er.async_get(self.hass), chosen) or chosen

    @property
    def room_sensor_on(self) -> bool:
        return bool(self.config_entry.data.get(ROOM_SENSOR_ON))

    async def async_follow_me(self, temperature: float | None) -> None:
        """Regulate on this temperature, or on the unit's own sensor again with None.

        The unit goes back to its own sensor when no newer temperature comes for a while.
        Either way the chosen sensor is no longer used.
        """
        async with self._follow_lock:
            await self._regulate_on(temperature)
            self._remember(**{ROOM_SENSOR_ON: None})
        await self.async_request_refresh()

    async def async_use_room_sensor(self) -> None:
        """Regulate on the chosen sensor until told otherwise."""
        if (sensor := self.room_sensor) is None:
            raise HomeAssistantError("Choisissez d'abord la sonde Follow Me")
        await self._use(sensor)

    async def async_choose_room_sensor(self, entity_id: str) -> None:
        """Change the sensor; the unit follows it at once if Follow Me is on."""
        if self.room_sensor_on:
            await self._use(entity_id)
        else:
            self._remember(**{ROOM_SENSOR: self._lasting_id(entity_id)})
        self.async_update_listeners()

    def _lasting_id(self, entity_id: str) -> str:
        entry = er.async_get(self.hass).async_get(entity_id)
        return entry.id if entry else entity_id

    async def _use(self, sensor: str) -> None:
        temperature = room_sensors.read(self.hass, sensor)
        if temperature is None:
            raise HomeAssistantError(f"{sensor} ne donne pas de température utilisable")
        async with self._follow_lock:
            if self.data.get("power"):  # otherwise as soon as the unit is switched on
                await self._regulate_on(temperature)
            self._remember(**{ROOM_SENSOR: self._lasting_id(sensor), ROOM_SENSOR_ON: True})
        await self.async_request_refresh()

    async def async_keep_following(self, _: datetime | None = None) -> None:
        """Give the unit the sensor's reading when it changed, or before it gets too old."""
        async with self._follow_lock:
            if not self.room_sensor_on or not self.last_update_success:
                return
            if not self.data.get("power") or len(status := self.status()) < 14:
                return
            temperature = room_sensors.read(self.hass, self.room_sensor)
            if temperature is None:  # the timer gives the unit its own sensor back
                return
            if (
                status[8] & protocol.FOLLOW_ME_BIT
                and self.sent_temperature is not None
                and round(self.sent_temperature * 2) == round(temperature * 2)
                and self.hass.loop.time() - self._sent_at < ROOM_TEMPERATURE_EVERY
            ):
                return
            try:
                await self._regulate_on(temperature)
            except HomeAssistantError as err:
                _LOGGER.debug("%s, trying again later", err)
                return
        await self.async_request_refresh()

    async def _regulate_on(self, temperature: float | None) -> None:
        on = temperature is not None
        try:
            async with self._command_lock:
                status = await self._fresh_status()
                if bool(status[8] & protocol.FOLLOW_ME_BIT) != on:
                    await self._ask(protocol.state(status, follow_me=on), (0xC0,))
                if temperature is not None:
                    await self._ask(protocol.room_temperature(temperature), (0xC0,))
        except KanarticError as err:
            raise HomeAssistantError(f"{self.name} n'a pas répondu : {err}") from err
        self.sent_temperature, self._sent_at = temperature, self.hass.loop.time()
        self._remember(**{FOLLOW_ME: on or None})
        self._cancel_end()
        if on:
            self.end_follow_me_later()
        await asyncio.sleep(CONFIRM_DELAY)

    def _remember(self, **changes: Any) -> None:
        """Kept with the entry, so that a restart does not leave the unit on an old reading."""
        data = {k: v for k, v in {**self.config_entry.data, **changes}.items() if v is not None}
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)

    def _cancel_end(self) -> None:
        if self._stop_follow_me:
            self._stop_follow_me()
            self._stop_follow_me = None

    def end_follow_me_later(self) -> None:
        async def expired(_: Any) -> None:
            self._stop_follow_me = None
            _LOGGER.warning("%s: no room temperature any more, back to its own sensor", self.name)
            try:
                async with self._follow_lock:
                    if self._stop_follow_me:  # a newer temperature came meanwhile
                        return
                    await self._regulate_on(None)
            except HomeAssistantError as err:
                _LOGGER.warning("%s, trying again later", err)
                self.end_follow_me_later()
                return
            await self.async_request_refresh()

        self._stop_follow_me = async_call_later(self.hass, ROOM_TEMPERATURE_VALID, expired)

    async def async_shutdown(self) -> None:
        self._cancel_end()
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
