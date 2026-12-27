"""Tests for the Blitzortung config flow."""

from typing import Any

import pytest
from homeassistant.components.device_tracker import DOMAIN as DEVICE_TRACKER_DOMAIN
from homeassistant.components.person import DOMAIN as PERSON_DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigFlowResult
from homeassistant.const import (
    ATTR_FRIENDLY_NAME,
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    CONF_LATITUDE,
    CONF_LOCATION,
    CONF_LONGITUDE,
    CONF_NAME,
    STATE_HOME,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import IMPERIAL_SYSTEM
from pytest_homeassistant.common import MockConfigEntry

from custom_components.blitzortung.const import (
    CONF_CONFIG_TYPE,
    CONF_LOCATION_ENTITY,
    CONF_MAX_TRACKED_LIGHTNINGS,
    CONF_RADIUS,
    CONF_TIME_WINDOW,
    CONFIG_TYPE_COORDINATES,
    CONFIG_TYPE_ENTITY,
    DOMAIN,
    DONATE_URL,
    MAX_TRACKED_LIGHTNINGS_MAX,
    MAX_TRACKED_LIGHTNINGS_MIN,
    RADIUS_MAX,
    RADIUS_MAX_MI,
    RADIUS_MIN,
    TIME_WINDOW_MAX,
    TIME_WINDOW_MIN,
    ZONE_HOME,
)


def _suggested_values(result: ConfigFlowResult) -> dict[str, Any]:
    """Return the suggested values rendered into a form's schema."""
    return {
        marker.schema: marker.description["suggested_value"]
        for marker in result["data_schema"].schema
        if marker.description and "suggested_value" in marker.description
    }


@pytest.mark.asyncio
async def test_user_flow_success_coordinates(hass: HomeAssistant) -> None:
    """Test successful user flow for coordinates."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["description_placeholders"] == {"donate_url": DONATE_URL}

    # Step 1: choose config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "coordinates"

    # Step 2: provide coords + name
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            CONF_NAME: "Test Location",
            CONF_LOCATION: {CONF_LATITUDE: 50.0, CONF_LONGITUDE: 10.0},
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Location"
    assert result["data"] == {
        CONF_NAME: "Test Location",
        CONF_LATITUDE: 50.0,
        CONF_LONGITUDE: 10.0,
        CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
    }
    assert result["options"] == {
        CONF_RADIUS: 100,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
        CONF_TIME_WINDOW: 120,
    }
    assert result["result"].unique_id == "50.0-10.0"


@pytest.mark.asyncio
async def test_user_flow_already_configured_coordinates(hass: HomeAssistant) -> None:
    """Test user flow when already configured for coordinates."""
    mock_entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Existing Location",
            CONF_LATITUDE: 50.0,
            CONF_LONGITUDE: 10.0,
        },
        unique_id="50.0-10.0",
    )
    mock_entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    # Step 1: choose config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "coordinates"

    # Step 2: same coords -> should abort
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            CONF_NAME: "Test Location",
            CONF_LOCATION: {CONF_LATITUDE: 50.0, CONF_LONGITUDE: 10.0},
        },
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.asyncio
@pytest.mark.parametrize(("latitude", "longitude"), [(51.0, 11.0), (50.0, 10.0)])
async def test_reconfigure_flow_success(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    latitude: float,
    longitude: float,
) -> None:
    """Test reconfigure flow with a changed and an unchanged location."""
    result = await mock_config_entry_coordinates.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert _suggested_values(result)[CONF_LOCATION] == {
        CONF_LATITUDE: 50.0,
        CONF_LONGITUDE: 10.0,
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={
            CONF_LOCATION: {CONF_LATITUDE: latitude, CONF_LONGITUDE: longitude}
        },
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry_coordinates.unique_id == f"{latitude}-{longitude}"
    assert mock_config_entry_coordinates.data == {
        CONF_NAME: "Test Location",
        CONF_LATITUDE: latitude,
        CONF_LONGITUDE: longitude,
        CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
    }


@pytest.mark.asyncio
async def test_reconfigure_flow_already_configured(
    hass: HomeAssistant, mock_config_entry_coordinates: MockConfigEntry
) -> None:
    """Test reconfigure flow aborts on a location used by another entry."""
    MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_NAME: "Other Location",
            CONF_LATITUDE: 51.0,
            CONF_LONGITUDE: 11.0,
            CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
        },
        unique_id="51.0-11.0",
        version=6,
    ).add_to_hass(hass)

    result = await mock_config_entry_coordinates.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION: {CONF_LATITUDE: 51.0, CONF_LONGITUDE: 11.0}},
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry_coordinates.unique_id == "50.0-10.0"


@pytest.mark.asyncio
async def test_coordinates_form_suggests_home_location(hass: HomeAssistant) -> None:
    """Test the coordinates form suggests the configured home location."""
    await hass.config.async_update(latitude=52.1, longitude=21.0)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES},
    )

    assert result["step_id"] == "coordinates"
    assert _suggested_values(result)[CONF_LOCATION] == {
        CONF_LATITUDE: 52.1,
        CONF_LONGITUDE: 21.0,
    }


@pytest.mark.parametrize(
    ("latitude", "longitude"), [(100.0, 10.0), (-100.0, 10.0), (50.0, 200.0)]
)
@pytest.mark.asyncio
async def test_coordinates_flow_rejects_invalid_location(
    hass: HomeAssistant, latitude: float, longitude: float
) -> None:
    """Test out-of-range coordinates are rejected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES},
    )

    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={
                CONF_NAME: "Test Location",
                CONF_LOCATION: {CONF_LATITUDE: latitude, CONF_LONGITUDE: longitude},
            },
        )


@pytest.mark.asyncio
async def test_options_flow_success(
    hass: HomeAssistant, mock_config_entry_coordinates: MockConfigEntry
) -> None:
    """Test successful options flow."""
    result = await hass.config_entries.options.async_init(
        mock_config_entry_coordinates.entry_id, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input={
            CONF_RADIUS: 200,
            CONF_TIME_WINDOW: 300,
            CONF_MAX_TRACKED_LIGHTNINGS: 150,
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_RADIUS: 200,
        CONF_TIME_WINDOW: 300,
        CONF_MAX_TRACKED_LIGHTNINGS: 150,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (CONF_RADIUS, RADIUS_MIN - 1),
        (CONF_RADIUS, RADIUS_MAX + 1),
        (CONF_TIME_WINDOW, TIME_WINDOW_MIN - 1),
        (CONF_TIME_WINDOW, TIME_WINDOW_MAX + 1),
        (CONF_MAX_TRACKED_LIGHTNINGS, MAX_TRACKED_LIGHTNINGS_MIN - 1),
        (CONF_MAX_TRACKED_LIGHTNINGS, MAX_TRACKED_LIGHTNINGS_MAX + 1),
    ],
)
@pytest.mark.asyncio
async def test_options_flow_rejects_out_of_range(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    field: str,
    value: int,
) -> None:
    """Out-of-range values must be rejected, not silently accepted."""
    result = await hass.config_entries.options.async_init(
        mock_config_entry_coordinates.entry_id, context={"source": "user"}
    )
    user_input = {
        CONF_RADIUS: 100,
        CONF_TIME_WINDOW: 120,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
    }
    user_input[field] = value
    with pytest.raises(InvalidData) as exc_info:
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            user_input=user_input,
        )
    assert exc_info.value.path == [field]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (CONF_RADIUS, RADIUS_MIN),
        (CONF_RADIUS, RADIUS_MAX),
        (CONF_TIME_WINDOW, TIME_WINDOW_MIN),
        (CONF_TIME_WINDOW, TIME_WINDOW_MAX),
        (CONF_MAX_TRACKED_LIGHTNINGS, MAX_TRACKED_LIGHTNINGS_MIN),
        (CONF_MAX_TRACKED_LIGHTNINGS, MAX_TRACKED_LIGHTNINGS_MAX),
    ],
)
@pytest.mark.asyncio
async def test_options_flow_accepts_boundary_values(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    field: str,
    value: int,
) -> None:
    """Values exactly at the documented min/max bounds must be accepted."""
    result = await hass.config_entries.options.async_init(
        mock_config_entry_coordinates.entry_id, context={"source": "user"}
    )
    user_input = {
        CONF_RADIUS: 100,
        CONF_TIME_WINDOW: 120,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
    }
    user_input[field] = value
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        user_input=user_input,
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][field] == value


@pytest.mark.parametrize(
    ("value", "accepted"), [(RADIUS_MAX_MI, True), (RADIUS_MAX_MI + 1, False)]
)
@pytest.mark.asyncio
async def test_options_flow_radius_max_in_miles(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
    value: int,
    accepted: bool,
) -> None:
    """In imperial units the radius is in miles and capped at RADIUS_MAX_MI."""
    hass.config.units = IMPERIAL_SYSTEM
    result = await hass.config_entries.options.async_init(
        mock_config_entry_coordinates.entry_id, context={"source": "user"}
    )
    user_input = {
        CONF_RADIUS: value,
        CONF_TIME_WINDOW: 120,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
    }
    if not accepted:
        with pytest.raises(InvalidData):
            await hass.config_entries.options.async_configure(
                result["flow_id"], user_input=user_input
            )
        return
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=user_input
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_RADIUS] == RADIUS_MAX_MI


@pytest.mark.asyncio
async def test_options_flow_clamps_render_of_legacy_value(
    hass: HomeAssistant,
    mock_config_entry_coordinates: MockConfigEntry,
) -> None:
    """Render a legacy out-of-range value clamped, without rewriting it.

    A stored value above the current max (e.g. saved before the cap was
    lowered) renders clamped to the slider range, but the stored config is
    left untouched until the user actually saves.
    """
    over_max = MAX_TRACKED_LIGHTNINGS_MAX + 9000
    hass.config_entries.async_update_entry(
        mock_config_entry_coordinates,
        options={
            CONF_RADIUS: 100,
            CONF_TIME_WINDOW: 10,
            CONF_MAX_TRACKED_LIGHTNINGS: over_max,
        },
    )

    result = await hass.config_entries.options.async_init(
        mock_config_entry_coordinates.entry_id, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM

    # The value rendered into the slider is clamped to the cap...
    assert (
        _suggested_values(result)[CONF_MAX_TRACKED_LIGHTNINGS]
        == MAX_TRACKED_LIGHTNINGS_MAX
    )

    # ...but the stored config still holds the original out-of-range value,
    # because merely opening the form must not rewrite it.
    assert (
        mock_config_entry_coordinates.options[CONF_MAX_TRACKED_LIGHTNINGS] == over_max
    )


@pytest.mark.parametrize("platform", [DEVICE_TRACKER_DOMAIN, PERSON_DOMAIN])
@pytest.mark.asyncio
async def test_user_flow_success_entity(
    hass: HomeAssistant, entity_registry: er.EntityRegistry, platform: str
) -> None:
    """Test successful user flow for location entity."""
    entity_id = f"{platform}.test_phone"
    entity_registry.async_get_or_create(
        platform,
        platform,
        "unique_1234",
        suggested_object_id="test_phone",
        original_name="Test phone",
    )
    attrs = {ATTR_LATITUDE: 50.0, ATTR_LONGITUDE: 10.0}
    hass.states.async_set(entity_id, STATE_HOME, attrs)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    # Step 1: choose entity config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"

    # Step 2: provide entity
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: entity_id},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test phone"
    assert result["data"] == {
        CONF_NAME: "Test phone",
        CONF_LOCATION_ENTITY: entity_id,
        CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY,
    }
    assert result["options"] == {
        CONF_RADIUS: 100,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
        CONF_TIME_WINDOW: 120,
    }
    assert result["result"].unique_id == f"{platform}_unique_1234"


@pytest.mark.asyncio
async def test_user_flow_success_zone_home(hass: HomeAssistant) -> None:
    """Test successful user flow for location entity."""
    attrs = {ATTR_LATITUDE: 50.0, ATTR_LONGITUDE: 10.0, ATTR_FRIENDLY_NAME: "Casa"}
    hass.states.async_set(ZONE_HOME, "3", attrs)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    # Step 1: choose entity config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"

    # Step 2: provide entity
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: ZONE_HOME},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Casa"
    assert result["data"] == {
        CONF_NAME: "Casa",
        CONF_LOCATION_ENTITY: ZONE_HOME,
        CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY,
    }
    assert result["options"] == {
        CONF_RADIUS: 100,
        CONF_MAX_TRACKED_LIGHTNINGS: 100,
        CONF_TIME_WINDOW: 120,
    }
    assert result["result"].unique_id == ZONE_HOME


@pytest.mark.usefixtures("mock_mqtt")
@pytest.mark.asyncio
async def test_zone_home_without_coordinates(hass: HomeAssistant) -> None:
    """Test the flow recovers once zone.home provides coordinates."""
    hass.states.async_set(ZONE_HOME, None, {})

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    # Step 1: choose entity config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"

    # Step 2: provide entity
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: ZONE_HOME},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"
    assert result["errors"] == {"base": "entity_without_coordinates"}

    hass.states.async_set(ZONE_HOME, "0", {ATTR_LATITUDE: 50.0, ATTR_LONGITUDE: 10.0})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: ZONE_HOME},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_LOCATION_ENTITY] == ZONE_HOME
    assert result["result"].unique_id == ZONE_HOME


@pytest.mark.usefixtures("mock_mqtt")
@pytest.mark.asyncio
async def test_location_entity_without_unique_id(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test the flow recovers once the location entity has a unique ID."""
    entity_id = "device_tracker.test_phone"
    attrs = {ATTR_LATITUDE: 50.0, ATTR_LONGITUDE: 10.0}
    hass.states.async_set(entity_id, STATE_HOME, attrs)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    # Step 1: choose entity config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"

    # Step 2: provide entity
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: entity_id},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"
    assert result["errors"] == {"base": "entity_without_unique_id"}

    # The registry would not reuse an entity ID that already has a state.
    hass.states.async_remove(entity_id)
    entity_registry.async_get_or_create(
        "device_tracker",
        "device_tracker",
        "unique_1234",
        suggested_object_id="test_phone",
        original_name="Test phone",
    )
    hass.states.async_set(entity_id, STATE_HOME, attrs)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: entity_id},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_LOCATION_ENTITY] == entity_id
    assert result["result"].unique_id == "device_tracker_unique_1234"


@pytest.mark.usefixtures("mock_mqtt")
@pytest.mark.asyncio
async def test_location_entity_without_coordinates(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test the flow recovers once the location entity provides coordinates."""
    entity_id = "device_tracker.test_phone"
    entity_registry.async_get_or_create(
        "device_tracker",
        "device_tracker",
        "unique_1234",
        suggested_object_id="test_phone",
        original_name="Test phone",
    )
    hass.states.async_set(entity_id, STATE_HOME)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    # Step 1: choose entity config type
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"

    # Step 2: provide entity
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: entity_id},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "entity"
    assert result["errors"] == {"base": "entity_without_coordinates"}

    hass.states.async_set(
        entity_id, STATE_HOME, {ATTR_LATITUDE: 50.0, ATTR_LONGITUDE: 10.0}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: entity_id},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_LOCATION_ENTITY] == entity_id
    assert result["result"].unique_id == "device_tracker_unique_1234"


@pytest.mark.asyncio
async def test_user_flow_already_configured_entity(
    hass: HomeAssistant,
    mock_config_entry_location_entity: MockConfigEntry,
    mock_location_entity: str,
) -> None:
    """Test the flow aborts for a location entity that is already configured."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY},
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={CONF_LOCATION_ENTITY: mock_location_entity},
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [
        mock_config_entry_location_entity
    ]


@pytest.mark.asyncio
async def test_reconfigure_flow_not_supported(
    hass: HomeAssistant, mock_config_entry_location_entity: MockConfigEntry
) -> None:
    """Test that reconfigure for a location entity entry aborts immediately."""
    entity_id = "device_tracker.original_tracker"
    hass.states.async_set(entity_id, STATE_HOME)

    result = await mock_config_entry_location_entity.start_reconfigure_flow(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_not_supported"
