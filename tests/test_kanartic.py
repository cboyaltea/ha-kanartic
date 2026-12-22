"""The integration against a simulated dongle that behaves like the firmware."""
import asyncio

import aiohttp
from aiohttp import web
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest

from custom_components.kanartic import api, coordinator, protocol

CHIP = "c6-AABBCCDDEEFF"
CLIMATE = "climate.salon"


class Dongle:
    def __init__(self):
        self.state = {
            "fr": 40, "uo": 238, "tp": 60, "ir": 30, "pr": 90, "t2": 42.0, "t3": -4.0,
            "t1": 21.5, "t4": -6.0, "eev": 50, "power": 1, "mode": "HEAT", "cons": 21.0,
            "fan": "AUTO", "swing": "OFF", "preset": "NONE", "err": 0, "errf": 0, "pw": 700,
            "load": 60, "iroff": 10, "up": 1, "heap": 1, "frag": 1, "raw": {"41": "28 28 00 04 EE 03 4D "},
        }
        self.state["raw"] |= {
            "42": "1C 1E 02 01 00 ", "45": "00 00 00 00 76 0E 00 ", "47": "00 00 00 00 00 00 00 00 ",
            "c0": "C0 01 87 66 7F 7F 00 33 00 00 00 62 31 0B 00 51 00 00 00 00 00 00 00 2C",
        }
        self.commands = []
        self.drop = 0
        self.frames = []
        self.silent = False
        self.props = {0x09: b"\x01", 0x43: b"\x01", 0x48: b"\x64", 0xE3: b"\x03\x00"}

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
        elif word == "fanp":
            c0 = s["raw"]["c0"].split()
            c0[3] = f"{int(value):02X}"
            s["raw"]["c0"] = " ".join(c0)
        elif word == "swing":
            s["swing"] = value.upper()
            self.props[0x09] = b"\0"
        elif word == "preset":
            s["preset"] = {"boost": "TURBO", "gel": "GEL"}.get(value, value.upper())
        return web.Response(text="OK")

    async def telnet(self, reader, writer):
        writer.write(b"\r\n=== Kanartic ===\r\n")
        word, _, value = (await reader.readline()).decode().strip().partition(" ")
        if word == "id":
            writer.write(f"id={CHIP}\r\n".encode())
        if word == "rawtx":
            sent = bytes.fromhex(value)
            [body] = protocol.bodies(sent)
            self.frames.append((sent[9], body))
            answer = b"" if self.silent else self.unit(body)
            received = protocol.frame(3, answer) if answer else b""
            writer.write(f">> rawtx {len(sent)} oct exacts envoyes\r\n".encode())
            writer.write(f"RX {len(received)} oct: {received.hex(' ').upper()} \r\n".encode())
        await writer.drain()
        await reader.read()
        writer.close()

    def unit(self, body):
        if body[0] == 0xB5:
            if body[3:]:
                return bytes.fromhex("B5 01 E3 00 02 03 03 00 00")
            return bytes.fromhex("B5 05 09 00 01 01 48 00 01 01 43 00 01 01 67 00 01 00 1E 02 01 01 01 00")
        if body[0] == 0xB1:
            asked = [body[i : i + 2] for i in range(2, 2 + 2 * body[1], 2)]
            values = [(n, self.props.get(int.from_bytes(n, "little"))) for n in asked]
            return bytes([0xB1, len(asked)]) + b"".join(
                n + (bytes([0x10, 0]) if v is None else bytes([0, len(v)]) + v) for n, v in values
            )
        if body[0] == 0xB0:
            answer, at = b"", 2
            for _ in range(body[1]):
                size, number = body[at + 2], int.from_bytes(body[at : at + 2], "little")
                known = number in self.props
                if known:
                    self.props[number] = body[at + 3 : at + 3 + size]
                answer += body[at : at + 2] + bytes([0 if known or number == 0x1A else 0x10, 0])
                at += 3 + size
            return bytes([0xB0, body[1]]) + answer
        if body[0] == 0x40:
            status = bytearray.fromhex(self.state["raw"]["c0"])
            status[8], status[9] = body[8], body[9] & 0x20
            self.state["raw"]["c0"] = status.hex(" ").upper()
        return bytes.fromhex(self.state["raw"]["c0"])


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
    assert len(rows) == 25
    values = {r.translation_key: hass.states.get(r.entity_id).state for r in rows }
    assert values["outdoor_temperature"] == "-6.0"
    assert values["electric_power"] == "934"
    assert values["outdoor_unit_current"] == "4"
    assert values["indoor_fan_speed"] == "240"
    assert values["fault"] == "off"
    assert values["outdoor_fan_speed"] == "944"
    assert values["filter_alert"] == "off"
    assert "jet_cool" not in values and "ieco" in values


async def test_unit_own_measurement(hass, dongle, entry):
    dongle.state["raw"]["47"] = "00 00 00 00 00 00 5C 02 "
    await entry.runtime_data.async_refresh()
    assert hass.states.get("sensor.salon_electric_power").state == "634"


def test_frames():
    clean = "AA 11 AC BD 00 00 00 00 03 02 B0 01 39 00 01 01 8B 0A"
    assert protocol.write_properties({0x39: b"\x01"}) == bytes.fromhex(clean)
    received = bytes.fromhex("00 AA FF" + clean + "AA 11 AC")
    assert protocol.bodies(received) == [bytes.fromhex("B0 01 39 00 01 01")]


async def act(hass, domain, service, entity, **data):
    await hass.services.async_call(domain, service, {"entity_id": entity, **data}, blocking=True)
    return hass.states.get(entity).state


async def test_settings(hass, dongle, entry):
    louver = "select.salon_vertical_louver"
    assert await act(hass, "select", "select_option", louver, option="3") == "3"
    assert dongle.props[0x09] == b"\x32"
    assert await act(hass, "select", "select_option", louver, option="off") == "off"
    assert dongle.commands == ["swing vert", "swing off"]
    ion = "switch.salon_ionizer"
    assert await act(hass, "switch", "turn_on", ion) == "on"
    assert await act(hass, "switch", "turn_off", ion) == "off"
    limit = "select.salon_power_limit"
    assert hass.states.get(limit).attributes["options"] == ["off", "75", "50"]
    assert await act(hass, "select", "select_option", limit, option="50") == "50"
    await act(hass, "switch", "turn_on", "switch.salon_ieco")
    assert dongle.props[0xE3] == bytes([0, 3, 1]) + bytes(10)
    assert await act(hass, "number", "set_value", "number.salon_fan", value=35) == "35"


async def test_a_silent_unit_keeps_its_thermostat(hass, dongle, monkeypatch):
    async def nothing(*_):
        return []

    monkeypatch.setattr("custom_components.kanartic.config_flow.scan", nothing)
    dongle.silent = True
    await add(hass)
    assert hass.states.get(CLIMATE).state == "heat"
    assert hass.states.get("select.salon_vertical_louver") is None


async def test_property_action(hass, dongle, entry):
    async def prop(**data):
        return await hass.services.async_call(
            "kanartic", "property", {"config_entry_id": entry.entry_id, **data},
            blocking=True, return_response=True)

    assert await prop(number="0009") == {"answered": True, "refused": False, "value": "01"}
    assert (await prop(number="0009", value="4B"))["value"] == "4b"
    assert (await prop(number="0018"))["refused"]
    with pytest.raises(HomeAssistantError, match="refuse"):
        await prop(number="0018", value="01")


async def test_follow_me(hass, dongle, entry, monkeypatch):
    async def give():
        await hass.services.async_call("kanartic", "set_room_temperature",
            {"config_entry_id": entry.entry_id, "temperature": 24}, blocking=True)
        await entry.runtime_data.async_refresh()

    follow = "switch.salon_follow_me"
    assert hass.states.get(follow).state == "off"
    await give()
    state, (kind, body) = [f for f in dongle.frames if f[1][0] in (0x40, 0x41)]
    assert state[0] == 2
    assert (kind, body[0], body[4], body[5]) == (3, 0x41, 1, 98)
    state = state[1]
    assert (state[1] & 1, state[2], state[3], state[8], state[18]) == (1, 0x87, 0x66, 0x80, 0x0B)
    assert hass.states.get(follow).state == "on"
    assert entry.data["follow_me"]
    monkeypatch.setattr(coordinator, "ROOM_TEMPERATURE_VALID", 0.05)
    await give()
    await asyncio.sleep(0.3)
    await entry.runtime_data.async_refresh()
    assert hass.states.get(follow).state == "off"
    assert "follow_me" not in entry.data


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


async def test_power_follows_the_outdoor_current(hass, dongle, entry):
    power = "sensor.salon_electric_power"
    for change, expected in (
        ({"fr": 0, "raw": {"41": "00 00 01 01 E8 "}}, "30"),
        ({"fr": 40, "raw": {}}, "unknown"),
        ({"power": 0, "fr": None, "uo": None}, "0"),
    ):
        dongle.state.update(change)
        await entry.runtime_data.async_refresh()
        assert hass.states.get(power).state == expected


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


def room(hass, value, name="sensor.piece", **attributes):
    hass.states.async_set(name, value, {
        "device_class": "temperature", "unit_of_measurement": "°C",
        "friendly_name": "Sonde de la pièce", **attributes})


async def test_follow_a_chosen_sensor(hass, dongle, entry, monkeypatch):
    follow, sensor = "switch.salon_follow_me", "select.salon_follow_me_sensor"
    unit = entry.runtime_data

    def sent():
        return [f[1][5] for f in dongle.frames if f[1][0] == 0x41]

    async def switch(on):
        await act(hass, "switch", "turn_on" if on else "turn_off", follow)

    with pytest.raises(HomeAssistantError, match="sonde"):
        await switch(True)
    room(hass, "20.4")
    room(hass, "68", "sensor.fahrenheit", unit_of_measurement="°F", friendly_name="Bureau")
    room(hass, "unavailable", "sensor.morte", friendly_name="Morte")
    hass.states.async_set("climate.mur", "heat", {"current_temperature": 19, "friendly_name": "Mur"})
    await unit.async_refresh()
    assert hass.states.get(sensor).attributes["options"] == ["Bureau", "Mur", "Sonde de la pièce"]

    await act(hass, "select", "select_option", sensor, option="Sonde de la pièce")
    assert hass.states.get(sensor).state == "Sonde de la pièce"
    assert not sent()
    await switch(True)
    await unit.async_refresh()
    assert sent() == [91]
    state = hass.states.get(follow)
    assert (state.state, state.attributes["regulating"]) == ("on", True)
    assert state.attributes["room_sensor"] == "sensor.piece"

    await unit.async_keep_following()  # nothing new
    assert sent() == [91]
    room(hass, "21.0")
    await unit.async_keep_following()
    assert sent() == [91, 92]
    monkeypatch.setattr(coordinator, "ROOM_TEMPERATURE_EVERY", 0)
    await unit.async_keep_following()  # same reading, but time to repeat it
    assert sent() == [91, 92, 92]
    monkeypatch.setattr(coordinator, "ROOM_TEMPERATURE_EVERY", 300)
    await act(hass, "select", "select_option", sensor, option="Bureau")
    assert sent()[-1] == 90

    dongle.state["power"] = 0
    await unit.async_refresh()
    room(hass, "77", "sensor.fahrenheit", unit_of_measurement="°F", friendly_name="Bureau")
    await unit.async_keep_following()
    assert sent()[-1] == 90
    dongle.state["power"] = 1
    await unit.async_refresh()
    await unit.async_keep_following()
    assert sent()[-1] == 100

    count = len(sent())
    await switch(False)
    await unit.async_refresh()
    room(hass, "60", "sensor.fahrenheit", unit_of_measurement="°F", friendly_name="Bureau")
    await unit.async_keep_following()
    assert (hass.states.get(follow).state, len(sent())) == ("off", count)
    assert hass.states.get(sensor).state == "Bureau"


async def test_a_lost_sensor_gives_the_unit_its_own_back(hass, dongle, entry, monkeypatch):
    follow, unit = "switch.salon_follow_me", entry.runtime_data
    room(hass, "20")
    await unit.async_choose_room_sensor("sensor.piece")
    monkeypatch.setattr(coordinator, "ROOM_TEMPERATURE_VALID", 0.05)
    await act(hass, "switch", "turn_on", follow)
    room(hass, "unavailable")
    await asyncio.sleep(0.3)
    await unit.async_keep_following()
    await unit.async_refresh()
    state = hass.states.get(follow)
    assert (state.state, state.attributes["regulating"]) == ("on", False)
    assert "Sonde de la pièce" in hass.states.get("select.salon_follow_me_sensor").attributes["options"]
    monkeypatch.setattr(coordinator, "ROOM_TEMPERATURE_VALID", 900)
    room(hass, "120")  # absurd
    await unit.async_keep_following()
    assert not entry.data.get("follow_me")
    room(hass, "20")
    await unit.async_keep_following()
    assert entry.data["follow_me"]
    await hass.config_entries.async_reload(entry.entry_id)  # as after a restart
    await hass.async_block_till_done()
    dongle.frames.clear()
    await entry.runtime_data.async_keep_following()
    assert [f[1][5] for f in dongle.frames if f[1][0] == 0x41] == [90]
    await act(hass, "switch", "turn_off", follow)


async def test_a_silent_dongle_does_not_leave_follow_me_on(hass, dongle, entry, monkeypatch):
    unit = entry.runtime_data
    await unit.async_follow_me(20)
    dongle.silent = True
    with pytest.raises(HomeAssistantError):
        await unit.async_follow_me(None)
    assert unit._stop_follow_me and entry.data["follow_me"]
