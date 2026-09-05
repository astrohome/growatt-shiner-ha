"""Minimal async client for the Growatt "Shiner" web API.

Reverse engineered from the Vue app served at https://shiner-us.growatt.com.
Deliberately free of Home Assistant imports so it can be exercised standalone.

Auth flow, as performed by the browser:

  1. ``GET  /web/v1/auth/login``  -> ``{"data": {"key": "<16 chars>"}}``
  2. ``POST /web/v1/auth/login``  with::

        username       the account name
        password       SHA1(server_key + SHA1(plaintext))
        us_authorize   see us_authorize()
        expire_minutes token lifetime; the web UI sends 43200 for "remember me"

  3. The token comes back in the ``authorization`` *response header*, not in the
     body, already carrying its ``Bearer `` prefix.  It is replayed verbatim in
     the ``Authorization`` request header.  The web app re-reads that header on
     every response, so the server can rotate the token mid-session; this client
     does the same.

The captcha the login page shows is *not* enforced by the server for a first
attempt, so unattended re-authentication works.  It can start being demanded
after repeated failures, which surfaces as ShinerCaptchaRequired.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any

import aiohttp
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_LOGGER = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://shiner-us.growatt.com"

# Hardcoded in the login bundle; not account specific.
_AES_KEY = b"VidaGrid&Growatt"
_AES_IV = b"Growatt&Password"

# 30 days -- what the web UI asks for when "remember me" is ticked.
TOKEN_TTL_MINUTES = 43200

# The web app sends a browser UA; the CDN in front of the API 404s some
# requests that do not look like they came from a browser.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


class ShinerError(Exception):
    """Base error for this client."""


class ShinerAuthError(ShinerError):
    """Credentials were rejected."""


class ShinerCaptchaRequired(ShinerAuthError):
    """The server now insists on a captcha, which we cannot solve headlessly."""


class ShinerConnectionError(ShinerError):
    """The API could not be reached."""


def _sha1(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def hashed_password(login_key: str, password: str) -> str:
    """Build the ``password`` field: SHA1(server_key + SHA1(password))."""
    return _sha1(login_key + _sha1(password))


def us_authorize(password: str) -> str:
    """Build the ``us_authorize`` field.

    The bundle encrypts the password with aes-js in CFB mode, passing a segment
    size equal to the length of the password, so the plaintext is exactly one
    segment and the shift register is never advanced.  That reduces CFB to a
    XOR against E(IV).

    aes-js only ever produces 16 keystream bytes per segment, so for passwords
    longer than 16 characters its inner loop reads past the end of the keystream,
    XORs against ``undefined`` (i.e. 0) and leaves those bytes in the clear.  We
    reproduce that quirk, because the server validates the result.

    ``Buffer.alloc(password.length)`` sizes the buffer in UTF-16 code units while
    ``.write()`` fills it with UTF-8, so an over-long encoding gets truncated;
    mirrored here for non-ASCII passwords.
    """
    raw = password.encode("utf-8")[: len(password)]
    encryptor = Cipher(algorithms.AES(_AES_KEY), modes.ECB()).encryptor()
    keystream = encryptor.update(_AES_IV) + encryptor.finalize()
    out = bytes(
        byte ^ keystream[i] if i < len(keystream) else byte
        for i, byte in enumerate(raw)
    )
    return out.hex()


class ShinerClient:
    """Talks to the Shiner web API, refreshing its token when it lapses."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        token: str | None = None,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._login_lock = asyncio.Lock()

    @property
    def token(self) -> str | None:
        """The current bearer token, worth persisting between restarts."""
        return self._token

    async def async_login(self) -> str:
        """Authenticate and cache a token."""
        async with self._login_lock:
            key_payload = await self._request("GET", "/v1/auth/login", auth=False)
            login_key = key_payload["key"]

            body = {
                "username": self._username,
                "password": hashed_password(login_key, self._password),
                "us_authorize": us_authorize(self._password),
                "expire_minutes": TOKEN_TTL_MINUTES,
            }
            # The token arrives as a response header, which _request() picks up.
            self._token = None
            data = await self._request("POST", "/v1/auth/login", json=body, auth=False)

            if not self._token:
                # Fall back to the body on the chance a future version moves it.
                self._token = _find_token(data)
            if not self._token:
                raise ShinerAuthError(
                    "login was accepted but no token came back; the API may have changed"
                )

            _LOGGER.debug("Obtained a new Shiner token for %s", self._username)
            return self._token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: Any | None = None,
        auth: bool = True,
        _retry: bool = True,
    ) -> Any:
        if auth and self._token is None:
            await self.async_login()

        headers = {"User-Agent": _UA, "Referer": f"{self._base_url}/"}
        if auth and self._token:
            headers["Authorization"] = self._token

        url = f"{self._base_url}/web{path}"
        try:
            async with self._session.request(
                method,
                url,
                json=json,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=60),
            ) as response:
                if response.status == 401 and auth and _retry:
                    # Token lapsed -- get a fresh one and replay the call once.
                    self._token = None
                    await self.async_login()
                    return await self._request(
                        method, path, json=json, auth=auth, _retry=False
                    )
                # The web app refreshes its stored token from this header on
                # every response, so the server is free to rotate it.
                issued = response.headers.get("authorization")
                if issued:
                    self._token = issued

                response.raise_for_status()
                payload = await response.json(content_type=None)
        except aiohttp.ClientError as err:
            raise ShinerConnectionError(f"{method} {path} failed: {err}") from err

        # The API answers HTTP 200 even for failures; the envelope carries the verdict.
        if isinstance(payload, dict) and payload.get("code") not in (0, None):
            msg = str(payload.get("msg") or payload.get("data") or payload)
            upper = msg.upper()
            if "CAPTCHA" in upper:
                raise ShinerCaptchaRequired(msg)
            if any(k in upper for k in ("USER_NOT_FOUND", "PASSWORD", "LOCK", "BAN")):
                raise ShinerAuthError(msg)
            raise ShinerError(f"{method} {path}: {msg}")

        return payload.get("data") if isinstance(payload, dict) else payload

    # -- data endpoints -------------------------------------------------

    async def async_get_overview(self) -> Any:
        """Account-wide totals shown on the landing page."""
        return await self._request("GET", "/v1/plant/overview")

    async def async_get_plant_list(
        self, page: int = 1, per_page: int = 20, name: str = "", filt: str = ""
    ) -> Any:
        return await self._request(
            "GET", f"/v2/plants/{page}/{per_page}?name={name}&filter={filt}"
        )

    async def async_get_plant(self, plant_id: str | int) -> Any:
        return await self._request("GET", f"/v2/plant/{plant_id}/overview")

    async def async_get_site(self, site_id: str | int) -> Any:
        return await self._request("GET", f"/v1/site/{site_id}/overview")

    async def async_get_device(self, serial: str) -> Any:
        """Live inverter readings."""
        return await self._request("GET", f"/v1/inverter/{serial}?lang=en-us")

    async def async_get_battery(self, serial: str) -> Any:
        return await self._request("GET", f"/v1/inverter/{serial}/battery?lang=en-us")

    async def async_get_diagram(self, serial: str) -> Any:
        """Live power-flow figures (PV / grid / load / battery)."""
        return await self._request("GET", f"/v1/inverter/{serial}/diagram")

    async def async_get_alerts(self) -> Any:
        return await self._request("GET", "/v1/inverters/alerts")

    async def async_logout(self) -> None:
        await self._request("POST", "/v1/auth/logout")
        self._token = None


def _find_token(data: Any) -> str | None:
    """Pull the bearer token out of the login response.

    The field name is not something we can pin down without a successful login,
    so accept the handful of spellings these APIs tend to use, at either the top
    level or one level down.
    """
    names = ("authorization", "token", "access_token", "accessToken", "jwt")
    if not isinstance(data, dict):
        return None
    for name in names:
        value = data.get(name)
        if isinstance(value, str) and value:
            return value
    for value in data.values():
        if isinstance(value, dict):
            found = _find_token(value)
            if found:
                return found
    return None
