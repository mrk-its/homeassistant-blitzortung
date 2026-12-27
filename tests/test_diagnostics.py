"""Tests for Blitzortung diagnostics."""

import json

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion
from syrupy.filters import props


@pytest.mark.freeze_time("2026-01-01 00:00:00+00:00")
@pytest.mark.usefixtures("mock_mqtt", "mock_location_entity")
@pytest.mark.parametrize(
    ("entry_fixture", "secrets"),
    [
        (
            "mock_config_entry_coordinates",
            ("50.0", "10.0", "Test Location"),
        ),
        (
            "mock_config_entry_location_entity",
            ("device_tracker.test_phone", "Test phone", "unique_1234"),
        ),
    ],
)
async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    snapshot: SnapshotAssertion,
    request: pytest.FixtureRequest,
    entry_fixture: str,
    secrets: tuple[str, ...],
) -> None:
    """Diagnostics are serializable and do not leak the location."""
    entry: MockConfigEntry = request.getfixturevalue(entry_fixture)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.runtime_data.last_time = 1700000000

    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    dumped = json.dumps(result)
    for secret in (*secrets, entry.unique_id):
        assert secret not in dumped
    assert result == snapshot(exclude=props("entry_id", "integration_version"))


@pytest.mark.freeze_time("2026-01-01 00:00:00+00:00")
@pytest.mark.usefixtures("mock_mqtt", "mock_location_entity")
async def test_diagnostics_disabled_entry(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    snapshot: SnapshotAssertion,
    mock_config_entry_coordinates: MockConfigEntry,
) -> None:
    """A disabled entry has no runtime data but diagnostics still work."""
    entry = mock_config_entry_coordinates
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )

    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert result["coordinator"] is None
    assert "50.0" not in json.dumps(result)
    assert result == snapshot(exclude=props("entry_id"))
