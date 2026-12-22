"""The integration against a simulated dongle that behaves like the firmware."""
import asyncio

import aiohttp
from aiohttp import web
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest

from custom_components.kanartic import api, coordinator

CHIP = "c6-AABBCCDDEEFF"
CLIMATE = "climate.salon"


class Dongle:
    def __init__(self):
        self.state = {
            "fr": 40, "uo": 238, "tp": 60, "ir": 30, "pr": 90, "t2": 42.0, "t3": -4.0,
            "t1": 21.5, "t4": -6.0, "eev": 50, "power": 1, "mode": "HEAT", "cons": 21.0,
            "fan": "AUTO", "swing": "OFF", "preset": "NONE", "err": 0, "errf": 0, "pw": 700,
            "load": 60, "iroff": 10, "up": 1, "heap": 1, "frag": 1, "raw": {},
        }
        self.commands = []
        self.drop = 0

    async def data(self, request):
        return web.json_response(self.state)

    async def cmd(self, request):
        command = request.query["c"]
        self.commands.append(command)
        if self.drop:
            self.drop -= 1
            return web.Response(text="OK")
        word, _, value = command.partition(" ")
        s = self.state
        if word in ("on", "off"):
            s["power"] = int(word == "on")
        elif word == "mode":
            s["power"], s["mode"] = 1, value.upper()
        elif word == "temp" and s["power"]:
            s["cons"] = float(value)
        elif word == "fan":
            s["fan"] = value.upper()
        elif word == "swing":
            s["swing"] = value.upper()
        elif word == "preset":
            s["preset"] = {"boost": "TURBO", "gel": "GEL"}.get(value, value.upper())
        return web.Response(text="OK")

    async def telnet(self, reader, writer):
        writer.write(b"\r\n=== Kanartic ===\r\n")
        if await reader.readline() == b"id\n":
            writer.write(f"id={CHIP}\r\n".encode())
        await writer.drain()
        await reader.read()
        writer.close()


@pytest.fixture
async def dongle(monkeypatch):
    fake = Dongle()
    app = web.Application()
    app.router.add_get("/data", fake.data)
    app.router.add_get("/cmd", fake.cmd)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    telnet = await asyncio.start_server(fake.telnet, "127.0.0.1", 0)
    telnet_port = telnet.sockets[0].getsockname()[1]
    real_open = asyncio.open_connection
    monkeypatch.setattr(
        api.asyncio, "open_connection",
        lambda host, p: real_open(host, {80: port, 23: telnet_port}[p]),
    )
    real_get = api.KanarticClient._get

    async def get(self, path, params=None):
        host, self.host = self.host, f"{self.host}:{port}"
        try:
            return await real_get(self, path, params)
        finally:
            self.host = host

    monkeypatch.setattr(api.KanarticClient, "_get", get)
    monkeypatch.setattr(coordinator, "CONFIRM_DELAY", 0.01)
    fake.port = port
    yield fake
    telnet.close()
    await runner.cleanup()


async def add(hass):
    flow = hass.config_entries.flow
    result = await flow.async_init("kanartic", context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "manual"
    result = await flow.async_configure(result["flow_id"], {"host": "127.0.0.1"})
    assert result["step_id"] == "name", result
    result = await flow.async_configure(result["flow_id"], {"name": "Salon"})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    return result["result"]


@pytest.fixture
async def entry(hass, dongle, monkeypatch):
    async def nothing(*_):
        return []

    monkeypatch.setattr("custom_components.kanartic.config_flow.scan", nothing)
    return await add(hass)


async def call(hass, service, **data):
    await hass.services.async_call("climate", service, {"entity_id": CLIMATE, **data}, blocking=True)
    return hass.states.get(CLIMATE)


async def test_entities(hass, dongle, entry):
    assert entry.unique_id == CHIP
    state = hass.states.get(CLIMATE)
    assert state.state == "heat"
    assert state.attributes["hvac_action"] == "heating"
    assert state.attributes["current_temperature"] == 21.5
    assert state.attributes["temperature"] == 21
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert len(rows) == 13
    values = {r.translation_key: hass.states.get(r.entity_id).state for r in rows if not r.disabled_by}
    assert values["outdoor_temperature"] == "-6.0"
    assert values["estimated_power"] == "700"
    assert values["fault"] == "off"


async def test_commands(hass, dongle, entry):
    assert (await call(hass, "set_temperature", temperature=23)).attributes["temperature"] == 23
    assert (await call(hass, "set_fan_mode", fan_mode="medium")).attributes["fan_mode"] == "medium"
    assert (await call(hass, "set_swing_mode", swing_mode="vertical")).attributes["swing_mode"] == "vertical"
    assert (await call(hass, "set_preset_mode", preset_mode="boost")).attributes["preset_mode"] == "boost"
    assert (await call(hass, "turn_off")).state == "off"
    state = await call(hass, "set_temperature", temperature=20, hvac_mode="cool")
    assert (state.state, state.attributes["temperature"]) == ("cool", 20)
    assert dongle.commands == [
        "temp 23", "fan med", "swing vert", "preset boost", "off", "mode cool", "temp 20"]


async def test_eco_never_switches_heating_to_cooling(hass, dongle, entry):
    with pytest.raises(Exception, match="eco"):
        await call(hass, "set_preset_mode", preset_mode="eco")
    assert dongle.commands == []


async def test_dropped_command_is_sent_again(hass, dongle, entry):
    dongle.drop = 1
    assert (await call(hass, "set_temperature", temperature=24)).attributes["temperature"] == 24
    assert dongle.commands == ["temp 24", "temp 24"]


async def test_unconfirmed_command_is_an_error(hass, dongle, entry):
    dongle.drop = 9
    with pytest.raises(HomeAssistantError):
        await call(hass, "turn_off")
    assert hass.states.get(CLIMATE).state == "heat"


async def test_short_silence_then_unavailable(hass, dongle, entry, monkeypatch):
    async def fail(self):
        raise api.KanarticError("silent")

    monkeypatch.setattr(api.KanarticClient, "data", fail)
    for expected in ("heat", "heat", "unavailable"):
        await entry.runtime_data.async_refresh()
        assert hass.states.get(CLIMATE).state == expected


async def test_unit_not_answering_dongle(hass, dongle, entry):
    dongle.state["err"] = -1
    await entry.runtime_data.async_refresh()
    assert hass.states.get(CLIMATE).state == "unavailable"


async def test_dhcp_follows_new_address(hass, dongle, entry):
    result = await hass.config_entries.flow.async_init(
        "kanartic", context={"source": config_entries.SOURCE_DHCP},
        data=DhcpServiceInfo(ip="127.0.0.2", hostname="kanartic-ddeeff", macaddress="aabbccddeeff"))
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == "127.0.0.2"
    await hass.async_block_till_done()


async def test_power_unknown_until_calibrated(hass, dongle, entry):
    power = "sensor.salon_estimated_power"
    dongle.state.update(iroff=255, pw=30)
    await entry.runtime_data.async_refresh()
    assert hass.states.get(power).state == "unknown"
    dongle.state["fr"] = 0
    await entry.runtime_data.async_refresh()
    assert hass.states.get(power).state == "30"
    dongle.state.update(fr=75, iroff=30)
    await entry.runtime_data.async_refresh()
    assert hass.states.get(power).state == "unknown"


async def test_scan_finds_only_dongles(hass, dongle):
    async with aiohttp.ClientSession() as session:
        assert await api.scan(session, ["127.0.0.1"]) == ["127.0.0.1"]
        dongle.state.pop("iroff")
        assert await api.scan(session, ["127.0.0.1"]) == []


async def test_choosing_a_found_dongle(hass, dongle, monkeypatch):
    async def found(*_):
        return ["127.0.0.1"]

    monkeypatch.setattr("custom_components.kanartic.config_flow.scan", found)
    flow = hass.config_entries.flow
    result = await flow.async_init("kanartic", context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "user"
    assert "21.5 °C" in str(result["data_schema"].schema["host"].container)
    result = await flow.async_configure(result["flow_id"], {"host": "127.0.0.1"})
    assert result["step_id"] == "name"


async def test_raw_registers_are_attributes(hass, dongle, entry):
    from custom_components.kanartic.sensor import SENSORS, KanarticSensor

    entry.runtime_data.data["raw"] = {"41": "54 00 1A ", "C0": ""}
    raw = next(d for d in SENSORS if d.key == "raw_current")
    sensor = KanarticSensor(entry.runtime_data, raw)
    assert sensor.extra_state_attributes == {"register_41": "54 00 1A", "register_c0": ""}
