"""Config flow for blitzortung integration."""

from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.components.device_tracker import DOMAIN as DEVICE_TRACKER_DOMAIN
from homeassistant.components.person import DOMAIN as PERSON_DOMAIN
from homeassistant.components.zone import DOMAIN as ZONE_DOMAIN
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_LATITUDE,
    CONF_LOCATION,
    CONF_LONGITUDE,
    CONF_NAME,
    UnitOfLength,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import selector
from homeassistant.util.unit_system import IMPERIAL_SYSTEM

from .const import (
    CONF_CONFIG_TYPE,
    CONF_LOCATION_ENTITY,
    CONF_MAX_TRACKED_LIGHTNINGS,
    CONF_RADIUS,
    CONF_TIME_WINDOW,
    CONFIG_TYPE_COORDINATES,
    CONFIG_TYPE_ENTITY,
    DEFAULT_MAX_TRACKED_LIGHTNINGS,
    DEFAULT_RADIUS,
    DEFAULT_TIME_WINDOW,
    DOMAIN,
    DONATE_URL,
    MAX_TRACKED_LIGHTNINGS_MAX,
    MAX_TRACKED_LIGHTNINGS_MIN,
    RADIUS_MIN,
    TIME_WINDOW_MAX,
    TIME_WINDOW_MIN,
    ZONE_HOME,
    radius_max,
)
from .utils import get_coordinates_from_entity

# Only allow location entities
LOCATION_ENTITY_SELECTOR = selector.EntitySelector(
    selector.EntitySelectorConfig(
        domain=[DEVICE_TRACKER_DOMAIN, PERSON_DOMAIN, ZONE_DOMAIN]
    )
)

CONFIG_TYPE_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=[
            CONFIG_TYPE_ENTITY,
            CONFIG_TYPE_COORDINATES,
        ],
        mode=selector.SelectSelectorMode.LIST,
        translation_key=CONF_CONFIG_TYPE,
    )
)

LOCATION_SELECTOR = selector.LocationSelector(
    selector.LocationSelectorConfig(radius=False)
)


def _clamp(value: int, low: int, high: int) -> int:
    """Clamp value into [low, high].

    Used to render a slider for a stored option that predates the current
    bounds without mutating the stored value.
    """
    return max(low, min(high, value))


def _validate_input_entity(
    hass: HomeAssistant, user_input: dict[str, Any]
) -> tuple[str, str]:
    """Validate user input for location entity."""
    location_entity = user_input[CONF_LOCATION_ENTITY]

    # Special handling for zone.home, which doesn't have a unique ID but its entity ID
    # is unique and stable.
    if location_entity == ZONE_HOME:
        if get_coordinates_from_entity(hass, location_entity) is None:
            raise BlitzortungNoCoordinatesError

        return location_entity, hass.states.get(location_entity).name

    entity_registry = er.async_get(hass)

    if TYPE_CHECKING:
        assert entity_registry is not None

    registry_entry = entity_registry.async_get(location_entity)

    if registry_entry is None or registry_entry.unique_id is None:
        raise BlitzortungNoUniqueIdError

    if get_coordinates_from_entity(hass, location_entity) is None:
        raise BlitzortungNoCoordinatesError

    return (
        f"{registry_entry.platform}_{registry_entry.unique_id}",
        registry_entry.original_name or registry_entry.name or location_entity,
    )


class BlitzortungConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Blitzortung."""

    VERSION = 6

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Select how the user wants to configure the entry."""
        if user_input is not None:
            if user_input[CONF_CONFIG_TYPE] == CONFIG_TYPE_ENTITY:
                return await self.async_step_entity()
            return await self.async_step_coordinates()

        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_CONFIG_TYPE, default=CONFIG_TYPE_ENTITY
                    ): CONFIG_TYPE_SELECTOR,
                }
            ),
            description_placeholders={"donate_url": DONATE_URL},
        )

    async def async_step_entity(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure the entry using a location entity."""
        errors = {}

        if user_input is not None:
            try:
                unique_id, title = _validate_input_entity(self.hass, user_input)
            except BlitzortungNoUniqueIdError:
                errors["base"] = "entity_without_unique_id"
            except BlitzortungNoCoordinatesError:
                errors["base"] = "entity_without_coordinates"
            else:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured(reload_on_update=False)

                data = {
                    CONF_NAME: title,
                    CONF_CONFIG_TYPE: CONFIG_TYPE_ENTITY,
                    CONF_LOCATION_ENTITY: user_input[CONF_LOCATION_ENTITY],
                }

                return self.async_create_entry(
                    title=title,
                    data=data,
                    options={
                        CONF_RADIUS: DEFAULT_RADIUS,
                        CONF_MAX_TRACKED_LIGHTNINGS: DEFAULT_MAX_TRACKED_LIGHTNINGS,
                        CONF_TIME_WINDOW: DEFAULT_TIME_WINDOW,
                    },
                )

        return self.async_show_form(
            step_id="entity",
            data_schema=probatio.Schema(
                {probatio.Required(CONF_LOCATION_ENTITY): LOCATION_ENTITY_SELECTOR}
            ),
            errors=errors,
        )

    async def async_step_coordinates(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure the entry using fixed coordinates."""
        if user_input is not None:
            location: dict[str, Any] = user_input[CONF_LOCATION]
            await self.async_set_unique_id(
                f"{location[CONF_LATITUDE]}-{location[CONF_LONGITUDE]}"
            )
            self._abort_if_unique_id_configured(reload_on_update=False)

            data = {
                CONF_CONFIG_TYPE: CONFIG_TYPE_COORDINATES,
                CONF_NAME: user_input[CONF_NAME],
                CONF_LATITUDE: location[CONF_LATITUDE],
                CONF_LONGITUDE: location[CONF_LONGITUDE],
            }

            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data=data,
                options={
                    CONF_RADIUS: DEFAULT_RADIUS,
                    CONF_MAX_TRACKED_LIGHTNINGS: DEFAULT_MAX_TRACKED_LIGHTNINGS,
                    CONF_TIME_WINDOW: DEFAULT_TIME_WINDOW,
                },
            )

        return self.async_show_form(
            step_id="coordinates",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {
                        probatio.Required(
                            CONF_NAME,
                            default=self.hass.config.location_name,
                        ): str,
                        probatio.Required(CONF_LOCATION): LOCATION_SELECTOR,
                    }
                ),
                {
                    CONF_LOCATION: {
                        CONF_LATITUDE: self.hass.config.latitude,
                        CONF_LONGITUDE: self.hass.config.longitude,
                    }
                },
            ),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle reconfiguration of an existing entry (coordinates only)."""
        entry = self._get_reconfigure_entry()

        # Only coordinate entries can be reconfigured this way.
        # Entity entries show a read-only notice and abort immediately.
        config_type = entry.data[CONF_CONFIG_TYPE]
        if config_type == CONFIG_TYPE_ENTITY:
            return self.async_abort(reason="reconfigure_not_supported")

        if user_input is not None:
            location: dict[str, Any] = user_input[CONF_LOCATION]
            unique_id = f"{location[CONF_LATITUDE]}-{location[CONF_LONGITUDE]}"
            # The check would match the entry being reconfigured and abort
            # when the location is submitted unchanged.
            if unique_id != entry.unique_id:
                await self.async_set_unique_id(unique_id)
                self._abort_if_unique_id_configured(reload_on_update=False)
            return self.async_update_and_abort(
                entry,
                unique_id=unique_id,
                data_updates={
                    CONF_LATITUDE: location[CONF_LATITUDE],
                    CONF_LONGITUDE: location[CONF_LONGITUDE],
                },
            )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                data_schema=probatio.Schema(
                    {probatio.Required(CONF_LOCATION): LOCATION_SELECTOR}
                ),
                suggested_values={
                    CONF_LOCATION: {
                        CONF_LATITUDE: entry.data[CONF_LATITUDE],
                        CONF_LONGITUDE: entry.data[CONF_LONGITUDE],
                    }
                },
            ),
            description_placeholders={"name": entry.title},
        )

    @staticmethod
    def async_get_options_flow(_config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return BlitzortungOptionsFlowHandler()


class BlitzortungOptionsFlowHandler(OptionsFlow):
    """Handle an options flow for Blitzortung."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        imperial = self.hass.config.units == IMPERIAL_SYSTEM
        max_radius = radius_max(imperial)
        # NumberSelector enforces min/max in the UI and on submit, but always
        # returns float (even with step=1). Coerce back to int — downstream
        # uses (Strikes capacity, slice indexing, time arithmetic) all assume
        # integer values. The trailing probatio.Range is backend defense-in-depth:
        # the selector only guards the UI path, so a value submitted via YAML
        # import or the API (which bypasses the selector) is still bounded.
        options_schema = probatio.Schema(
            {
                probatio.Required(
                    CONF_RADIUS,
                    default=self.config_entry.options.get(CONF_RADIUS, DEFAULT_RADIUS),
                ): probatio.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            mode=selector.NumberSelectorMode.SLIDER,
                            min=RADIUS_MIN,
                            max=max_radius,
                            step=10,
                            unit_of_measurement=UnitOfLength.MILES
                            if imperial
                            else UnitOfLength.KILOMETERS,
                        ),
                    ),
                    probatio.Coerce(int),
                    probatio.Range(min=RADIUS_MIN, max=max_radius),
                ),
                probatio.Optional(
                    CONF_TIME_WINDOW,
                    default=self.config_entry.options.get(
                        CONF_TIME_WINDOW,
                        DEFAULT_TIME_WINDOW,
                    ),
                ): probatio.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            mode=selector.NumberSelectorMode.SLIDER,
                            min=TIME_WINDOW_MIN,
                            max=TIME_WINDOW_MAX,
                            step=10,
                            unit_of_measurement=UnitOfTime.MINUTES,
                        ),
                    ),
                    probatio.Coerce(int),
                    probatio.Range(min=TIME_WINDOW_MIN, max=TIME_WINDOW_MAX),
                ),
                probatio.Optional(
                    CONF_MAX_TRACKED_LIGHTNINGS,
                    default=self.config_entry.options.get(
                        CONF_MAX_TRACKED_LIGHTNINGS,
                        DEFAULT_MAX_TRACKED_LIGHTNINGS,
                    ),
                ): probatio.All(
                    selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            mode=selector.NumberSelectorMode.SLIDER,
                            min=MAX_TRACKED_LIGHTNINGS_MIN,
                            max=MAX_TRACKED_LIGHTNINGS_MAX,
                            step=100,
                        ),
                    ),
                    probatio.Coerce(int),
                    probatio.Range(
                        min=MAX_TRACKED_LIGHTNINGS_MIN, max=MAX_TRACKED_LIGHTNINGS_MAX
                    ),
                ),
            }
        )

        # Clamp the values we *render* into the slider's range, but only for
        # display. A pre-existing entry can hold a value above the current
        # max (e.g. max_tracked_lightnings=10000 saved before the cap was
        # lowered to 1000). The slider can't represent an out-of-range value,
        # so render it pinned to the cap. The stored config is left untouched:
        # async_show_form never writes, and the real value is only overwritten
        # if the user explicitly saves (which then submits the in-range value).
        opts = self.config_entry.options
        suggested = {
            CONF_RADIUS: _clamp(
                opts.get(CONF_RADIUS, DEFAULT_RADIUS), RADIUS_MIN, max_radius
            ),
            CONF_TIME_WINDOW: _clamp(
                opts.get(CONF_TIME_WINDOW, DEFAULT_TIME_WINDOW),
                TIME_WINDOW_MIN,
                TIME_WINDOW_MAX,
            ),
            CONF_MAX_TRACKED_LIGHTNINGS: _clamp(
                opts.get(CONF_MAX_TRACKED_LIGHTNINGS, DEFAULT_MAX_TRACKED_LIGHTNINGS),
                MAX_TRACKED_LIGHTNINGS_MIN,
                MAX_TRACKED_LIGHTNINGS_MAX,
            ),
        }

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(options_schema, suggested),
        )


class BlitzortungNoUniqueIdError(HomeAssistantError):
    """Raised when the selected entity does not have a unique ID."""


class BlitzortungNoCoordinatesError(HomeAssistantError):
    """Raised when the selected entity does not have coordinates."""
