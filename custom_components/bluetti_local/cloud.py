"""Bluetti cloud account: sign-in check.

For now this only signs in to the Bluetti cloud and lists the devices the
account holds, to show whether cloud fallback can work. It reads nothing from
the devices and changes nothing.

Server details are the ones Bluetti publishes in its own Home Assistant
integration (bluetti-official/bluetti-home-assistant, MIT licence), so the
cloud sees the same client it already serves.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from aiohttp import ClientError, ClientResponseError

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

_LOGGER = logging.getLogger(__name__)

SSO = "https://sso.bluettipower.com"
GATEWAY = "https://gw.bluettipower.com"
DEVICES_PATH = "/api/bluiotdata/ha/v2/devices"
CLIENT_ID = "HomeAssistant"
CLIENT_SECRET = "SG9tZUFzc2lzdGFudA=="
APP_KEY = "19974C15BCCBC91B21A8BA71BF5"
# Version of Bluetti's integration these details come from (upstream commit f2733a4).
UPSTREAM_VERSION = "1.0.6"
# Bluetti's answer codes for a token it no longer accepts.
TOKEN_REJECTED = frozenset({800, 805})

CLOUD_UNIQUE_ID = "bluetti_cloud_account"
UPDATE_MINUTES = 10


def is_cloud_entry(entry: ConfigEntry) -> bool:
    return "token" in entry.data


class CloudAccount(DataUpdateCoordinator[list[dict[str, Any]]]):
    """Signs in with the stored token and lists the account's devices."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        oauth: config_entry_oauth2_flow.OAuth2Session,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Bluetti cloud account",
            update_interval=timedelta(minutes=UPDATE_MINUTES),
        )
        self.oauth = oauth

    async def _async_update_data(self) -> list[dict[str, Any]]:
        try:
            await self.oauth.async_ensure_token_valid()
        except ClientResponseError as err:
            if 400 <= err.status < 500:
                raise ConfigEntryAuthFailed("Bluetti refused the saved sign-in") from err
            raise UpdateFailed(f"Couldn't renew the sign-in: {err}") from err
        except ClientError as err:
            raise UpdateFailed(f"Couldn't renew the sign-in: {err}") from err

        token = self.oauth.token
        host = token.get("host") or GATEWAY
        headers = {
            "Authorization": token["access_token"],
            "x-os": "open",
            "x-app-key": APP_KEY,
            "x-app-ver": UPSTREAM_VERSION,
        }
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(f"{host}{DEVICES_PATH}", headers=headers) as resp:
                if resp.status in (401, 403):
                    raise ConfigEntryAuthFailed("Bluetti refused the saved sign-in")
                resp.raise_for_status()
                body = await resp.json(content_type=None)
        except ClientError as err:
            raise UpdateFailed(f"Couldn't reach the Bluetti cloud: {err}") from err

        code = body.get("msgCode") if isinstance(body, dict) else None
        if code in TOKEN_REJECTED:
            raise ConfigEntryAuthFailed("Bluetti refused the saved sign-in")
        if code != 0:
            raise UpdateFailed(f"The Bluetti cloud answered with code {code}")
        devices = body.get("data") or []
        if not isinstance(devices, list):
            raise UpdateFailed("The Bluetti cloud sent a device list it couldn't read")
        return devices


async def async_setup_cloud(hass: HomeAssistant, entry: ConfigEntry) -> CloudAccount:
    implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(
        hass, entry
    )
    oauth = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)
    account = CloudAccount(hass, entry, oauth)
    # Set up even if the list can't be fetched, so the Account sensor can show why.
    # A refused sign-in still asks to sign in again.
    await account.async_refresh()
    return account
