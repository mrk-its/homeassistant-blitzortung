"""Tests for the Blitzortung __init__.py module."""

import asyncio
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_NAME,
    STATE_HOME,
    UnitOfLength,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import DATA_DISPATCHER
from homeassistant.helpers.json import json_dumps
from homeassistant.util.unit_conversion import DistanceConverter
from homeassistant.util.unit_system import IMPERIAL_SYSTEM
from pytest_homeassistant.common import MockConfigEntry

from custom_components.blitzortung import BlitzortungCoordinator
from custom_components.blitzortung.const import (
    ATTR_LIGHTNING_AZIMUTH,
    ATTR_LIGHTNING_DISTANCE,
    BINARY_TOPIC_PREFIX,
    CONF_CONFIG_TYPE,
    CONF_IDLE_RESET_TIMEOUT,
    CONF_MAX_TRACKED_LIGHTNINGS,
    CONF_RADIUS,
    CONF_TIME_WINDOW,
    CONFIG_TYPE_COORDINATES,
    DEFAULT_IDLE_RESET_TIMEOUT,
    DEFAULT_MAX_TRACKED_LIGHTNINGS,
    DEFAULT_TIME_WINDOW,
    DOMAIN,
    DONATE_URL,
    RADIUS_MAX,
    RADIUS_MAX_MI,
    TIME_WINDOW_MAX,
)
from custom_components.blitzortung.geohash_utils import MAX_TILES
from custom_components.blitzortung.mqtt import (
    MQTT_CONNECTED,
    MQTT_DISCONNECTED,
    Message,
)

from .common import strike_message


async def test_async_setup_entry_coordinates(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test async_setup_entry for coordinates entry."""
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_coordinates.state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    "error",
    [HomeAssistantError("test error"), OSError("connection refused")],
)
async def test_async_setup_entry_not_ready_coordinates(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
    error: Exception,
) -> None:
    """Test ConfigEntryNotReady is raised when MQTT connection fails."""
    mock_mqtt.return_value.async_connect.side_effect = error

    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_coordinates.state is ConfigEntryState.SETUP_RETRY
    assert not hass.data[DATA_DISPATCHER][MQTT_CONNECTED]
    assert not hass.data[DATA_DISPATCHER][MQTT_DISCONNECTED]
    mock_mqtt.return_value.async_disconnect.assert_awaited()


async def test_async_setup_entry_location_entity(
    hass: HomeAssistant,
    mock_config_entry_location_entity: MockConfigEntry,
    mock_location_entity: str,
    mock_mqtt: MagicMock,
) -> None:
    """Test async_setup_entry for location entity entry."""
    await hass.config_entries.async_setup(mock_config_entry_location_entity.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_location_entity.state is ConfigEntryState.LOADED


async def test_async_setup_entry_not_ready_location_entity_no_coordinates(
    hass: HomeAssistant,
    mock_config_entry_location_entity: MockConfigEntry,
    mock_location_entity: str,
    mock_mqtt: MagicMock,
) -> None:
    """Test ConfigEntryNotReady is raised when location entity has no coordinates."""
    hass.states.async_set(mock_location_entity, STATE_HOME)
    await hass.config_entries.async_setup(mock_config_entry_location_entity.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_location_entity.state is ConfigEntryState.SETUP_RETRY


async def test_async_setup_entry_not_ready_location_entity_mqtt_fails(
    hass: HomeAssistant,
    mock_config_entry_location_entity: MockConfigEntry,
    mock_location_entity: str,
    mock_mqtt: MagicMock,
) -> None:
    """Test ConfigEntryNotReady is raised when MQTT connection fails."""
    mock_mqtt.return_value.async_connect.side_effect = HomeAssistantError("test error")
    await hass.config_entries.async_setup(mock_config_entry_location_entity.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_location_entity.state is ConfigEntryState.SETUP_RETRY
    assert not hass.data[DATA_DISPATCHER][MQTT_CONNECTED]
    assert not hass.data[DATA_DISPATCHER][MQTT_DISCONNECTED]
    mock_mqtt.return_value.async_disconnect.assert_awaited()

    with patch.object(
        BlitzortungCoordinator, "_async_refresh_geohash_subscriptions"
    ) as refresh:
        hass.states.async_set(
            mock_location_entity,
            STATE_HOME,
            {ATTR_LATITUDE: 55.0, ATTR_LONGITUDE: 15.0},
        )
        await hass.async_block_till_done()

    refresh.assert_not_called()


@pytest.mark.parametrize(
    ("lightning_lat", "lightning_lon", "expected_distance", "expected_azimuth"),
    [
        (0.0, 0.0, 0.0, 0),
        (1.0, 0.0, 111.2, 0),
        (0.0, 1.0, 111.2, 90),
        (-1.0, 0.0, 111.2, 180),
        (0.0, -1.0, 111.2, 270),
    ],
)
def test_compute_polar_coords(
    lightning_lat: float,
    lightning_lon: float,
    expected_distance: float,
    expected_azimuth: int,
) -> None:
    """Test compute_polar_coords with various lightning locations."""
    hass = MagicMock()
    coordinator = BlitzortungCoordinator(hass, 0.0, 0.0, None, 100, 500, 600, False)
    lightning = {"lat": lightning_lat, "lon": lightning_lon}
    coordinator.compute_polar_coords(lightning)
    assert lightning[ATTR_LIGHTNING_DISTANCE] == expected_distance
    assert lightning[ATTR_LIGHTNING_AZIMUTH] == expected_azimuth


async def test_migrate_entry_v1_unique_id(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test that migrating from v1 generates the correct unique_id."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_RADIUS: 100,
        },
        options={},
        unique_id="v1-unique-id",
        version=1,
    )
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.unique_id == "50.0-10.0"
    assert config_entry.version == 6
    assert config_entry.data[CONF_CONFIG_TYPE] == CONFIG_TYPE_COORDINATES


async def test_migrate_entry_v2_adds_idle_reset_timeout(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test that migrating from v2 adds idle_reset_timeout with default value."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_NAME: "Test Location"},
        options={
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_RADIUS: 100,
        },
        unique_id="v2-unique-id",
        version=2,
    )
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.unique_id == "50.0-10.0"
    assert config_entry.version == 6
    assert config_entry.data[CONF_CONFIG_TYPE] == CONFIG_TYPE_COORDINATES

    # v2->v3 adds idle_reset_timeout with the default; later migrations rename it,
    # so by v5 the default value is exposed as time_window
    assert config_entry.options[CONF_TIME_WINDOW] == DEFAULT_IDLE_RESET_TIMEOUT
    assert (
        config_entry.options[CONF_MAX_TRACKED_LIGHTNINGS]
        == DEFAULT_MAX_TRACKED_LIGHTNINGS
    )


async def test_migrate_entry_v3_renames_idle_reset_to_time_window(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test that migrating from v3 renames idle_reset_timeout to time_window."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_NAME: "Test Location"},
        options={
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_RADIUS: 100,
            CONF_IDLE_RESET_TIMEOUT: 45,
        },
        unique_id="v3-unique-id",
        version=3,
    )
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.unique_id == "50.0-10.0"
    assert config_entry.version == 6
    assert config_entry.data[CONF_CONFIG_TYPE] == CONFIG_TYPE_COORDINATES

    # idle_reset_timeout value should have been moved to time_window
    assert config_entry.options[CONF_TIME_WINDOW] == 45
    assert CONF_IDLE_RESET_TIMEOUT not in config_entry.options


async def test_migrate_entry_v4_uses_defaults_when_missing(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test that migrating from v4 uses hass config and defaults for missing values."""
    hass.config.latitude = 50.0
    hass.config.longitude = 10.0

    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_NAME: "Test Location"},
        options={},
        unique_id="v4-unique-id",
        version=4,
    )
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.unique_id == "50.0-10.0"
    assert config_entry.version == 6
    assert config_entry.data[CONF_CONFIG_TYPE] == CONFIG_TYPE_COORDINATES

    # Should fall back to hass.config values
    assert config_entry.data[CONF_LATITUDE] == 50.0
    assert config_entry.data[CONF_LONGITUDE] == 10.0

    # Should use defaults
    assert config_entry.options[CONF_RADIUS] == 100
    assert config_entry.options[CONF_TIME_WINDOW] == DEFAULT_TIME_WINDOW
    assert (
        config_entry.options[CONF_MAX_TRACKED_LIGHTNINGS]
        == DEFAULT_MAX_TRACKED_LIGHTNINGS
    )


@pytest.mark.asyncio
async def test_handle_location_entity_change_triggers_refresh(
    hass: HomeAssistant, mock_location_entity: str
) -> None:
    """A significant tracker update should refresh geohash subscriptions."""
    coordinator = BlitzortungCoordinator(
        hass,
        latitude=None,
        longitude=None,
        location_entity=mock_location_entity,
        radius=100,
        max_tracked_lightnings=100,
        time_window_seconds=600,
        server_stats=False,
    )

    coordinator.sensors = [MagicMock(async_write_ha_state=MagicMock())]
    coordinator._async_refresh_geohash_subscriptions = AsyncMock()

    hass.states.async_set(
        mock_location_entity,
        STATE_HOME,
        attributes={ATTR_LATITUDE: 51.0, ATTR_LONGITUDE: 10.0},
    )
    await hass.async_block_till_done()

    coordinator._async_refresh_geohash_subscriptions.assert_awaited_once()
    coordinator.sensors[0].async_write_ha_state.assert_called_once()


async def test_apply_location_entity_state_ignores_jitter(
    hass: HomeAssistant, mock_location_entity: str
) -> None:
    """Movement below the minimum location change should be ignored."""
    coordinator = BlitzortungCoordinator(
        hass,
        latitude=None,
        longitude=None,
        location_entity=mock_location_entity,
        radius=100,
        max_tracked_lightnings=100,
        time_window_seconds=600,
        server_stats=False,
    )

    # Move by a tiny amount that is effectively "jitter".
    hass.states.async_set(
        mock_location_entity,
        STATE_HOME,
        attributes={
            ATTR_LATITUDE: 50.0,
            ATTR_LONGITUDE: 10.0 + (coordinator.min_location_change / 1_000_000),
        },
    )
    await hass.async_block_till_done()

    assert coordinator.latitude == 50.0
    assert coordinator.longitude == 10.0


async def test_apply_location_entity_state_handles_missing_state(
    hass: HomeAssistant, mock_location_entity: str
) -> None:
    """Missing/invalid states should be handled gracefully."""
    coordinator = BlitzortungCoordinator(
        hass,
        latitude=None,
        longitude=None,
        location_entity=mock_location_entity,
        radius=100,
        max_tracked_lightnings=100,
        time_window_seconds=600,
        server_stats=False,
    )

    hass.states.async_set(mock_location_entity, STATE_HOME)
    await hass.async_block_till_done()

    assert coordinator.latitude == 50.0
    assert coordinator.longitude == 10.0


@pytest.mark.asyncio
async def test_refresh_geohash_subscriptions_when_moved(
    hass: HomeAssistant,
) -> None:
    """When overlap changes and connected, MQTT subscriptions are refreshed."""
    coordinator = BlitzortungCoordinator(
        hass,
        latitude=50.0,
        longitude=10.0,
        location_entity=None,
        radius=100,
        max_tracked_lightnings=100,
        time_window_seconds=600,
        server_stats=False,
    )

    unsub_1 = MagicMock()
    coordinator._geohash_unsubscribers = [unsub_1]

    async_subscribe = AsyncMock(return_value=MagicMock())
    coordinator.mqtt_client = MagicMock(
        connected=True,
        async_subscribe=async_subscribe,
    )

    # Move far enough to almost certainly change geohash overlap.
    coordinator.latitude = 52.0
    await coordinator._async_refresh_geohash_subscriptions()

    unsub_1.assert_called_once()
    assert async_subscribe.await_count > 0


async def test_async_setup_entry_imperial_system(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test that radius is converted from miles to km for imperial systems."""
    hass.config.units = IMPERIAL_SYSTEM

    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_coordinates.state is ConfigEntryState.LOADED
    coordinator = mock_config_entry_coordinates.runtime_data
    # 100 miles ≈ 160.9 km
    assert coordinator.radius > 150


async def test_async_update_options_reloads_entry(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test that updating options triggers a reload."""
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry_coordinates.state is ConfigEntryState.LOADED

    # Trigger option update to fire async_update_options
    hass.config_entries.async_update_entry(
        mock_config_entry_coordinates,
        options={
            CONF_RADIUS: 200,
            CONF_MAX_TRACKED_LIGHTNINGS: 500,
            CONF_TIME_WINDOW: 10,
        },
    )
    await hass.async_block_till_done()

    # Entry should still be loaded after reload
    assert mock_config_entry_coordinates.state is ConfigEntryState.LOADED


async def test_async_unload_entry(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test unloading a config entry."""
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry_coordinates.state is ConfigEntryState.LOADED

    await hass.config_entries.async_unload(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_coordinates.state is ConfigEntryState.NOT_LOADED
    mock_mqtt.return_value.async_disconnect.assert_awaited_once()
    assert mock_config_entry_coordinates.update_listeners == []


async def test_async_unload_entry_platforms_fail(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test that a failed platform unload leaves the connection open."""
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    with patch.object(
        hass.config_entries, "async_unload_platforms", return_value=False
    ):
        await hass.config_entries.async_unload(mock_config_entry_coordinates.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry_coordinates.state is ConfigEntryState.FAILED_UNLOAD
    mock_mqtt.return_value.async_disconnect.assert_not_awaited()
    assert mock_config_entry_coordinates.runtime_data.unloading is False

    # The entry stays set up, so its tick timer has to be stopped by hand.
    await mock_config_entry_coordinates.runtime_data.disconnect()


async def test_reload_keeps_single_update_listener(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test that reloading does not accumulate update listeners."""
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    await hass.config_entries.async_reload(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry_coordinates.state is ConfigEntryState.LOADED
    assert len(mock_config_entry_coordinates.update_listeners) == 1


async def test_async_unload_entry_marks_unloading_before_platforms(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
) -> None:
    """Test that the coordinator stops feeding entities before they are removed."""
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()
    coordinator = mock_config_entry_coordinates.runtime_data
    unload_platforms = hass.config_entries.async_unload_platforms
    unloading_seen = []

    async def record_and_unload(*args: Any) -> bool:
        unloading_seen.append(coordinator.unloading)
        return await unload_platforms(*args)

    with patch.object(
        hass.config_entries, "async_unload_platforms", side_effect=record_and_unload
    ):
        await hass.config_entries.async_unload(mock_config_entry_coordinates.entry_id)
        await hass.async_block_till_done()

    assert unloading_seen == [True]


async def test_callbacks_skipped_when_unloading(hass: HomeAssistant) -> None:
    """Test that messages and ticks are dropped while the entry is unloading."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    receiver = MagicMock()
    on_tick = MagicMock()
    coordinator.register_message_receiver(receiver)
    coordinator.register_on_tick(on_tick)
    coordinator.unloading = True

    await coordinator.on_mqtt_message(MagicMock())
    await coordinator._tick()

    receiver.assert_not_called()
    on_tick.assert_not_called()


def test_on_connection_change_updates_sensors(
    hass: HomeAssistant,
) -> None:
    """Test that connection change triggers sensor state update."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    sensor = MagicMock()
    coordinator.sensors.append(sensor)

    coordinator._on_connection_change()

    sensor.async_write_ha_state.assert_called_once()


def test_on_connection_change_skipped_when_unloading(
    hass: HomeAssistant,
) -> None:
    """Test that connection change is ignored when unloading."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.unloading = True
    sensor = MagicMock()
    coordinator.sensors.append(sensor)

    coordinator._on_connection_change()

    sensor.async_write_ha_state.assert_not_called()


async def test_handle_location_entity_change_skipped_when_unloading(
    hass: HomeAssistant,
    mock_location_entity: str,
) -> None:
    """Test that tracker entity changes are ignored when unloading."""
    coordinator = BlitzortungCoordinator(
        hass, None, None, mock_location_entity, 100, 100, 600, False
    )
    coordinator.unloading = True
    coordinator._async_refresh_geohash_subscriptions = AsyncMock()

    hass.states.async_set(
        mock_location_entity,
        STATE_HOME,
        attributes={ATTR_LATITUDE: 55.0, ATTR_LONGITUDE: 15.0},
    )
    await hass.async_block_till_done()

    coordinator._async_refresh_geohash_subscriptions.assert_not_awaited()


async def test_handle_location_entity_change_cancels_pending_refresh(
    hass: HomeAssistant,
    mock_location_entity: str,
) -> None:
    """Test that a pending refresh task is cancelled on rapid location changes."""
    coordinator = BlitzortungCoordinator(
        hass, None, None, mock_location_entity, 100, 100, 600, False
    )
    coordinator._async_refresh_geohash_subscriptions = AsyncMock()

    # Create a non-done pending task mock
    pending_task = MagicMock()
    pending_task.done.return_value = False
    coordinator._pending_refresh_task = pending_task

    hass.states.async_set(
        mock_location_entity,
        STATE_HOME,
        attributes={ATTR_LATITUDE: 55.0, ATTR_LONGITUDE: 15.0},
    )
    await hass.async_block_till_done()

    pending_task.cancel.assert_called_once()


async def test_refresh_geohash_subscriptions_no_coords(
    hass: HomeAssistant,
) -> None:
    """Test that refresh is a no-op when coordinates are None."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.latitude = None
    coordinator.longitude = None

    # Should return without doing anything
    await coordinator._async_refresh_geohash_subscriptions()


async def test_refresh_geohash_subscriptions_same_geohash(
    hass: HomeAssistant,
) -> None:
    """Test that no subscriptions change when geohash overlap is unchanged."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.mqtt_client = MagicMock(connected=True, async_subscribe=AsyncMock())

    # Calling with unchanged coords should be a no-op
    await coordinator._async_refresh_geohash_subscriptions()

    coordinator.mqtt_client.async_subscribe.assert_not_awaited()


async def test_refresh_geohash_subscriptions_unsub_exception(
    hass: HomeAssistant,
) -> None:
    """Test that exceptions during unsubscribe are caught gracefully."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    bad_unsub = MagicMock(side_effect=RuntimeError("already removed"))
    coordinator._geohash_unsubscribers = [bad_unsub]

    coordinator.mqtt_client = MagicMock(
        connected=True,
        async_subscribe=AsyncMock(return_value=MagicMock()),
    )

    # Move far enough to change geohash
    coordinator.latitude = 55.0
    await coordinator._async_refresh_geohash_subscriptions()

    # The bad unsub was called (and the exception was swallowed)
    bad_unsub.assert_called_once()
    assert coordinator.mqtt_client.async_subscribe.await_count > 0


async def test_connect_with_server_stats(
    hass: HomeAssistant,
) -> None:
    """Test that server_stats=True subscribes to $SYS/broker/#."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, True)
    coordinator.mqtt_client = MagicMock(
        async_connect=AsyncMock(),
        async_subscribe=AsyncMock(return_value=MagicMock()),
        async_disconnect=AsyncMock(),
    )

    await coordinator.connect()

    topics = [
        call.args[0] for call in coordinator.mqtt_client.async_subscribe.call_args_list
    ]
    assert any("$SYS/broker/#" in t for t in topics)

    await coordinator.disconnect()


async def test_disconnect_cancels_pending_refresh(
    hass: HomeAssistant,
) -> None:
    """Test that disconnect cancels pending refresh task."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.mqtt_client = MagicMock(
        async_connect=AsyncMock(),
        async_subscribe=AsyncMock(return_value=MagicMock()),
        async_disconnect=AsyncMock(),
    )
    await coordinator.connect()

    pending_task = MagicMock()
    pending_task.done.return_value = False
    coordinator._pending_refresh_task = pending_task

    await coordinator.disconnect()

    pending_task.cancel.assert_called_once()
    assert coordinator._pending_refresh_task is None


def test_on_hello_message_new_version_available(
    hass: HomeAssistant,
) -> None:
    """Test that a hello message with newer version triggers notification."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    payload = json_dumps({"latest_version": "99.0.0"})
    message = Message(
        topic="component/hello",
        payload=payload,
        qos=0,
        retain=False,
    )

    with patch(
        "custom_components.blitzortung.async_create_notification"
    ) as mock_notify:
        coordinator.on_hello_message(message)
        mock_notify.assert_called_once()
        assert "99.0.0" in mock_notify.call_args.kwargs.get(
            "message", mock_notify.call_args[1].get("message", "")
        )


def test_on_hello_message_same_version(
    hass: HomeAssistant,
) -> None:
    """Test that a hello message with same/older version does not notify."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    payload = json_dumps({"latest_version": "0.0.0"})
    message = Message(
        topic="component/hello",
        payload=payload,
        qos=0,
        retain=False,
    )

    with patch(
        "custom_components.blitzortung.async_create_notification"
    ) as mock_notify:
        coordinator.on_hello_message(message)
        mock_notify.assert_not_called()


def test_on_hello_message_custom_message_and_title(
    hass: HomeAssistant,
) -> None:
    """Test that custom message and title from hello payload are used."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    payload = json_dumps(
        {
            "latest_version": "99.0.0",
            "latest_version_message": "Custom update message",
            "latest_version_title": "Custom Title",
        }
    )
    message = Message(
        topic="component/hello",
        payload=payload,
        qos=0,
        retain=False,
    )

    with patch(
        "custom_components.blitzortung.async_create_notification"
    ) as mock_notify:
        coordinator.on_hello_message(message)
        mock_notify.assert_called_once_with(
            title="Custom Title",
            message="Custom update message",
            notification_id="blitzortung_new_version_available",
        )


async def test_on_mqtt_message_lightning_within_radius(
    hass: HomeAssistant,
) -> None:
    """Test that a lightning strike within radius triggers callbacks and sensors."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    sensor = MagicMock()
    coordinator.sensors.append(sensor)

    lightning_cb = AsyncMock()
    coordinator.lightning_callbacks.append(lightning_cb)

    message_cb = MagicMock()
    coordinator.callbacks.append(message_cb)

    message = strike_message(50.01, 10.01)

    await coordinator.on_mqtt_message(message)

    message_cb.assert_called_once_with(message)
    lightning_cb.assert_awaited_once()
    sensor.update_lightning.assert_called_once()


async def test_on_mqtt_message_lightning_outside_radius(
    hass: HomeAssistant,
) -> None:
    """Test if a lightning strike outside radius doesn't trigger lightning callbacks."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    lightning_cb = AsyncMock()
    coordinator.lightning_callbacks.append(lightning_cb)

    # Very far away
    message = strike_message(0.0, 0.0, topic="s/0/0")

    await coordinator.on_mqtt_message(message)

    lightning_cb.assert_not_awaited()


async def test_on_mqtt_message_non_lightning_topic(
    hass: HomeAssistant,
) -> None:
    """Test that non-lightning messages call callbacks but skip lightning logic."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)

    message_cb = MagicMock()
    coordinator.callbacks.append(message_cb)

    message = Message(
        topic="$SYS/broker/clients/connected",
        payload="5",
        qos=0,
        retain=False,
    )

    await coordinator.on_mqtt_message(message)

    message_cb.assert_called_once_with(message)


async def test_on_mqtt_message_decodes_binary_strike(
    hass: HomeAssistant,
) -> None:
    """Test that a binary strike is decoded with float32 noise rounded away."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    lightning_cb = AsyncMock()
    coordinator.lightning_callbacks.append(lightning_cb)

    await coordinator.on_mqtt_message(
        strike_message(50.01, 10.01, 1_730_900_000_123_456_789)
    )

    lightning = lightning_cb.await_args.args[0]
    assert lightning["lat"] == 50.01
    assert lightning["lon"] == 10.01
    assert lightning["time"] == 1_730_900_000_123_456_789


@pytest.mark.parametrize("payload", [b"", b"\x00" * 15, b"\x00" * 17, "text"])
async def test_on_mqtt_message_invalid_binary_payload(
    hass: HomeAssistant,
    payload: bytes | str,
) -> None:
    """Test that a malformed binary payload is skipped without raising."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    lightning_cb = AsyncMock()
    coordinator.lightning_callbacks.append(lightning_cb)

    await coordinator.on_mqtt_message(
        Message(topic="b/1/u/3/3", payload=payload, qos=0, retain=False)
    )

    lightning_cb.assert_not_awaited()


async def test_on_mqtt_message_ignores_json_topic(
    hass: HomeAssistant,
) -> None:
    """Test that the legacy JSON topic no longer produces lightnings."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    lightning_cb = AsyncMock()
    coordinator.lightning_callbacks.append(lightning_cb)

    payload = json_dumps({"lat": 50.01, "lon": 10.01, "time": 1_000_000_000})
    await coordinator.on_mqtt_message(
        Message(topic="blitzortung/1.1/u/3/3", payload=payload, qos=0, retain=False)
    )

    lightning_cb.assert_not_awaited()


async def test_connect_subscribes_to_binary_topics(
    hass: HomeAssistant,
) -> None:
    """Test that connect subscribes to versioned binary strike topics."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.mqtt_client = MagicMock(
        async_connect=AsyncMock(),
        async_subscribe=AsyncMock(return_value=MagicMock()),
        async_disconnect=AsyncMock(),
    )

    await coordinator.connect()

    topics = {
        call.args[0] for call in coordinator.mqtt_client.async_subscribe.call_args_list
    }
    expected = {f"b/1/{'/'.join(code)}/#" for code in coordinator.geohash_overlap}
    assert expected
    assert expected <= topics
    assert not any(t.startswith("blitzortung/1.1") for t in topics)

    await coordinator.disconnect()


async def test_refresh_geohash_subscriptions_binary_topics(
    hass: HomeAssistant,
) -> None:
    """Test that refreshing subscriptions uses versioned binary strike topics."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.mqtt_client = MagicMock(
        connected=True,
        async_subscribe=AsyncMock(return_value=MagicMock()),
    )

    coordinator.latitude = 55.0
    await coordinator._async_refresh_geohash_subscriptions()

    topics = {
        call.args[0] for call in coordinator.mqtt_client.async_subscribe.call_args_list
    }
    assert topics == {f"b/1/{'/'.join(code)}/#" for code in coordinator.geohash_overlap}


async def test_radius_fitted_near_the_pole(hass: HomeAssistant) -> None:
    """Near the pole the radius shrinks to stay within MAX_TILES subscriptions."""
    coordinator = BlitzortungCoordinator(hass, 85.0, 10.0, None, 1000, 100, 600, False)

    assert coordinator.requested_radius == 1000
    assert coordinator.radius < 1000
    assert len(coordinator.geohash_overlap) <= MAX_TILES
    # The move threshold follows the configured radius, not the fitted one.
    assert coordinator.min_location_change == 1000 * 0.25 * 1000


async def test_strikes_beyond_fitted_radius_are_dropped(hass: HomeAssistant) -> None:
    """A strike within the requested but outside the fitted radius is not reported."""
    coordinator = BlitzortungCoordinator(hass, 85.0, 10.0, None, 1000, 100, 600, False)
    lightning_cb = AsyncMock()
    coordinator.lightning_callbacks.append(lightning_cb)
    km_per_degree = 40000 / 360
    outside = (coordinator.radius + 1000) / 2 / km_per_degree

    await coordinator.on_mqtt_message(strike_message(85.0 - outside, 10.0, 1))
    lightning_cb.assert_not_awaited()

    await coordinator.on_mqtt_message(strike_message(84.0, 10.0, 2))
    lightning_cb.assert_awaited_once()


async def test_refresh_refits_radius_when_moved(hass: HomeAssistant) -> None:
    """Moving north shrinks the radius; moving back restores the requested one."""
    coordinator = BlitzortungCoordinator(hass, 60.0, 10.0, None, 1000, 100, 600, False)
    coordinator.mqtt_client = MagicMock(
        connected=True,
        async_subscribe=AsyncMock(return_value=MagicMock()),
    )
    assert coordinator.radius == 1000

    coordinator.latitude = 85.0
    await coordinator._async_refresh_geohash_subscriptions()
    assert coordinator.radius < 1000
    assert coordinator.mqtt_client.async_subscribe.await_count <= MAX_TILES

    coordinator.latitude = 60.0
    await coordinator._async_refresh_geohash_subscriptions()
    assert coordinator.radius == 1000


def test_register_sensor(hass: HomeAssistant) -> None:
    """Test that register_sensor adds sensor and registers tick."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    sensor = MagicMock()
    sensor.tick = MagicMock()

    coordinator.register_sensor(sensor)

    assert sensor in coordinator.sensors
    assert sensor.tick in coordinator.on_tick_callbacks


def test_is_inactive_when_no_lightning(hass: HomeAssistant) -> None:
    """Test is_inactive returns True when time window has passed."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.last_time = time.time() - 700  # older than 600s window

    assert coordinator.is_inactive is True


def test_is_inactive_when_recent_lightning(hass: HomeAssistant) -> None:
    """Test is_inactive returns False when lightning was recent."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.last_time = time.time()

    assert coordinator.is_inactive is False


async def test_tick_calls_registered_callbacks(hass: HomeAssistant) -> None:
    """Test that _tick calls all registered on_tick callbacks."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    cb1 = MagicMock()
    cb2 = MagicMock()
    coordinator.on_tick_callbacks.extend([cb1, cb2])

    await coordinator._tick()

    cb1.assert_called_once()
    cb2.assert_called_once()


async def test_max_tracked_lightnings_warning(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test warning logged and issue created when max_tracked_lightnings > 500."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-warn",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 600,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    with patch("custom_components.blitzortung._LOGGER") as mock_logger:
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    mock_logger.warning.assert_called()

    issue_id = f"max_tracked_lightnings_warning_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity == "warning"
    assert issue.is_fixable
    assert issue.translation_key == "max_tracked_lightnings_warning"
    assert issue.translation_placeholders == {
        "tracked_lightnings": "600",
        "max_tracked_lightnings": "500",
        "name": "Test Location",
    }


async def test_max_tracked_lightnings_below_threshold_no_issue(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test no repair issue is created when max_tracked_lightnings <= 500."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-safe",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 400,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    issue_id = f"max_tracked_lightnings_warning_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_max_tracked_lightnings_issue_deleted_when_options_reduced(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test repair issue is deleted when options are updated to below threshold."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-reduce",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 600,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue_id = f"max_tracked_lightnings_warning_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 400,
            CONF_TIME_WINDOW: 10,
        },
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


def test_apply_location_entity_state_with_none_state(
    hass: HomeAssistant,
) -> None:
    """Test _apply_location_entity_state returns False when state is None."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    coordinator.location_entity = "device_tracker.nonexistent"

    result = coordinator._apply_location_entity_state(None)

    assert result is False


def test_coordinator_init_tracker_no_state(
    hass: HomeAssistant,
) -> None:
    """Test coordinator init with tracker entity that has no state."""
    coordinator = BlitzortungCoordinator(
        hass,
        latitude=None,
        longitude=None,
        location_entity="device_tracker.missing",
        radius=100,
        max_tracked_lightnings=100,
        time_window_seconds=600,
        server_stats=False,
    )

    assert coordinator.latitude is None
    assert coordinator.longitude is None
    assert coordinator.geohash_overlap == set()


async def test_refresh_geohash_subscriptions_disconnected(
    hass: HomeAssistant,
) -> None:
    """Test that refresh replaces subscriptions even when disconnected."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    old_unsub = MagicMock()
    coordinator._geohash_unsubscribers = [old_unsub]
    coordinator.mqtt_client = MagicMock(
        connected=False,
        async_subscribe=AsyncMock(return_value=MagicMock()),
    )

    coordinator.latitude = 55.0
    await coordinator._async_refresh_geohash_subscriptions()

    old_unsub.assert_called_once()
    assert coordinator.mqtt_client.async_subscribe.await_count == len(
        coordinator.geohash_overlap
    )


def _geohash_topics(coordinator: BlitzortungCoordinator) -> set[str]:
    return {
        f"{BINARY_TOPIC_PREFIX}/{'/'.join(code)}/#"
        for code in coordinator.geohash_overlap
    }


async def test_offline_move_updates_mqtt_wrapper_subscriptions(
    hass: HomeAssistant,
) -> None:
    """Test that a move while offline leaves only new topics for reconnect."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    assert not coordinator.mqtt_client.connected
    await coordinator._async_subscribe_geohash_topics()
    old_topics = _geohash_topics(coordinator)

    coordinator.latitude = 55.0
    await coordinator._async_refresh_geohash_subscriptions()

    new_topics = _geohash_topics(coordinator)
    assert new_topics.isdisjoint(old_topics)
    topics = [sub.topic for sub in coordinator.mqtt_client.subscriptions]
    assert sorted(topics) == sorted(new_topics)


async def test_connect_does_not_duplicate_geohash_subscriptions(
    hass: HomeAssistant,
) -> None:
    """Test that connect replaces geohash subscriptions made by a refresh."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    await coordinator._async_subscribe_geohash_topics()

    with (
        patch.object(coordinator.mqtt_client, "async_connect"),
        patch.object(coordinator.mqtt_client, "async_disconnect"),
    ):
        await coordinator.connect()

        topics = [sub.topic for sub in coordinator.mqtt_client.subscriptions]
        assert sorted(topics) == sorted(
            [*_geohash_topics(coordinator), "component/hello"]
        )

        await coordinator.disconnect()


async def test_connect_and_refresh_do_not_leave_stale_geohash_subscriptions(
    hass: HomeAssistant,
) -> None:
    """Test that concurrent subscribe and refresh leave only the new tiles."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    mqtt_client = coordinator.mqtt_client
    mqtt_client.connected = True

    async def yielding_subscribe(*args: Any, **kwargs: Any) -> None:
        await asyncio.sleep(0)

    async def move_and_refresh() -> None:
        coordinator.latitude = 55.0
        await coordinator._async_refresh_geohash_subscriptions()

    with (
        patch.object(
            mqtt_client, "_async_perform_subscription", side_effect=yielding_subscribe
        ),
        patch.object(mqtt_client, "_async_unsubscribe", new_callable=AsyncMock),
    ):
        await asyncio.gather(
            coordinator._async_subscribe_geohash_topics(), move_and_refresh()
        )

    topics = [sub.topic for sub in mqtt_client.subscriptions]
    assert sorted(topics) == sorted(_geohash_topics(coordinator))


def test_register_message_receiver(hass: HomeAssistant) -> None:
    """Test that register_message_receiver adds a callback."""
    coordinator = BlitzortungCoordinator(hass, 50.0, 10.0, None, 100, 100, 600, False)
    cb = MagicMock()
    coordinator.register_message_receiver(cb)

    assert cb in coordinator.callbacks


async def test_radius_max_warning(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test issue created when radius > RADIUS_MAX."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-radius-warn",
        version=6,
        options={
            CONF_RADIUS: RADIUS_MAX + 1000,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.radius == RADIUS_MAX
    assert entry.options[CONF_RADIUS] == RADIUS_MAX + 1000

    issue_id = f"radius_max_warning_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity == "warning"
    assert issue.is_fixable
    assert issue.translation_key == "radius_max_warning"
    assert issue.translation_placeholders == {
        "name": "Test Location",
        "radius": str(RADIUS_MAX + 1000),
        "radius_max": str(RADIUS_MAX),
        "donate_url": DONATE_URL,
    }


async def test_radius_issue_unignored_on_setup(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test a stored ignored radius issue is reactivated on setup (HA restart)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-radius-unignore",
        version=6,
        options={
            CONF_RADIUS: RADIUS_MAX + 1000,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    issue_id = f"radius_max_warning_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="radius_max_warning",
    )
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id).dismissed_version

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.dismissed_version is None


@pytest.mark.parametrize(
    ("radius_mi", "expected_mi", "issue"),
    [
        (4000, RADIUS_MAX_MI, True),
        (RADIUS_MAX_MI, RADIUS_MAX_MI, False),
        (100, 100, False),
    ],
)
async def test_radius_clamped_in_miles(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
    radius_mi: int,
    expected_mi: int,
    issue: bool,
) -> None:
    """In imperial units the cap is RADIUS_MAX_MI, applied before converting to km."""
    hass.config.units = IMPERIAL_SYSTEM
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-radius-mi",
        version=6,
        options={
            CONF_RADIUS: radius_mi,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data.radius == pytest.approx(
        DistanceConverter.convert(
            expected_mi, UnitOfLength.MILES, UnitOfLength.KILOMETERS
        )
    )
    assert entry.runtime_data.radius <= RADIUS_MAX
    found = ir.async_get(hass).async_get_issue(
        DOMAIN, f"radius_max_warning_{entry.entry_id}"
    )
    assert (found is not None) is issue
    if found:
        assert found.translation_placeholders["radius_max"] == str(RADIUS_MAX_MI)


async def test_radius_below_max_no_issue(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test no repair issue is created when radius <= RADIUS_MAX."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-radius-safe",
        version=6,
        options={
            CONF_RADIUS: RADIUS_MAX,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    issue_id = f"radius_max_warning_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_radius_issue_deleted_when_options_reduced(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test repair issue is deleted when radius options are reduced."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-radius-reduce",
        version=6,
        options={
            CONF_RADIUS: RADIUS_MAX + 1000,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue_id = f"radius_max_warning_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_RADIUS: RADIUS_MAX,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
        },
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_time_window_max_warning(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test issue created when time_window > TIME_WINDOW_MAX."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-time-window-warn",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: TIME_WINDOW_MAX + 100,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED

    issue_id = f"time_window_max_warning_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.severity == "warning"
    assert issue.is_fixable
    assert issue.translation_key == "time_window_max_warning"
    assert issue.translation_placeholders == {
        "name": "Test Location",
        "time_window": str(TIME_WINDOW_MAX + 100),
        "time_window_max": str(TIME_WINDOW_MAX),
    }


async def test_time_window_below_max_no_issue(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test no repair issue is created when time_window <= TIME_WINDOW_MAX."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-time-window-safe",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: TIME_WINDOW_MAX,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    issue_id = f"time_window_max_warning_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_time_window_issue_deleted_when_options_reduced(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
) -> None:
    """Test repair issue is deleted when time_window options are reduced."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-time-window-reduce",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: TIME_WINDOW_MAX + 100,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue_id = f"time_window_max_warning_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    hass.config_entries.async_update_entry(
        entry,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: TIME_WINDOW_MAX,
        },
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.parametrize(
    ("issue_key", "option", "value"),
    [
        ("max_tracked_lightnings_warning", CONF_MAX_TRACKED_LIGHTNINGS, 600),
        ("radius_max_warning", CONF_RADIUS, RADIUS_MAX + 1000),
        ("time_window_max_warning", CONF_TIME_WINDOW, TIME_WINDOW_MAX + 100),
    ],
)
async def test_issue_linked_to_entry_and_survives_unload_and_reload(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
    issue_key: str,
    option: str,
    value: int,
) -> None:
    """Test the issue is linked to its entry and kept across unload and reload."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-issue-survives",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
            option: value,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue_id = f"{issue_key}_{entry.entry_id}"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.config_entry_id == entry.entry_id

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.parametrize(
    ("issue_key", "option", "value", "new_value", "placeholder"),
    [
        (
            "max_tracked_lightnings_warning",
            CONF_MAX_TRACKED_LIGHTNINGS,
            600,
            700,
            "tracked_lightnings",
        ),
        (
            "time_window_max_warning",
            CONF_TIME_WINDOW,
            TIME_WINDOW_MAX + 100,
            TIME_WINDOW_MAX + 200,
            "time_window",
        ),
    ],
)
async def test_ignored_issue_stays_ignored_after_options_update(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
    issue_key: str,
    option: str,
    value: int,
    new_value: int,
    placeholder: str,
) -> None:
    """Test the reload triggered by an options update keeps the ignore choice."""
    base_options = {
        CONF_RADIUS: 100,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
        CONF_TIME_WINDOW: 10,
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-issue-ignored",
        version=6,
        options={**base_options, option: value},
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue_id = f"{issue_key}_{entry.entry_id}"
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)

    hass.config_entries.async_update_entry(
        entry, options={**base_options, option: new_value}
    )
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    # Proves the issue was re-created by the reload, not just left untouched.
    assert issue.translation_placeholders[placeholder] == str(new_value)
    assert issue.dismissed_version is not None


@pytest.mark.parametrize(
    ("issue_key", "option", "value"),
    [
        ("max_tracked_lightnings_warning", CONF_MAX_TRACKED_LIGHTNINGS, 600),
        ("radius_max_warning", CONF_RADIUS, RADIUS_MAX + 1000),
        ("time_window_max_warning", CONF_TIME_WINDOW, TIME_WINDOW_MAX + 100),
    ],
)
async def test_issue_removed_with_entry(
    hass: HomeAssistant,
    mock_mqtt: MagicMock,
    issue_key: str,
    option: str,
    value: int,
) -> None:
    """Test removing the config entry removes its linked issue."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Test Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="50.0-10.0-issue-removed",
        version=6,
        options={
            CONF_RADIUS: 100,
            CONF_MAX_TRACKED_LIGHTNINGS: 100,
            CONF_TIME_WINDOW: 10,
            option: value,
        },
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    issue_id = f"{issue_key}_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
