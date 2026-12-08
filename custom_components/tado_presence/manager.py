"""Decide when tado needs to be told about a presence change."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
import logging
import time

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_HOME, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .api import TadoAuthError, TadoClient, TadoError, TadoRateLimited
from .const import (
    AWAY,
    CONF_AWAY_DELAY,
    CONF_HOME_DELAY,
    CONF_HOME_ID,
    CONF_PERSONS,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_TIME,
    DOMAIN,
    HOME,
    KEEPALIVE_AGE,
    KEEPALIVE_CHECK,
    MAX_CALLS_PER_DAY,
    RETRY_DELAYS,
)

_LOGGER = logging.getLogger(__name__)
DAY = 86400


def get_store(hass: HomeAssistant, entry_id: str) -> Store:
    """Return the store holding the last sent state and recent call times."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


class PresenceManager:
    """Push Home Assistant presence to tado, only when it changes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialise from the config entry."""
        self.hass = hass
        self.entry = entry
        self.last_sent: str | None = None
        self.last_error: str | None = None
        # True while a manual choice differs from the real presence.
        self.manual = False
        self._calls: list[float] = []
        self._failures = 0
        self._not_before = 0.0
        self._pending: str | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._listeners: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()
        self._stopped = False
        self._store = get_store(hass, entry.entry_id)
        self._client = TadoClient(
            async_get_clientsession(hass),
            entry.data[CONF_REFRESH_TOKEN],
            self._save_refresh_token,
            self._count_call,
        )

    async def async_start(self) -> None:
        """Restore state and start listening. Makes no tado calls by itself."""
        if data := await self._store.async_load():
            self.last_sent = data["last_sent"]
            self._calls = data["calls"]
            self.manual = data.get("manual", False)
        self._unsubs = [
            async_track_state_change_event(
                self.hass, self.entry.options[CONF_PERSONS], self._person_changed
            ),
            async_track_time_interval(self.hass, self._keepalive, KEEPALIVE_CHECK),
            # Person states are only reliable once HA has fully started.
            async_at_started(self.hass, self._started),
        ]

    async def async_stop(self) -> None:
        """Stop listening and let a running request finish."""
        self._stopped = True
        for unsub in self._unsubs:
            unsub()
        self._clear_timer()
        # Interrupting a token refresh would lose the rotated refresh token.
        async with self._lock:
            await self._store.async_save(self._data())

    @property
    def calls_24h(self) -> int:
        """Number of tado API calls in the last 24 hours."""
        cutoff = time.time() - DAY
        self._calls = [call for call in self._calls if call > cutoff]
        return len(self._calls)

    def desired(self) -> str | None:
        """Return the wanted presence, or None if it cannot be known."""
        states = [
            state.state if (state := self.hass.states.get(person)) else STATE_UNKNOWN
            for person in self.entry.options[CONF_PERSONS]
        ]
        if STATE_HOME in states:
            return HOME
        # Never turn the heating down just because a phone stopped reporting.
        if not states or STATE_UNKNOWN in states or STATE_UNAVAILABLE in states:
            return None
        return AWAY

    @callback
    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call listener whenever the status changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def _notify(self) -> None:
        for listener in self._listeners:
            listener()

    def _data(self) -> dict:
        return {
            "last_sent": self.last_sent,
            "calls": self._calls,
            "manual": self.manual,
        }

    @callback
    def _save_refresh_token(self, token: str) -> None:
        self.hass.config_entries.async_update_entry(
            self.entry,
            data={
                **self.entry.data,
                CONF_REFRESH_TOKEN: token,
                CONF_TOKEN_TIME: time.time(),
            },
        )

    @callback
    def _count_call(self) -> None:
        self._calls.append(time.time())

    @callback
    def _started(self, _hass: HomeAssistant) -> None:
        self._evaluate()

    @callback
    def _person_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._evaluate()

    @callback
    def _clear_timer(self) -> None:
        if self._cancel_timer:
            self._cancel_timer()
        self._cancel_timer = None
        self._pending = None

    @callback
    def _evaluate(self) -> None:
        """Schedule a call if tado is out of date, or cancel a pointless one."""
        if self._stopped or not self.hass.is_running:
            return
        desired = self.desired()
        if self.manual and desired == self.last_sent:
            # Presence caught up with the manual choice: automatic from here on.
            self.manual = False
            self._store.async_delay_save(self._data, 1)
            self._notify()
        if desired is None or desired == self.last_sent or self.manual:
            self._clear_timer()
            return
        if desired == self._pending:
            return
        self._clear_timer()
        self._pending = desired
        option = CONF_AWAY_DELAY if desired == AWAY else CONF_HOME_DELAY
        delay = max(
            self.entry.options[option] * 60, self._not_before - time.time(), 0
        )
        self._cancel_timer = async_call_later(self.hass, delay, self._timer_fired)

    async def _timer_fired(self, _now: datetime) -> None:
        self._cancel_timer = None
        async with self._lock:
            desired = self.desired()
            if (
                not self._stopped
                and desired is not None
                and desired == self._pending
                and desired != self.last_sent
            ):
                await self._send(desired)
            self._pending = None
        # Presence may have changed while sending, or a retry may be needed.
        self._evaluate()

    async def _send(self, presence: str, manual: bool = False) -> bool:
        """Make one attempt to set presence. Caller holds the lock."""
        if self.calls_24h >= MAX_CALLS_PER_DAY:
            self._not_before = self._calls[0] + DAY + 1
            self._fail(f"Own limit of {MAX_CALLS_PER_DAY} calls in 24 hours reached")
            return False
        ok = False
        try:
            await self._client.set_presence(self.entry.data[CONF_HOME_ID], presence)
        except TadoAuthError as err:
            self._not_before = time.time() + DAY
            self._fail(f"Login expired: {err}")
            self.entry.async_start_reauth(self.hass)
        except TadoRateLimited as err:
            self._not_before = time.time() + max(err.retry_after or 0, 3600)
            self._fail(str(err))
        except TadoError as err:
            delay = RETRY_DELAYS[min(self._failures, len(RETRY_DELAYS) - 1)]
            self._failures += 1
            self._not_before = time.time() + delay
            # tado may have applied it even though the reply got lost.
            self.last_sent = None
            self.manual = False
            self._fail(str(err))
        else:
            ok = True
            self._failures = 0
            self._not_before = 0.0
            self.last_sent = presence
            self.manual = manual
            self.last_error = None
            _LOGGER.info("Set tado to %s", presence)
        await self._store.async_save(self._data())
        self._notify()
        return ok

    @callback
    def _fail(self, message: str) -> None:
        if message != self.last_error:
            _LOGGER.warning("Could not update tado: %s", message)
        self.last_error = message
        self._notify()

    async def async_send_now(self, presence: str | None = None) -> None:
        """Send a manual choice, or the real presence if none is given."""
        async with self._lock:
            desired = self.desired()
            if presence is None:
                if desired is None:
                    raise HomeAssistantError(
                        "Presence of the selected persons is unknown"
                    )
                presence = desired
            self._clear_timer()
            ok = await self._send(presence, manual=presence != desired)
        self._evaluate()
        if not ok:
            raise HomeAssistantError(f"Could not update tado: {self.last_error}")

    async def _keepalive(self, _now: datetime) -> None:
        """Renew the login during long quiet periods such as holidays."""
        async with self._lock:
            age = time.time() - self.entry.data[CONF_TOKEN_TIME]
            if self._stopped or age < KEEPALIVE_AGE.total_seconds():
                return
            try:
                await self._client.refresh()
            except TadoAuthError as err:
                self._fail(f"Login expired: {err}")
                self.entry.async_start_reauth(self.hass)
            except TadoError as err:
                _LOGGER.debug("Token renewal failed, will try again later: %s", err)
