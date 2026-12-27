"""Diagnostics support for Blitzortung."""

from datetime import UTC, datetime
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_NAME
from homeassistant.core import HomeAssistant

from . import BlitzortungConfigEntry
from .const import CONF_LOCATION_ENTITY
from .version import __version__

# unique_id and title embed the coordinates or the tracker name.
TO_REDACT = {
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_LOCATION_ENTITY,
    CONF_NAME,
    "title",
    "unique_id",
}


async def async_get_config_entry_diagnostics(
    _hass: HomeAssistant, config_entry: BlitzortungConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    redacted_entry = async_redact_data(config_entry.as_dict(), TO_REDACT)
    # A disabled entry is never set up, so it has no runtime_data.
    coordinator = getattr(config_entry, "runtime_data", None)
    if coordinator is None:
        return {"config_entry": redacted_entry, "coordinator": None}

    last_strike = (
        datetime.fromtimestamp(coordinator.last_time, UTC).isoformat()
        if coordinator.last_time
        else None
    )

    return {
        "config_entry": redacted_entry,
        "coordinator": {
            "integration_version": __version__,
            "connected": coordinator.is_connected,
            "inactive": coordinator.is_inactive,
            "radius": coordinator.radius,
            "requested_radius": coordinator.requested_radius,
            # Tile codes are not exposed: a geohash encodes the location.
            "geohash_tiles": len(coordinator.geohash_overlap),
            "max_tracked_lightnings": coordinator.max_tracked_lightnings,
            "time_window_seconds": coordinator.time_window_seconds,
            "server_stats": bool(coordinator.server_stats),
            "last_strike": last_strike,
            "sensors": len(coordinator.sensors),
            "geohash_subscriptions": len(coordinator._geohash_unsubscribers),  # noqa: SLF001
        },
    }
