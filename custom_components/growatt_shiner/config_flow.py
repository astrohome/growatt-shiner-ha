"""Config and options flow for the Growatt Shiner integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import (
    ShinerAuthError,
    ShinerCaptchaRequired,
    ShinerClient,
    ShinerConnectionError,
    ShinerError,
)
from .const import (
    CONF_BASE_URL,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    DEFAULT_BASE_URL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL_SECONDS,
    SERVERS,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_BASE_URL, default=DEFAULT_BASE_URL): SelectSelector(
            SelectSelectorConfig(
                options=[
                    {"value": url, "label": label} for url, label in SERVERS.items()
                ],
                mode=SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        ),
    }
)


class GrowattShinerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Collect credentials and prove they work before creating the entry."""

    VERSION = 1

    def __init__(self) -> None:
        self._reauth_entry: ConfigEntry | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            token, error = await self._async_try_login(user_input)
            if error:
                errors["base"] = error
            else:
                await self.async_set_unique_id(
                    f"{user_input[CONF_BASE_URL]}::{user_input[CONF_USERNAME]}".lower()
                )
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Growatt ({user_input[CONF_USERNAME]})",
                    data={**user_input, CONF_TOKEN: token},
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-prompt for the password; the username and server are kept."""
        assert self._reauth_entry is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            candidate = {**self._reauth_entry.data, **user_input}
            token, error = await self._async_try_login(candidate)
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    self._reauth_entry,
                    data={**candidate, CONF_TOKEN: token},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={
                CONF_USERNAME: self._reauth_entry.data[CONF_USERNAME]
            },
            errors=errors,
        )

    async def _async_try_login(
        self, user_input: Mapping[str, Any]
    ) -> tuple[str | None, str | None]:
        """Return (token, error_key); exactly one of the two is set."""
        client = ShinerClient(
            async_get_clientsession(self.hass),
            user_input[CONF_USERNAME],
            user_input[CONF_PASSWORD],
            base_url=user_input.get(CONF_BASE_URL, DEFAULT_BASE_URL),
        )
        try:
            return await client.async_login(), None
        except ShinerCaptchaRequired:
            return None, "captcha_required"
        except ShinerAuthError:
            return None, "invalid_auth"
        except ShinerConnectionError:
            return None, "cannot_connect"
        except ShinerError:
            _LOGGER.exception("Unexpected error talking to the Shiner API")
            return None, "unknown"

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return GrowattShinerOptionsFlow()


class GrowattShinerOptionsFlow(OptionsFlow):
    """Just the poll interval, which is the one knob worth exposing."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        current = self.config_entry.options.get(
            CONF_SCAN_INTERVAL, int(DEFAULT_SCAN_INTERVAL.total_seconds())
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL_SECONDS,
                            max=3600,
                            step=30,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                }
            ),
        )
