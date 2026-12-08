"""Setup, re-login and options dialogs."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import time
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TadoAuthError, TadoAuthPending, TadoClient, TadoError, TadoRateLimited
from .const import (
    CONF_AWAY_DELAY,
    CONF_HOME_DELAY,
    CONF_HOME_ID,
    CONF_PERSONS,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_TIME,
    DEFAULT_AWAY_DELAY,
    DEFAULT_HOME_DELAY,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

MINUTES = vol.All(
    selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0, max=240, step=1, unit_of_measurement="min", mode="box"
        )
    ),
    vol.Coerce(int),
)
SETTINGS = {
    vol.Required(CONF_PERSONS): vol.All(
        selector.EntitySelector(
            selector.EntitySelectorConfig(domain="person", multiple=True)
        ),
        vol.Length(min=1),
    ),
    vol.Required(CONF_AWAY_DELAY, default=DEFAULT_AWAY_DELAY): MINUTES,
    vol.Required(CONF_HOME_DELAY, default=DEFAULT_HOME_DELAY): MINUTES,
}


class TadoPresenceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Log in to tado and choose whose presence to use."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise."""
        self._client: TadoClient | None = None
        self._login: dict[str, Any] | None = None
        self._logged_in = False
        self._homes: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options dialog."""
        return OptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start."""
        return await self.async_step_login()

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle an expired login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait for the user, as the login link is only valid for minutes."""
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_login()

    async def async_step_login(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the login link, then check that it was approved."""
        errors: dict[str, str] = {}
        if self._client is None:
            self._client = TadoClient(async_get_clientsession(self.hass))

        if user_input is not None and self._login:
            try:
                if not self._logged_in:
                    await self._client.finish_login(self._login["device_code"])
                    self._logged_in = True
                self._homes = await self._client.get_homes()
            except TadoAuthPending:
                errors["base"] = "not_approved"
            except TadoAuthError:
                errors["base"] = "login_expired"
                self._login = None
                self._logged_in = False
            except TadoRateLimited:
                errors["base"] = "rate_limited"
            except TadoError as err:
                _LOGGER.warning("tado login failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                return await self._login_done()

        if self._login is None:
            try:
                self._login = await self._client.start_login()
            except TadoError as err:
                _LOGGER.warning("Could not start tado login: %s", err)
                return self.async_abort(reason="cannot_connect")

        return self.async_show_form(
            step_id="login",
            errors=errors,
            description_placeholders={
                "url": self._login["verification_uri_complete"],
                "code": self._login["user_code"],
            },
        )

    def _token_data(self) -> dict[str, Any]:
        return {
            CONF_REFRESH_TOKEN: self._client.refresh_token,
            CONF_TOKEN_TIME: time.time(),
        }

    async def _login_done(self) -> ConfigFlowResult:
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            if entry.data[CONF_HOME_ID] not in self._homes:
                return self.async_abort(reason="wrong_account")
            return self.async_update_reload_and_abort(
                entry, data_updates=self._token_data()
            )
        if not self._homes:
            return self.async_abort(reason="no_homes")
        return await self.async_step_settings()

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose home, persons and delays."""
        if user_input is not None:
            home_id = user_input.pop(CONF_HOME_ID)
            await self.async_set_unique_id(home_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Tado {self._homes[home_id]}",
                data={CONF_HOME_ID: home_id, **self._token_data()},
                options=user_input,
            )
        return self.async_show_form(
            step_id="settings",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOME_ID, default=next(iter(self._homes))): vol.In(
                        self._homes
                    ),
                    **SETTINGS,
                }
            ),
        )


class OptionsFlow(OptionsFlowWithReload):
    """Change persons and delays."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the form."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(SETTINGS), self.config_entry.options
            ),
        )
