"""Tests against a mocked tado cloud."""

from datetime import timedelta
import time

import pytest
from homeassistant import config_entries
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

AUTH = "https://login.tado.com/oauth2"
API = "https://my.tado.com/api/v2"
PUT = f"{API}/homes/1/presenceLock"
TOKEN = {"access_token": "a", "refresh_token": "new", "expires_in": 3599}
D = "tado_presence"


def puts(mock):
    return [c[2]["homePresence"] for c in mock.mock_calls if c[0].upper() == "PUT"]


async def advance(hass, freezer, **kw):
    await hass.async_block_till_done()  # deliver state changes before time moves
    freezer.tick(timedelta(**kw))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
async def entry(hass, aioclient_mock, freezer):
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=204)
    hass.states.async_set("person.a", "home")
    hass.states.async_set("person.b", "not_home")
    e = MockConfigEntry(
        domain=D,
        unique_id="1",
        data={"home_id": "1", "refresh_token": "old", "token_time": time.time()},
        options={"persons": ["person.a", "person.b"], "away_delay": 10, "home_delay": 0},
    )
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, seconds=2)
    return e


async def test_transitions(hass, entry, aioclient_mock, freezer):
    assert puts(aioclient_mock) == ["HOME"]
    assert entry.data["refresh_token"] == "new"
    assert hass.states.get("sensor.tado_presence_sent").state == "home"
    # short trip: no call
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, minutes=5)
    hass.states.async_set("person.a", "home")
    await advance(hass, freezer, minutes=30)
    assert puts(aioclient_mock) == ["HOME"]
    # phone lost: no call
    hass.states.async_set("person.a", "unknown")
    await advance(hass, freezer, hours=2)
    assert puts(aioclient_mock) == ["HOME"]
    # really away (in another zone), then zone hopping
    hass.states.async_set("person.a", "Work")
    await advance(hass, freezer, minutes=11)
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, minutes=11)
    assert puts(aioclient_mock) == ["HOME", "AWAY"]
    hass.states.async_set("person.b", "home")
    await advance(hass, freezer, seconds=2)
    hass.states.async_set("person.a", "home")
    await advance(hass, freezer, minutes=11)
    assert puts(aioclient_mock) == ["HOME", "AWAY", "HOME"]


async def test_reload_makes_no_call(hass, entry, aioclient_mock, freezer):
    n = len(aioclient_mock.mock_calls)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await advance(hass, freezer, hours=1)
    assert len(aioclient_mock.mock_calls) == n
    assert hass.states.get("sensor.tado_presence_sent").attributes["api_calls_24h"] == 1


@pytest.mark.parametrize("status", [500, 429])
async def test_outage_bounded_then_recovers(hass, entry, aioclient_mock, freezer, status):
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=status)
    hass.states.async_set("person.a", "not_home")
    for _ in range(24 * 6):
        await advance(hass, freezer, minutes=10)
    assert 10 < len(puts(aioclient_mock)) <= 40
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=204)
    for _ in range(8):
        await advance(hass, freezer, minutes=10)
    assert puts(aioclient_mock) == ["AWAY"]


async def test_cap_and_button(hass, entry, aioclient_mock, freezer):
    async def press():
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.tado_presence_sync_now"}, blocking=True
        )

    for _ in range(39):
        await press()
    with pytest.raises(HomeAssistantError):
        await press()
    assert len(puts(aioclient_mock)) == 40
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, hours=12)
    assert len(puts(aioclient_mock)) == 40
    await advance(hass, freezer, hours=13)
    assert puts(aioclient_mock)[40:] == ["AWAY"]


async def test_keepalive(hass, entry, aioclient_mock, freezer):
    n = len(aioclient_mock.mock_calls)
    for _ in range(60):
        await advance(hass, freezer, hours=12, seconds=1)
    new = aioclient_mock.mock_calls[n:]
    assert 3 <= len(new) <= 5
    assert all("login.tado.com" in str(c[1]) for c in new)


async def test_expired_login_reauth(hass, entry, aioclient_mock, freezer):
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token", status=400, json={"error": "invalid_grant"})
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, hours=2)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=204)
    fid = flows[0]["flow_id"]
    r = await hass.config_entries.flow.async_configure(fid, {})
    assert r["step_id"] == "login"
    r = await hass.config_entries.flow.async_configure(fid, {})
    assert r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    await advance(hass, freezer, minutes=11)
    assert puts(aioclient_mock) == ["AWAY"]


async def press(hass, name):
    await hass.services.async_call(
        "button", "press", {"entity_id": f"button.tado_presence_{name}"}, blocking=True
    )


def override(hass):
    return hass.states.get("sensor.tado_presence_sent").attributes["manual_override"]


async def test_manual_away_while_home(hass, entry, aioclient_mock, freezer):
    await press(hass, "set_away")
    assert override(hass)
    await advance(hass, freezer, hours=5)
    hass.states.async_set("person.a", "unknown")
    await advance(hass, freezer, hours=1)
    hass.states.async_set("person.a", "home")
    await advance(hass, freezer, hours=1)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await advance(hass, freezer, hours=1)
    assert override(hass)
    assert puts(aioclient_mock) == ["HOME", "AWAY"]
    # leaving matches the choice, so coming back is automatic again
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, hours=1)
    assert not override(hass)
    assert puts(aioclient_mock) == ["HOME", "AWAY"]
    hass.states.async_set("person.a", "home")
    await advance(hass, freezer, seconds=2)
    assert puts(aioclient_mock) == ["HOME", "AWAY", "HOME"]


async def test_manual_home_before_arriving(hass, entry, aioclient_mock, freezer):
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, minutes=11)
    await press(hass, "set_home")
    await advance(hass, freezer, hours=1)
    hass.states.async_set("person.a", "home")
    await advance(hass, freezer, hours=1)
    assert puts(aioclient_mock) == ["HOME", "AWAY", "HOME"]
    hass.states.async_set("person.a", "not_home")
    await advance(hass, freezer, minutes=11)
    assert puts(aioclient_mock) == ["HOME", "AWAY", "HOME", "AWAY"]


async def test_sync_now_ends_manual(hass, entry, aioclient_mock, freezer):
    await press(hass, "set_away")
    await press(hass, "sync_now")
    assert not override(hass)
    await advance(hass, freezer, hours=1)
    assert puts(aioclient_mock) == ["HOME", "AWAY", "HOME"]


async def test_failed_manual_returns_to_automatic(hass, entry, aioclient_mock, freezer):
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=500)
    with pytest.raises(HomeAssistantError):
        await press(hass, "set_away")
    assert not override(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=204)
    await advance(hass, freezer, minutes=2)
    assert puts(aioclient_mock) == ["HOME"]


def mock_login(mock):
    mock.post(
        f"{AUTH}/device_authorize",
        json={"device_code": "d", "user_code": "U", "verification_uri_complete": "http://x"},
    )
    mock.get(f"{API}/me", json={"homes": [{"id": 1, "name": "Flat"}]})


async def test_setup_and_options(hass, aioclient_mock):
    mock_login(aioclient_mock)
    aioclient_mock.post(f"{AUTH}/token", status=400, json={"error": "authorization_pending"})
    hass.states.async_set("person.a", "home")
    flow = hass.config_entries.flow
    r = await flow.async_init(D, context={"source": config_entries.SOURCE_USER})
    assert r["step_id"] == "login"
    r = await flow.async_configure(r["flow_id"], {})
    assert r["errors"] == {"base": "not_approved"}
    aioclient_mock.clear_requests()
    mock_login(aioclient_mock)
    aioclient_mock.post(f"{AUTH}/token", json=TOKEN)
    aioclient_mock.put(PUT, status=204)
    r = await flow.async_configure(r["flow_id"], {})
    assert r["step_id"] == "settings"
    r = await flow.async_configure(
        r["flow_id"],
        {"home_id": "1", "persons": ["person.a"], "away_delay": 10, "home_delay": 0},
    )
    assert r["type"] == "create_entry"
    await hass.async_block_till_done()
    e = r["result"]
    o = await hass.config_entries.options.async_init(e.entry_id)
    o = await hass.config_entries.options.async_configure(
        o["flow_id"], {"persons": ["person.a"], "away_delay": 3, "home_delay": 1}
    )
    await hass.async_block_till_done()
    assert o["type"] == "create_entry" and e.options["away_delay"] == 3
    assert e.state is config_entries.ConfigEntryState.LOADED
