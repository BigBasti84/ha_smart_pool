"""Config and options flow for Smart Pool Pump."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_BACKWASH_INTERVAL_SUMMER_DAYS,
    CONF_BACKWASH_INTERVAL_WINTER_DAYS,
    CONF_EXTREME_FROST_TEMP_C,
    CONF_FLOW_MEDIUM_M3H,
    CONF_FROST_EXIT_DELAY_MIN,
    CONF_FROST_HYSTERESIS_C,
    CONF_FROST_TEMP_C,
    CONF_HEAT_MIN_SWITCH_MIN,
    CONF_HEAT_TARGET_C,
    CONF_HEAT_TARGET_NUMBER,
    CONF_HOLD_DURATION_MIN,
    CONF_INTERVAL_ENDS,
    CONF_INTERVAL_SPEEDS,
    CONF_INTERVAL_STARTS,
    CONF_NOTIFY_SERVICE,
    CONF_OUTDOOR_FALLBACK_OFFSET_C,
    CONF_OUTDOOR_MAX_AGE_MIN,
    CONF_OUTDOOR_TEMP_FALLBACK_SENSOR,
    CONF_OUTDOOR_TEMP_SENSOR,
    CONF_OUTDOOR_WEATHER,
    CONF_POOL_TEMP_SENSOR,
    CONF_POOL_TEMP_SETTLE_MIN,
    CONF_POOL_VOLUME_M3,
    CONF_PRICE_MAX_GAP_H,
    CONF_PRICE_MIN_BLOCK_MIN,
    CONF_PUMP_MIN_POWER_W,
    CONF_PUMP_MODE_SELECT,
    CONF_PUMP_POWER_SENSOR,
    CONF_PUMP_RUNNING_SENSOR,
    CONF_PUMP_SPEED_SELECT,
    CONF_PUMP_SWITCH,
    CONF_PUMP_VERIFY_S,
    CONF_PV_FREE_POWER_W,
    CONF_REAPPLY_AFTER_S,
    CONF_VERIFY_SETTLE_S,
    CONF_REFILL_1_END,
    CONF_REFILL_1_START,
    CONF_REFILL_2_END,
    CONF_REFILL_2_START,
    CONF_SCHEDULE_THRESHOLD_MIN,
    CONF_SOLAR_EXCESS_SENSOR,
    CONF_STARTUP_GRACE_MIN,
    CONF_SUMMER_MAX_RUNTIME_MIN,
    CONF_SUMMER_MIN_RUNTIME_MIN,
    CONF_SUMMER_WINDOW_END,
    CONF_SUMMER_WINDOW_START,
    CONF_UPDATE_INTERVAL_MIN,
    CONF_RETRY_DELAY_INVALID_MIN,
    CONF_RETRY_DELAY_MIN,
    CONF_RETRY_MAX_ATTEMPTS,
    CONF_VERIFY_TIMEOUT_MIN,
    CONF_WINTER_DAY_LENGTH_MIN,
    CONF_WINTER_DAY_START,
    CONF_WINTER_NIGHT_PAUSE_MIN,
    CONF_WINTER_NIGHT_START,
    CONF_WINTER_RUNTIME_MIN,
    CONFIG_MINOR_VERSION,
    CONFIG_VERSION,
    DEFAULTS,
    DOMAIN,
)

OPTIONAL_KEYS = {CONF_OUTDOOR_WEATHER, CONF_OUTDOOR_TEMP_FALLBACK_SENSOR, CONF_SOLAR_EXCESS_SENSOR, CONF_NOTIFY_SERVICE}


def _ent(domain: str | list[str]) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domain))


def _num(lo: float, hi: float, step: float, unit: str | None = None) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(min=lo, max=hi, step=step, unit_of_measurement=unit,
                                      mode=selector.NumberSelectorMode.BOX)
    )


_TIME = selector.TimeSelector()


def _step_fields() -> dict[str, list[tuple[str, Any]]]:
    hardware: list[tuple[str, Any]] = [
        (CONF_PUMP_MODE_SELECT, _ent("select")),
        (CONF_PUMP_SWITCH, _ent("switch")),
        (CONF_PUMP_SPEED_SELECT, _ent("select")),
    ]
    for i in range(3):
        hardware += [
            (CONF_INTERVAL_STARTS[i], _ent("time")),
            (CONF_INTERVAL_ENDS[i], _ent("time")),
            (CONF_INTERVAL_SPEEDS[i], _ent("select")),
        ]
    hardware += [
        (CONF_HEAT_TARGET_NUMBER, _ent("number")),
        (CONF_PUMP_RUNNING_SENSOR, _ent(["binary_sensor", "switch"])),
        (CONF_POOL_TEMP_SENSOR, _ent("sensor")),
        (CONF_PUMP_POWER_SENSOR, _ent("sensor")),
    ]
    return {
        "hardware": hardware,
        "sources": [
            (CONF_OUTDOOR_TEMP_SENSOR, _ent("sensor")),
            (CONF_OUTDOOR_WEATHER, _ent("weather")),
            (CONF_OUTDOOR_TEMP_FALLBACK_SENSOR, _ent("sensor")),
            (CONF_OUTDOOR_FALLBACK_OFFSET_C, _num(0, 10, 0.1, "°C")),
            (CONF_OUTDOOR_MAX_AGE_MIN, _num(10, 720, 5, "min")),
            (CONF_SOLAR_EXCESS_SENSOR, _ent(["binary_sensor", "switch", "input_boolean"])),
            (CONF_NOTIFY_SERVICE, selector.TextSelector()),
        ],
        "summer": [
            (CONF_POOL_VOLUME_M3, _num(1, 500, 0.5, "m³")),
            (CONF_FLOW_MEDIUM_M3H, _num(0.5, 50, 0.1, "m³/h")),
            (CONF_SUMMER_MIN_RUNTIME_MIN, _num(0, 1440, 5, "min")),
            (CONF_SUMMER_MAX_RUNTIME_MIN, _num(30, 1440, 5, "min")),
            (CONF_REFILL_1_START, _TIME),
            (CONF_REFILL_1_END, _TIME),
            (CONF_REFILL_2_START, _TIME),
            (CONF_REFILL_2_END, _TIME),
            (CONF_SCHEDULE_THRESHOLD_MIN, _num(0, 600, 5, "min")),
            (CONF_HEAT_TARGET_C, _num(5, 40, 1, "°C")),
            (CONF_HEAT_MIN_SWITCH_MIN, _num(0, 240, 1, "min")),
            (CONF_POOL_TEMP_SETTLE_MIN, _num(0, 60, 1, "min")),
        ],
        "winter": [
            (CONF_WINTER_RUNTIME_MIN, _num(0, 1440, 5, "min")),
            (CONF_WINTER_NIGHT_START, _TIME),
            (CONF_WINTER_NIGHT_PAUSE_MIN, _num(120, 720, 5, "min")),
            (CONF_WINTER_DAY_START, _TIME),
            (CONF_WINTER_DAY_LENGTH_MIN, _num(0, 720, 5, "min")),
            (CONF_FROST_TEMP_C, _num(-20, 15, 0.5, "°C")),
            (CONF_EXTREME_FROST_TEMP_C, _num(-30, 5, 0.5, "°C")),
            (CONF_FROST_HYSTERESIS_C, _num(0, 5, 0.1, "°C")),
            (CONF_FROST_EXIT_DELAY_MIN, _num(0, 240, 1, "min")),
            (CONF_STARTUP_GRACE_MIN, _num(0, 30, 1, "min")),
            (CONF_PUMP_MIN_POWER_W, _num(0, 3000, 5, "W")),
            (CONF_PUMP_VERIFY_S, _num(10, 600, 5, "s")),
        ],
        "price": [
            (CONF_SUMMER_WINDOW_START, _TIME),
            (CONF_SUMMER_WINDOW_END, _TIME),
            (CONF_PRICE_MIN_BLOCK_MIN, _num(15, 240, 15, "min")),
            (CONF_PRICE_MAX_GAP_H, _num(1, 24, 0.5, "h")),
            (CONF_PV_FREE_POWER_W, _num(0, 50000, 50, "W")),
        ],
        "timing": [
            (CONF_HOLD_DURATION_MIN, _num(5, 1440, 5, "min")),
            (CONF_VERIFY_TIMEOUT_MIN, _num(1, 240, 1, "min")),
            (CONF_REAPPLY_AFTER_S, _num(10, 3600, 10, "s")),
            (CONF_VERIFY_SETTLE_S, _num(0, 1800, 10, "s")),
            (CONF_UPDATE_INTERVAL_MIN, _num(1, 30, 1, "min")),
            (CONF_RETRY_DELAY_MIN, _num(5, 240, 5, "min")),
            (CONF_RETRY_DELAY_INVALID_MIN, _num(1, 240, 1, "min")),
            (CONF_RETRY_MAX_ATTEMPTS, _num(1, 10, 1)),
            (CONF_BACKWASH_INTERVAL_SUMMER_DAYS, _num(1, 90, 1, "d")),
            (CONF_BACKWASH_INTERVAL_WINTER_DAYS, _num(1, 180, 1, "d")),
        ],
    }


STEPS = ["hardware", "sources", "summer", "winter", "price", "timing"]


def _schema(step: str, current: dict[str, Any]) -> vol.Schema:
    fields: dict[Any, Any] = {}
    for key, sel in _step_fields()[step]:
        value = current.get(key, DEFAULTS.get(key))
        if key in OPTIONAL_KEYS:
            fields[vol.Optional(key, description={"suggested_value": value or None})] = sel
        else:
            fields[vol.Required(key, default=value)] = sel
    return vol.Schema(fields)


def _clean(step: str, user_input: dict[str, Any]) -> dict[str, Any]:
    out = dict(user_input)
    for key, _ in _step_fields()[step]:
        if key in OPTIONAL_KEYS and key not in out:
            out[key] = ""  # cleared optional field
    return out


class SmartPoolConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = CONFIG_VERSION
    MINOR_VERSION = CONFIG_MINOR_VERSION

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> SmartPoolOptionsFlow:
        return SmartPoolOptionsFlow(config_entry)

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self.async_step_hardware()

    async def _step(self, step: str, user_input: dict[str, Any] | None):
        if user_input is not None:
            self._data.update(_clean(step, user_input))
            idx = STEPS.index(step)
            if idx + 1 < len(STEPS):
                return await getattr(self, f"async_step_{STEPS[idx + 1]}")()
            return self.async_create_entry(title="Smart Pool", data={**DEFAULTS, **self._data})
        return self.async_show_form(step_id=step, data_schema=_schema(step, {**DEFAULTS, **self._data}))

    async def async_step_hardware(self, user_input=None):
        return await self._step("hardware", user_input)

    async def async_step_sources(self, user_input=None):
        return await self._step("sources", user_input)

    async def async_step_summer(self, user_input=None):
        return await self._step("summer", user_input)

    async def async_step_winter(self, user_input=None):
        return await self._step("winter", user_input)

    async def async_step_price(self, user_input=None):
        return await self._step("price", user_input)

    async def async_step_timing(self, user_input=None):
        return await self._step("timing", user_input)


class SmartPoolOptionsFlow(config_entries.OptionsFlow):
    """Same steps; saved as options (complete set, overrides entry data)."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry
        self._data: dict[str, Any] = {**DEFAULTS, **config_entry.data, **config_entry.options}

    async def _step(self, step: str, user_input: dict[str, Any] | None):
        if user_input is not None:
            self._data.update(_clean(step, user_input))
            idx = STEPS.index(step)
            if idx + 1 < len(STEPS):
                return await getattr(self, f"async_step_{STEPS[idx + 1]}")()
            return self.async_create_entry(title="", data=self._data)
        return self.async_show_form(step_id=step, data_schema=_schema(step, self._data))

    async def async_step_init(self, user_input=None):
        return await self.async_step_hardware()

    async def async_step_hardware(self, user_input=None):
        return await self._step("hardware", user_input)

    async def async_step_sources(self, user_input=None):
        return await self._step("sources", user_input)

    async def async_step_summer(self, user_input=None):
        return await self._step("summer", user_input)

    async def async_step_winter(self, user_input=None):
        return await self._step("winter", user_input)

    async def async_step_price(self, user_input=None):
        return await self._step("price", user_input)

    async def async_step_timing(self, user_input=None):
        return await self._step("timing", user_input)
