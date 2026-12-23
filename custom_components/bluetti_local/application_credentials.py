"""Bluetti cloud sign-in server."""

from homeassistant.components.application_credentials import AuthorizationServer
from homeassistant.core import HomeAssistant

from .cloud import SSO


async def async_get_authorization_server(hass: HomeAssistant) -> AuthorizationServer:
    return AuthorizationServer(
        authorize_url=f"{SSO}/oauth2/grant",
        token_url=f"{SSO}/oauth2/token",
    )
