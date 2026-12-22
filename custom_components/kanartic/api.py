"""Local access to a Kanartic dongle: its JSON page, its command page, its id."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import re
from typing import Any

import aiohttp

from . import protocol

TIMEOUT = aiohttp.ClientTimeout(total=8)
SCAN_CONNECT_TIMEOUT = 1.5
SCAN_PARALLEL = 100
_RECEIVED = re.compile(rb"RX \d+ oct:([ 0-9A-F]*)\r?\n")
_ID = re.compile(rb"id=(c6-[0-9A-Fa-f]{12})")


class KanarticError(Exception):
    """The dongle did not answer, or not as a Kanartic dongle does."""


class KanarticClient:
    def __init__(self, session: aiohttp.ClientSession, host: str) -> None:
        self._session = session
        self.host = host

    async def _get(self, path: str, params: dict[str, str] | None = None) -> aiohttp.ClientResponse:
        try:
            response = await self._session.get(
                f"http://{self.host}{path}", params=params, timeout=TIMEOUT
            )
            response.raise_for_status()
            await response.read()
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise KanarticError(f"{self.host}: {err!r}") from err
        return response

    async def data(self) -> dict[str, Any]:
        response = await self._get("/data")
        try:
            data = await response.json(content_type=None)
        except ValueError as err:
            raise KanarticError(f"{self.host}: unreadable data") from err
        if not isinstance(data, dict) or not {"cons", "iroff", "power", "mode"} <= data.keys():
            raise KanarticError(f"{self.host} is not a Kanartic dongle")
        return data

    async def command(self, command: str) -> None:
        await self._get("/cmd", {"c": command})

    async def exchange(self, frame: bytes) -> list[bytes]:
        """Send one raw frame through the telnet console; return the bodies of the answers."""
        writer = None
        received = b""
        try:
            async with asyncio.timeout(8):
                reader, writer = await asyncio.open_connection(self.host, 23)
                writer.write(b"rawtx " + frame.hex().encode() + b"\n")
                await writer.drain()
                while chunk := await reader.read(512):
                    received += chunk
                    if match := _RECEIVED.search(received):
                        return protocol.bodies(bytes.fromhex(match[1].decode()))
        except (OSError, TimeoutError) as err:
            raise KanarticError(f"{self.host}: {err!r}") from err
        finally:
            if writer is not None:
                writer.close()
        raise KanarticError(f"{self.host}: console closed")

    async def chip_id(self) -> str | None:
        """Ask the telnet console for the dongle's id (None on older firmware)."""
        writer = None
        received = b""
        try:
            async with asyncio.timeout(6):
                reader, writer = await asyncio.open_connection(self.host, 23)
                writer.write(b"id\n")
                await writer.drain()
                while chunk := await reader.read(512):
                    received += chunk
                    if match := _ID.search(received):
                        return "c6-" + match[1].decode()[3:].upper()
        except (OSError, TimeoutError):
            return None
        finally:
            if writer is not None:
                writer.close()
        return None


async def scan(session: aiohttp.ClientSession, hosts: Iterable[str]) -> list[str]:
    """Return the addresses that answer as a Kanartic dongle."""
    limit = asyncio.Semaphore(SCAN_PARALLEL)

    async def check(host: str) -> str | None:
        async with limit:
            try:
                async with asyncio.timeout(SCAN_CONNECT_TIMEOUT):
                    _, writer = await asyncio.open_connection(host, 80)
                writer.close()
            except (OSError, TimeoutError):
                return None
            try:
                await KanarticClient(session, host).data()
            except KanarticError:
                return None
            return host

    return [host for host in await asyncio.gather(*map(check, hosts)) if host]
