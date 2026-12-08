"""Minimal tado cloud client: log in, list homes, set presence."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import time
from typing import Any

import aiohttp

AUTH_URL = "https://login.tado.com/oauth2"
API_URL = "https://my.tado.com/api/v2"
# Public client id that tado publishes for third-party device-code logins.
CLIENT_ID = "1bb50063-6b0c-4d11-bd99-387f4a91cc46"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
TIMEOUT = aiohttp.ClientTimeout(total=30)


class TadoError(Exception):
    """A request failed."""


class TadoAuthError(TadoError):
    """The login is no longer valid."""


class TadoAuthPending(TadoError):
    """The user has not approved the login yet."""


class TadoRateLimited(TadoError):
    """The daily tado quota is used up."""

    def __init__(self, retry_after: int | None) -> None:
        """Store how long tado asked us to wait, if it did."""
        super().__init__("tado's daily API limit is used up")
        self.retry_after = retry_after


class TadoClient:
    """Talk to the tado cloud."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
        on_api_call: Callable[[], None] | None = None,
    ) -> None:
        """Initialise; the callbacks persist token rotation and count calls."""
        self._session = session
        self.refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._on_api_call = on_api_call
        self._access_token: str | None = None
        self._expires = 0.0
        self._token_lock = asyncio.Lock()

    async def _auth_post(self, path: str, data: dict[str, str]) -> dict[str, Any]:
        try:
            async with self._session.post(
                f"{AUTH_URL}/{path}",
                data={"client_id": CLIENT_ID, **data},
                timeout=TIMEOUT,
            ) as resp:
                if resp.status == 200:
                    return await resp.json(content_type=None)
                try:
                    body = await resp.json(content_type=None)
                except ValueError:
                    body = None
                error = body.get("error") if isinstance(body, dict) else None
                status = resp.status
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise TadoError(f"Cannot reach tado login: {err!r}") from err
        if error in ("authorization_pending", "slow_down"):
            raise TadoAuthPending(error)
        if error in ("invalid_grant", "expired_token", "access_denied") or (
            error == "invalid_request" and "device_code" in data
        ):
            raise TadoAuthError(error)
        raise TadoError(f"tado login returned HTTP {status} ({error})")

    async def start_login(self) -> dict[str, Any]:
        """Request a device code for the user to approve in a browser."""
        return await self._auth_post("device_authorize", {"scope": "offline_access"})

    async def finish_login(self, device_code: str) -> None:
        """Exchange an approved device code for tokens."""
        self._store(
            await self._auth_post(
                "token", {"grant_type": DEVICE_GRANT, "device_code": device_code}
            )
        )

    def _store(self, token: dict[str, Any]) -> None:
        self._access_token = token["access_token"]
        self._expires = time.monotonic() + token.get("expires_in", 600) - 30
        # tado revokes the old refresh token on use, so save the new one at once.
        self.refresh_token = token["refresh_token"]
        if self._on_refresh_token:
            self._on_refresh_token(self.refresh_token)

    async def refresh(self) -> None:
        """Renew both tokens."""
        async with self._token_lock:
            await self._refresh()

    async def _refresh(self) -> None:
        if not self.refresh_token:
            raise TadoAuthError("not logged in")
        self._store(
            await self._auth_post(
                "token",
                {"grant_type": "refresh_token", "refresh_token": self.refresh_token},
            )
        )

    async def _request(
        self, method: str, path: str, json: dict[str, Any] | None = None
    ) -> Any:
        for attempt in range(2):
            async with self._token_lock:
                if not self._access_token or time.monotonic() >= self._expires:
                    await self._refresh()
                token = self._access_token
            if self._on_api_call:
                self._on_api_call()
            try:
                async with self._session.request(
                    method,
                    f"{API_URL}/{path}",
                    json=json,
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=TIMEOUT,
                ) as resp:
                    if resp.status == 401:
                        self._access_token = None
                        if attempt == 0:
                            continue
                        raise TadoAuthError("tado rejected a fresh access token")
                    if resp.status == 429:
                        retry = resp.headers.get("Retry-After", "")
                        raise TadoRateLimited(int(retry) if retry.isdigit() else None)
                    if resp.status >= 400:
                        raise TadoError(f"tado returned HTTP {resp.status} for {path}")
                    if resp.status == 204:
                        return None
                    return await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                raise TadoError(f"Cannot reach tado: {err!r}") from err
        return None

    async def get_homes(self) -> dict[str, str]:
        """Return home id -> name for this account."""
        me = await self._request("GET", "me")
        return {str(home["id"]): home["name"] for home in me.get("homes", [])}

    async def set_presence(self, home_id: str, presence: str) -> None:
        """Switch a home to HOME or AWAY."""
        await self._request(
            "PUT", f"homes/{home_id}/presenceLock", {"homePresence": presence}
        )
