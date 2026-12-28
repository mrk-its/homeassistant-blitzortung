"""Tests for the Blitzortung sensor module."""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.history import get_significant_states
from homeassistant.const import (
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_HOME,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.blitzortung.const import ATTR_LAT, ATTR_LON, DOMAIN, SW_VERSION

from .common import strike_message


@pytest.mark.parametrize("key", ["distance", "azimuth"])
async def test_strike_coordinates_not_recorded(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry_coordinates: MockConfigEntry,
    mock_mqtt: MagicMock,
    key: str,
) -> None:
    """Test per-strike lat/lon are live attributes but never reach the recorder."""
    start_time = dt_util.utcnow() - timedelta(minutes=1)
    await hass.config_entries.async_setup(mock_config_entry_coordinates.entry_id)
    await hass.async_block_till_done()

    message = strike_message(50.01, 10.01)
    await mock_config_entry_coordinates.runtime_data.on_mqtt_message(message)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    entity_id = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"{mock_config_entry_coordinates.entry_id}-{key}"
    )
    assert entity_id is not None

    assert hass.states.get(entity_id).attributes[ATTR_LAT] == 50.01
    assert hass.states.get(entity_id).attributes[ATTR_LON] == 10.01

    states = await get_instance(hass).async_add_executor_job(
        get_significant_states, hass, start_time, None, [entity_id]
    )
    recorded = states[entity_id][-1].attributes
    assert ATTR_UNIT_OF_MEASUREMENT in recorded
    assert ATTR_LAT not in recorded
    assert ATTR_LON not in recorded


@pytest.mark.parametrize(
    ("entry_fixture", "name"),
    [
        ("mock_config_entry_coordinates", "Test Location"),
        ("mock_config_entry_location_entity", "Test phone"),
    ],
)
@pytest.mark.usefixtures("mock_mqtt", "mock_location_entity")
async def test_device_info(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    request: pytest.FixtureRequest,
    entry_fixture: str,
    name: str,
) -> None:
    """Test the service device created for a config entry."""
    entry: MockConfigEntry = request.getfixturevalue(entry_fixture)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )

    assert device is not None
    assert device.name == name
    assert device.manufacturer == "Blitzortung.org"
    assert device.model == "Blitzortung Lightning Detector"
    assert device.sw_version == SW_VERSION
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert device.configuration_url == "https://map.blitzortung.org/#10/50.0/10.0"
    assert dr.async_entries_for_config_entry(device_registry, entry.entry_id) == [
        device
    ]


async def test_device_configuration_url_follows_location_entity(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_config_entry_location_entity: MockConfigEntry,
    mock_location_entity: str,
    mock_mqtt: MagicMock,
) -> None:
    """Test the device link is updated when the tracked entity moves."""
    # The move replaces the subscriptions, which calls the unsubscribers synchronously.
    mock_mqtt.return_value.async_subscribe.return_value = MagicMock()
    entry = mock_config_entry_location_entity
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    hass.states.async_set(
        mock_location_entity,
        STATE_HOME,
        {ATTR_LATITUDE: 51.0, ATTR_LONGITUDE: 11.0},
    )
    await hass.async_block_till_done()

    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device.configuration_url == "https://map.blitzortung.org/#10/51.0/11.0"
