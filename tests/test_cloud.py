"""Bluetti cloud account: sign-in and the Account sensor."""

import time

import pytest
from homeassistant.components.application_credentials import (
    ClientCredential,
    async_import_client_credential,
)
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.bluetti_local.cloud import (
    CLIENT_ID,
    CLIENT_SECRET,
    CLOUD_UNIQUE_ID,
    DEVICES_PATH,
    GATEWAY,
    SSO,
)
from custom_components.bluetti_local.const import DOMAIN
from custom_components.bluetti_local.diagnostics import async_get_config_entry_diagnostics

DEVICES_URL = f"{GATEWAY}{DEVICES_PATH}"
TOKEN_URL = f"{SSO}/oauth2/token"
SENSOR = "sensor.bluetti_cloud_cloud_account"
DEVICE = {
    "sn": "2606110240670",
    "model": "EL300",
    "name": "Elite 300",
    "online": "1",
    "stateList": [
        {"fnCode": "SetCtrlWorkMode", "fnName": "Working mode", "fnValue": "4", "fnType": "enum"},
        {"fnCode": "SOC", "fnName": "Battery", "fnValue": "85", "fnType": "int"},
    ],
}


def _token(**extra):
    return {
        "access_token": "abc",
        "refresh_token": "def",
        "token_type": "bearer",
        "expires_in": 3600,
        "expires_at": time.time() + 3600,
        **extra,
    }


@pytest.fixture
async def credential(hass):
    assert await async_setup_component(hass, "application_credentials", {})
    await async_import_client_credential(
        hass, DOMAIN, ClientCredential(CLIENT_ID, CLIENT_SECRET), DOMAIN
    )


def _entry(hass, **token):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bluetti cloud account",
        unique_id=CLOUD_UNIQUE_ID,
        version=1,
        minor_version=3,
        data={"auth_implementation": DOMAIN, "token": _token(**token)},
    )
    entry.add_to_hass(hass)
    return entry


async def test_sign_in_flow(
    hass, hass_client_no_auth, aioclient_mock, current_request_with_host
):
    assert await async_setup_component(hass, "application_credentials", {})
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert r["type"] is FlowResultType.MENU
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "cloud"})
    assert r["type"] is FlowResultType.EXTERNAL_STEP
    assert r["url"].startswith(f"{SSO}/oauth2/grant?")
    assert f"client_id={CLIENT_ID}" in r["url"]

    state = config_entry_oauth2_flow._encode_jwt(
        hass,
        {"flow_id": r["flow_id"], "redirect_uri": "https://example.com/auth/external/callback"},
    )
    client = await hass_client_no_auth()
    resp = await client.get(f"/auth/external/callback?code=xyz&state={state}")
    assert resp.status == 200

    aioclient_mock.post(TOKEN_URL, json={"access_token": "abc", "refresh_token": "def", "expires_in": 3600})
    aioclient_mock.get(DEVICES_URL, json={"msgId": "1", "msgCode": 0, "data": [DEVICE]})
    r = await hass.config_entries.flow.async_configure(r["flow_id"])
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == "Bluetti cloud account"
    await hass.async_block_till_done()

    state = hass.states.get(SENSOR)
    assert state.state == "1"
    assert state.attributes["devices"] == [
        {"serial": "2606110240670", "model": "EL300", "name": "Elite 300", "online": "1", "readings": 2}
    ]
    assert state.attributes["last_error"] is None
    # The token is sent as Bluetti's own integration sends it.
    headers = aioclient_mock.mock_calls[-1][3]
    assert headers["Authorization"] == "abc" and headers["x-os"] == "open"


async def test_only_one_cloud_account(hass, credential):
    _entry(hass)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"next_step_id": "cloud"})
    assert r["type"] is FlowResultType.ABORT and r["reason"] == "already_configured"


async def test_cloud_error_shown_on_sensor(hass, credential, aioclient_mock):
    aioclient_mock.get(DEVICES_URL, json={"msgId": "1", "msgCode": 500, "data": None})
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(SENSOR)
    assert state.state == "unknown"
    assert state.attributes["last_error"] == "The Bluetti cloud answered with code 500"


async def test_host_from_token_is_used(hass, credential, aioclient_mock):
    aioclient_mock.get(
        f"https://eu.example.com{DEVICES_PATH}",
        json={"msgId": "1", "msgCode": 0, "data": [DEVICE, {**DEVICE, "sn": "X"}]},
    )
    entry = _entry(hass, host="https://eu.example.com")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "2"


async def test_rejected_token_asks_to_sign_in_again(hass, credential, aioclient_mock):
    aioclient_mock.get(DEVICES_URL, json={"msgId": "1", "msgCode": 805, "data": None})
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["handler"] for f in flows if f["context"]["source"] == SOURCE_REAUTH] == [DOMAIN]


async def test_cloud_diagnostics_list_readings_without_token(hass, credential, aioclient_mock):
    aioclient_mock.get(DEVICES_URL, json={"msgId": "1", "msgCode": 0, "data": [DEVICE]})
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["devices"][0]["stateList"][0]["fnCode"] == "SetCtrlWorkMode"
    assert "abc" not in str(diag)


async def test_cloud_entry_unloads(hass, credential, aioclient_mock):
    aioclient_mock.get(DEVICES_URL, json={"msgId": "1", "msgCode": 0, "data": []})
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "0"
    assert await hass.config_entries.async_unload(entry.entry_id)
