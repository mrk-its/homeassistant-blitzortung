"""The blitzortung integration."""

import asyncio
import logging
import math
import struct
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.components.persistent_notification import (
    async_create as async_create_notification,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_NAME,
    UnitOfLength,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.json import json_loads_object
from homeassistant.util.location import distance
from homeassistant.util.unit_conversion import DistanceConverter
from homeassistant.util.unit_system import IMPERIAL_SYSTEM

from .const import (
    ATTR_LIGHTNING_AZIMUTH,
    ATTR_LIGHTNING_DISTANCE,
    BINARY_COORD_DECIMALS,
    BINARY_STRIKE,
    BINARY_TOPIC_PREFIX,
    BLITZORTUNG_CONFIG,
    CONF_CONFIG_TYPE,
    CONF_IDLE_RESET_TIMEOUT,
    CONF_LOCATION_ENTITY,
    CONF_MAX_TRACKED_LIGHTNINGS,
    CONF_RADIUS,
    CONF_TIME_WINDOW,
    CONFIG_TYPE_COORDINATES,
    DEFAULT_IDLE_RESET_TIMEOUT,
    DEFAULT_MAX_TRACKED_LIGHTNINGS,
    DEFAULT_RADIUS,
    DEFAULT_TIME_WINDOW,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    DONATE_URL,
    MAX_TRACKED_LIGHTNINGS_WARNING,
    MIN_LOCATION_CHANGE_MULTIPLIER,
    PLATFORMS,
    SERVER_STATS,
    TIME_WINDOW_MAX,
    radius_max,
)
from .entity import BlitzortungEntity
from .geohash_utils import fit_radius, geohash_overlap
from .mqtt import MQTT, MQTT_CONNECTED, MQTT_DISCONNECTED, Message
from .utils import get_coordinates_from_entity
from .version import __version__

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = probatio.Schema(
    {DOMAIN: probatio.Schema({probatio.Optional(SERVER_STATS, default=False): bool})},
    extra=probatio.ALLOW_EXTRA,
)

BlitzortungConfigEntry = ConfigEntry["BlitzortungCoordinator"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Initialize basic config of blitzortung component."""
    hass.data[BLITZORTUNG_CONFIG] = config.get(DOMAIN) or {}
    return True


async def async_setup_entry(  # noqa: PLR0912
    hass: HomeAssistant, config_entry: BlitzortungConfigEntry
) -> bool:
    """Set up blitzortung from a config entry."""
    config = hass.data[BLITZORTUNG_CONFIG]

    config_type = config_entry.data.get(CONF_CONFIG_TYPE, CONFIG_TYPE_COORDINATES)
    if config_type == CONFIG_TYPE_COORDINATES:
        latitude = config_entry.data[CONF_LATITUDE]
        longitude = config_entry.data[CONF_LONGITUDE]
        location_entity = None
    else:
        latitude = None
        longitude = None
        location_entity = config_entry.data[CONF_LOCATION_ENTITY]

    radius = config_entry.options[CONF_RADIUS]
    max_radius = radius_max(hass.config.units == IMPERIAL_SYSTEM)
    max_tracked_lightnings = config_entry.options[CONF_MAX_TRACKED_LIGHTNINGS]
    time_window_seconds = config_entry.options[CONF_TIME_WINDOW] * 60

    tracked_issue_id = f"max_tracked_lightnings_warning_{config_entry.entry_id}"
    if max_tracked_lightnings > MAX_TRACKED_LIGHTNINGS_WARNING:
        _LOGGER.warning(
            "Large number of tracked lightnings: %s, it may lead to "
            "bigger memory usage / unstable frontend / uncontrolled growth "
            "of the database",
            max_tracked_lightnings,
        )
        ir.async_create_issue(
            hass,
            DOMAIN,
            tracked_issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="max_tracked_lightnings_warning",
            translation_placeholders={
                "tracked_lightnings": str(max_tracked_lightnings),
                "max_tracked_lightnings": str(MAX_TRACKED_LIGHTNINGS_WARNING),
                "name": config_entry.data[CONF_NAME],
            },
            data={"entry_id": config_entry.entry_id},
            config_entry_id=config_entry.entry_id,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, tracked_issue_id)

    radius_issue_id = f"radius_max_warning_{config_entry.entry_id}"
    if radius > max_radius:
        ir.async_create_issue(
            hass,
            DOMAIN,
            radius_issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="radius_max_warning",
            translation_placeholders={
                "radius": str(radius),
                "radius_max": str(max_radius),
                "name": config_entry.data[CONF_NAME],
                "donate_url": DONATE_URL,
            },
            data={"entry_id": config_entry.entry_id},
            config_entry_id=config_entry.entry_id,
        )
        ir.async_ignore_issue(hass, DOMAIN, radius_issue_id, False)
    else:
        ir.async_delete_issue(hass, DOMAIN, radius_issue_id)

    # The stored value can predate the current cap and stays until the user
    # confirms the repair issue; the subscriptions must stay bounded meanwhile.
    if radius > max_radius:
        _LOGGER.warning(
            "Radius %s is above %s, using %s", radius, max_radius, max_radius
        )
        radius = max_radius

    time_window_issue_id = f"time_window_max_warning_{config_entry.entry_id}"
    if time_window_seconds // 60 > TIME_WINDOW_MAX:
        ir.async_create_issue(
            hass,
            DOMAIN,
            time_window_issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="time_window_max_warning",
            translation_placeholders={
                "time_window": str(time_window_seconds // 60),
                "time_window_max": str(TIME_WINDOW_MAX),
                "name": config_entry.data[CONF_NAME],
            },
            data={"entry_id": config_entry.entry_id},
            config_entry_id=config_entry.entry_id,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, time_window_issue_id)

    if location_entity is not None:
        coordinates = get_coordinates_from_entity(hass, location_entity)
        if coordinates is None:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="no_coordinates_from_entity",
                translation_placeholders={"location_entity": location_entity},
            )

        _LOGGER.info(
            "Got coordinates (lat: %s, lon: %s) from entity '%s'",
            coordinates[0],
            coordinates[1],
            location_entity,
        )

    if hass.config.units == IMPERIAL_SYSTEM:
        radius_mi = radius
        radius = DistanceConverter.convert(
            radius, UnitOfLength.MILES, UnitOfLength.KILOMETERS
        )
        _LOGGER.info("Imperial system, %s mi -> %s km", radius_mi, radius)

    config_entry.runtime_data = BlitzortungCoordinator(
        hass,
        latitude=latitude,
        longitude=longitude,
        location_entity=location_entity,
        radius=radius,
        max_tracked_lightnings=max_tracked_lightnings,
        time_window_seconds=time_window_seconds,
        server_stats=config.get(SERVER_STATS),
    )

    try:
        await config_entry.runtime_data.connect()
    except (HomeAssistantError, OSError) as err:
        # HA does not call async_unload_entry after a failed setup, so listeners
        # registered in the constructor would leak on every retry.
        await config_entry.runtime_data.disconnect()
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="mqtt_connect_not_ready",
            translation_placeholders={"error": str(err)},
        ) from err

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    config_entry.async_on_unload(config_entry.add_update_listener(async_update_options))

    return True


async def async_update_options(
    hass: HomeAssistant, config_entry: BlitzortungConfigEntry
) -> None:
    """Update options."""
    _LOGGER.debug("Reload config entry due to options update")
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, config_entry: BlitzortungConfigEntry
) -> bool:
    """Unload a config entry."""
    coordinator = config_entry.runtime_data
    # The connection stays open until the platforms are gone, so a strike
    # arriving meanwhile must not reach entities that are being removed.
    coordinator.unloading = True
    if not await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS):
        coordinator.unloading = False
        return False

    await coordinator.disconnect()
    _LOGGER.debug("Disconnected")

    return True


async def async_migrate_entry(
    hass: HomeAssistant, entry: BlitzortungConfigEntry
) -> bool:
    """Migrate old config entries to the new format."""
    _LOGGER.debug("Migrating Blitzortung entry from version %s", entry.version)
    if entry.version == 1:
        latitude = entry.data[CONF_LATITUDE]
        longitude = entry.data[CONF_LONGITUDE]
        radius = entry.data[CONF_RADIUS]
        name = entry.data[CONF_NAME]

        new_unique_id = f"{latitude}-{longitude}-{name}-lightning"
        new_data = {CONF_NAME: name}
        new_options = {
            CONF_LATITUDE: latitude,
            CONF_LONGITUDE: longitude,
            CONF_RADIUS: radius,
        }

        hass.config_entries.async_update_entry(
            entry,
            unique_id=new_unique_id,
            data=new_data,
            options=new_options,
            version=2,
        )
    if entry.version == 2:  # noqa: PLR2004
        new_options = entry.options.copy()
        new_options[CONF_IDLE_RESET_TIMEOUT] = DEFAULT_IDLE_RESET_TIMEOUT

        hass.config_entries.async_update_entry(entry, options=new_options, version=3)
    if entry.version == 3:  # noqa: PLR2004
        new_options = entry.options.copy()

        new_options[CONF_TIME_WINDOW] = new_options.pop(
            CONF_IDLE_RESET_TIMEOUT, DEFAULT_TIME_WINDOW
        )

        hass.config_entries.async_update_entry(entry, options=new_options, version=4)
    if entry.version == 4:  # noqa: PLR2004
        new_data = entry.data.copy()

        latitude = entry.options.get(CONF_LATITUDE, hass.config.latitude)
        longitude = entry.options.get(CONF_LONGITUDE, hass.config.longitude)
        radius = entry.options.get(CONF_RADIUS, DEFAULT_RADIUS)
        time_window = entry.options.get(CONF_TIME_WINDOW, DEFAULT_TIME_WINDOW)
        max_tracked_lightnings = entry.options.get(
            CONF_MAX_TRACKED_LIGHTNINGS, DEFAULT_MAX_TRACKED_LIGHTNINGS
        )

        new_data[CONF_LATITUDE] = latitude
        new_data[CONF_LONGITUDE] = longitude
        new_options = {
            CONF_RADIUS: radius,
            CONF_TIME_WINDOW: time_window,
            CONF_MAX_TRACKED_LIGHTNINGS: max_tracked_lightnings,
        }
        new_unique_id = f"{latitude}-{longitude}"

        hass.config_entries.async_update_entry(
            entry,
            unique_id=new_unique_id,
            data=new_data,
            options=new_options,
            version=5,
        )

    if entry.version == 5:  # noqa: PLR2004
        new_data = entry.data.copy()
        new_data[CONF_CONFIG_TYPE] = CONFIG_TYPE_COORDINATES

        hass.config_entries.async_update_entry(entry, data=new_data, version=6)

    return True


class BlitzortungCoordinator:
    """Coordinator for Blitzortung data."""

    def __init__(
        self,
        hass: HomeAssistant,
        latitude: float | None,
        longitude: float | None,
        location_entity: str | None,
        radius: int,
        max_tracked_lightnings: int,
        time_window_seconds: int,
        server_stats: bool = False,
    ) -> None:
        """Initialize."""
        self.hass = hass
        self.location_entity = location_entity
        self.latitude = latitude
        self.longitude = longitude
        # requested_radius is what the user configured; radius is what the
        # subscriptions cover at the current location (smaller near the poles).
        self.requested_radius = radius
        self.radius = radius
        self.min_location_change = radius * MIN_LOCATION_CHANGE_MULTIPLIER * 1000
        self.max_tracked_lightnings = max_tracked_lightnings
        self.time_window_seconds = time_window_seconds
        self.server_stats = server_stats
        self.last_time = 0
        self.sensors = []
        self.callbacks = []
        self.lightning_callbacks = []
        self.on_tick_callbacks = []
        self.location_callbacks: list[Callable[[], None]] = []

        self._disconnect_callbacks = []
        self.unloading = False

        self._geohash_unsubscribers: list[Callable[[], None]] = []
        self._geohash_lock = asyncio.Lock()
        self._location_unsubscribe: Callable[[], None] | None = None
        self._pending_refresh_task: asyncio.Task[None] | None = None

        if self.location_entity is None:
            if TYPE_CHECKING:
                assert self.latitude is not None
                assert self.longitude is not None

            self.geohash_overlap = self._compute_geohash_overlap()
        # If configured, initialize reference coordinates from entity.
        # If the entity has no state yet, lat/lon remain None and geohash_overlap
        # stays empty — subscriptions will be set up once the entity reports.
        else:
            self._apply_location_entity_state(
                self.hass.states.get(self.location_entity)
            )
            if self.latitude is not None and self.longitude is not None:
                self.geohash_overlap = self._compute_geohash_overlap()
            else:
                # No valid coordinates from entity yet; defer geohash setup.
                self.geohash_overlap = set()
            self._location_unsubscribe = async_track_state_change_event(
                self.hass, [self.location_entity], self._handle_location_entity_change
            )

        _LOGGER.info(
            "lat: %s, lon: %s, radius: %skm, geohashes: %s",
            self.latitude,
            self.longitude,
            self.radius,
            self.geohash_overlap,
        )

        self.mqtt_client = MQTT(
            hass,
            "blitzortung.ha.sed.pl",
            1883,
        )

        self._disconnect_callbacks.append(
            async_dispatcher_connect(
                self.hass, MQTT_CONNECTED, self._on_connection_change
            )
        )
        self._disconnect_callbacks.append(
            async_dispatcher_connect(
                self.hass, MQTT_DISCONNECTED, self._on_connection_change
            )
        )

    @callback
    def _on_connection_change(self, *args: Any, **kwargs: Any) -> None:  # noqa: ARG002
        """Handle connection change."""
        if self.unloading:
            return
        for sensor in self.sensors:
            sensor.async_write_ha_state()

    @callback
    def _handle_location_entity_change(self, event: Any) -> None:
        """Handle updates from the configured entity."""
        if self.unloading:
            return
        new_state = event.data.get("new_state")
        if self._apply_location_entity_state(new_state):
            # Cancel any pending refresh to avoid race conditions when coordinates
            # change rapidly (e.g. a fast-moving vehicle).
            if self._pending_refresh_task and not self._pending_refresh_task.done():
                self._pending_refresh_task.cancel()
            self._pending_refresh_task = self.hass.async_create_task(
                self._async_refresh_geohash_subscriptions()
            )
            for sensor in self.sensors:
                sensor.async_write_ha_state()
            for cb in self.location_callbacks:
                cb()

    def _apply_location_entity_state(self, state: Any) -> bool:
        """Apply coordinates from a state object. Returns True if changed."""
        if state is None:
            _LOGGER.warning(
                "'%s' entity not found",
                self.location_entity,
            )
            return False

        lat = state.attributes.get(ATTR_LATITUDE)
        lon = state.attributes.get(ATTR_LONGITUDE)

        if lat is None or lon is None:
            _LOGGER.warning(
                "'%s' entity has no latitude/longitude attributes",
                self.location_entity,
            )
            return False

        # Ignore small location changes to prevent excessive MQTT re-subscriptions
        if self.latitude is not None and self.longitude is not None:
            moved = distance(self.latitude, self.longitude, lat, lon)
            if moved < self.min_location_change:
                _LOGGER.debug(
                    "'%s' entity moved %sm, which is less than the minimum "
                    "location change (%sm), ignoring",
                    self.location_entity,
                    round(moved),
                    round(self.min_location_change),
                )
                return False

            _LOGGER.debug("'%s' entity moved %sm", self.location_entity, round(moved))

        self.latitude = lat
        self.longitude = lon

        return True

    def _compute_geohash_overlap(self) -> set[str]:
        """Fit the radius to the tile cap at the current location, return its tiles."""
        if TYPE_CHECKING:
            assert self.latitude is not None
            assert self.longitude is not None
        self.radius = fit_radius(self.latitude, self.longitude, self.requested_radius)
        if self.radius < self.requested_radius:
            _LOGGER.info(
                "Radius reduced from %skm to %.0fkm at lat %s to stay within the "
                "subscription limit",
                self.requested_radius,
                self.radius,
                self.latitude,
            )
        return geohash_overlap(self.latitude, self.longitude, self.radius)

    async def _async_refresh_geohash_subscriptions(self) -> None:
        """Recalculate geohash overlap and refresh MQTT subscriptions if needed."""
        if self.latitude is None or self.longitude is None:
            return
        new_geohash_overlap = self._compute_geohash_overlap()

        if new_geohash_overlap == self.geohash_overlap:
            return

        self.geohash_overlap = new_geohash_overlap
        _LOGGER.info(
            "Updated location: lat: %s, lon: %s, radius: %skm, geohashes: %s",
            self.latitude,
            self.longitude,
            self.radius,
            self.geohash_overlap,
        )

        # Also needed when offline: the MQTT wrapper restores its subscription
        # list on reconnect, so stale topics must be removed from it now.
        await self._async_subscribe_geohash_topics()

    async def _async_subscribe_geohash_topics(self) -> None:
        """Replace geohash subscriptions with ones matching the current overlap."""
        # Serialized because subscribing yields while connected, so connect() and a
        # location refresh could otherwise interleave and leave stale tiles behind.
        async with self._geohash_lock:
            for unsub in list(self._geohash_unsubscribers):
                try:
                    unsub()
                except Exception:
                    _LOGGER.debug(
                        "Failed to remove geohash subscription", exc_info=True
                    )
            self._geohash_unsubscribers.clear()

            for geohash_code in self.geohash_overlap:
                geohash_part = "/".join(geohash_code)
                unsub = await self.mqtt_client.async_subscribe(
                    f"{BINARY_TOPIC_PREFIX}/{geohash_part}/#",
                    self.on_mqtt_message,
                    qos=0,
                )
                self._geohash_unsubscribers.append(unsub)

    def compute_polar_coords(self, lightning: dict[str, Any]) -> None:
        """Compute polar coordinates for the lightning strike."""
        dy = (lightning["lat"] - self.latitude) * math.pi / 180
        dx = (
            (lightning["lon"] - self.longitude)
            * math.pi
            / 180
            * math.cos(self.latitude * math.pi / 180)
        )
        distance = round(math.sqrt(dx * dx + dy * dy) * 6371, 1)
        azimuth = round(math.atan2(dx, dy) * 180 / math.pi) % 360

        lightning[ATTR_LIGHTNING_DISTANCE] = distance
        lightning[ATTR_LIGHTNING_AZIMUTH] = azimuth

    async def connect(self) -> None:
        """Connect to MQTT broker."""
        await self.mqtt_client.async_connect()
        _LOGGER.info("Connected to Blitzortung proxy mqtt server")
        # A refresh may have subscribed while async_connect() was awaited; replacing
        # instead of appending avoids duplicate subscriptions and double counting.
        await self._async_subscribe_geohash_topics()
        if self.server_stats:
            await self.mqtt_client.async_subscribe(
                "$SYS/broker/#", self.on_mqtt_message, qos=0
            )
        await self.mqtt_client.async_subscribe(
            "component/hello", self.on_hello_message, qos=0
        )

        self._disconnect_callbacks.append(
            async_track_time_interval(self.hass, self._tick, DEFAULT_UPDATE_INTERVAL)
        )

    async def disconnect(self) -> None:
        """Disconnect from MQTT broker."""
        self.unloading = True

        if self._pending_refresh_task and not self._pending_refresh_task.done():
            self._pending_refresh_task.cancel()
        self._pending_refresh_task = None

        await self.mqtt_client.async_disconnect()
        for cb in self._disconnect_callbacks:
            cb()
        self._disconnect_callbacks.clear()
        self.sensors.clear()
        self.callbacks.clear()
        self.lightning_callbacks.clear()
        self.on_tick_callbacks.clear()
        self.location_callbacks.clear()

        if self._location_unsubscribe:
            self._location_unsubscribe()
            self._location_unsubscribe = None

    def on_hello_message(self, message: Message, *args: Any) -> None:  # noqa: ARG002
        """Handle incoming hello message."""

        def parse_version(version_str: str) -> tuple[int, int, int]:
            """Parse version string into a tuple of integers."""
            return tuple(map(int, version_str.split(".")))

        data = json_loads_object(message.payload)
        latest_version_str = data.get("latest_version")
        if latest_version_str:
            default_message = (
                f"New version {latest_version_str} is available. "
                f"[Check it out](https://github.com/mrk-its/homeassistant-blitzortung)"
            )
            latest_version_message = data.get("latest_version_message", default_message)
            latest_version_title = data.get("latest_version_title", "Blitzortung")
            latest_version = parse_version(latest_version_str)
            current_version = parse_version(__version__)
            if latest_version > current_version:
                _LOGGER.info("New version is available: %s", latest_version_str)
                async_create_notification(
                    title=latest_version_title,
                    message=latest_version_message,
                    notification_id="blitzortung_new_version_available",
                )

    async def on_mqtt_message(self, message: Message, *args: Any) -> None:  # noqa: ARG002
        """Handle incoming MQTT messages."""
        if self.unloading:
            return
        for cb in self.callbacks:
            cb(message)
        if message.topic.startswith(f"{BINARY_TOPIC_PREFIX}/"):
            try:
                lat, lon, strike_time = BINARY_STRIKE.unpack(message.payload)
            except (struct.error, TypeError):
                _LOGGER.debug(
                    "Invalid strike payload on %s: %r", message.topic, message.payload
                )
                return
            lightning = {
                "lat": round(lat, BINARY_COORD_DECIMALS),
                "lon": round(lon, BINARY_COORD_DECIMALS),
                "time": strike_time,
            }
            self.compute_polar_coords(lightning)
            if lightning[ATTR_LIGHTNING_DISTANCE] < self.radius:
                _LOGGER.debug("Lightning data: %s", lightning)
                self.last_time = time.time()
                for cb in self.lightning_callbacks:
                    await cb(lightning)
                for sensor in self.sensors:
                    sensor.update_lightning(lightning)

    def register_sensor(self, sensor: BlitzortungEntity) -> None:
        """Register a sensor to be updated on each lightning strike."""
        self.sensors.append(sensor)
        self.register_on_tick(sensor.tick)

    def register_message_receiver(self, message_cb: Callable) -> None:
        """Register a callback to be called on each MQTT message."""
        self.callbacks.append(message_cb)

    def register_lightning_receiver(self, lightning_cb: Callable) -> None:
        """Register a callback to be called on each lightning strike."""
        self.lightning_callbacks.append(lightning_cb)

    def register_location_receiver(self, location_cb: Callable[[], None]) -> None:
        """Register a callback to be called when the tracked location changes."""
        self.location_callbacks.append(location_cb)

    def register_on_tick(self, on_tick_cb: Callable) -> None:
        """Register a callback to be called on each tick."""
        self.on_tick_callbacks.append(on_tick_cb)

    @property
    def is_inactive(self) -> bool:
        """Check if the coordinator is inactive."""
        return bool(
            self.time_window_seconds
            and (time.time() - self.last_time) >= self.time_window_seconds
        )

    @property
    def is_connected(self) -> bool:
        """Check if the MQTT client is connected."""
        return self.mqtt_client.connected

    async def _tick(self, *args: Any) -> None:  # noqa: ARG002
        """Call registered callbacks on each tick."""
        if self.unloading:
            return
        for cb in self.on_tick_callbacks:
            cb()
