"""Config flow for Geberit AquaClean."""

from __future__ import annotations

import re

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import CONF_ADDRESS, DOMAIN

_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


class GeberitConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Geberit AquaClean."""

    VERSION = 1

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a discovered AquaClean device."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovered_address = discovery_info.address
        self._discovered_name = discovery_info.name or discovery_info.address
        self.context["title_placeholders"] = {"name": self._discovered_name}
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input=None) -> ConfigFlowResult:
        """Confirm setup of a discovered device."""
        if user_input is not None:
            return self.async_create_entry(
                title=f"AquaClean {self._discovered_address}",
                data={CONF_ADDRESS: self._discovered_address},
            )
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={
                "name": self._discovered_name,
                "address": self._discovered_address,
            },
        )

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].upper().replace("-", ":")
            if not _MAC_RE.match(address):
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"AquaClean {address}", data={CONF_ADDRESS: address}
                )

        discovered = {
            info.address: f"{info.name or 'BLE device'} ({info.address})"
            for info in async_discovered_service_info(self.hass, connectable=True)
        }
        schema = vol.Schema(
            {vol.Required(CONF_ADDRESS): vol.In(discovered) if discovered else str}
        ) if discovered else vol.Schema({vol.Required(CONF_ADDRESS): str})
        return self.async_show_form(
            step_id="user", data_schema=schema, errors=errors
        )
