"""Find the dongles on the network, or take an address."""

from __future__ import annotations

from ipaddress import IPv4Interface
from typing import Any

import voluptuous as vol

from homeassistant.components import network
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .api import KanarticClient, KanarticError, scan

MANUAL = "manual"
LARGEST_NETWORK_PREFIX = 22


class KanarticFlow(ConfigFlow, domain="kanartic"):
    VERSION = 1

    _host: str
    _found: dict[str, str]

    async def _async_scan(self) -> dict[str, str]:
        """Addresses of dongles not configured yet, with a label for each."""
        hosts: set[str] = set()
        for adapter in await network.async_get_adapters(self.hass):
            if not adapter["enabled"]:
                continue
            for address in adapter["ipv4"]:
                own = IPv4Interface(
                    f"{address['address']}/{max(address['network_prefix'], LARGEST_NETWORK_PREFIX)}"
                )
                hosts.update(str(host) for host in own.network.hosts() if host != own.ip)
        hosts -= {entry.data[CONF_HOST] for entry in self._async_current_entries()}
        session = async_get_clientsession(self.hass)
        labels = {}
        for host in sorted(await scan(session, hosts)):
            try:
                data = await KanarticClient(session, host).data()
            except KanarticError:
                data = {}
            room = f" · {data['t1']:g} °C" if data.get("t1") is not None else ""
            labels[host] = f"{host}{room}"
        return labels

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            if user_input[CONF_HOST] == MANUAL:
                return await self.async_step_manual()
            return await self._async_try(user_input[CONF_HOST])
        self._found = await self._async_scan()
        if not self._found:
            return await self.async_step_manual()
        choices = {**self._found, MANUAL: "Autre adresse"}
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema({vol.Required(CONF_HOST): vol.In(choices)})
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self._async_try(user_input[CONF_HOST].strip())
        return self._show_manual({})

    def _show_manual(self, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_HOST): str}),
            errors=errors,
        )

    async def _async_try(self, host: str) -> ConfigFlowResult:
        client = KanarticClient(async_get_clientsession(self.hass), host)
        try:
            await client.data()
        except KanarticError:
            return self._show_manual({"base": "cannot_connect"})
        await self.async_set_unique_id(await client.chip_id() or host)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._host = host
        return await self.async_step_name()

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        await self.async_set_unique_id(f"c6-{discovery_info.macaddress.upper()}")
        self._abort_if_unique_id_configured(updates={CONF_HOST: discovery_info.ip})
        self._async_abort_entries_match({CONF_HOST: discovery_info.ip})
        client = KanarticClient(async_get_clientsession(self.hass), discovery_info.ip)
        try:
            await client.data()
        except KanarticError:
            return self.async_abort(reason="cannot_connect")
        self._host = discovery_info.ip
        self.context["title_placeholders"] = {"name": discovery_info.ip}
        return await self.async_step_name()

    async def async_step_name(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=user_input[CONF_NAME], data={CONF_HOST: self._host}
            )
        return self.async_show_form(
            step_id="name",
            data_schema=vol.Schema({vol.Required(CONF_NAME): str}),
            description_placeholders={"host": self._host},
        )
