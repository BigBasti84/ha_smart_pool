"""Constants for Smart Pool Pump (Vistapool)."""

from __future__ import annotations

DOMAIN = "smart_pool_pump"
PLATFORMS = ["sensor", "binary_sensor", "select", "button", "switch"]

CONFIG_VERSION = 2
# Minor 2 (1.0.1): one-time rename of the 1.0.0 entity IDs to the documented ones.
# Minor 3 (1.0.2): one-time fix of interval start/end entities mapped the wrong way round.
# Minor 4 (1.0.6): winter night start 22:00 (old default, single night block) -> 01:00 (new default).
# Minor 5 (1.0.7): verify settle time 90 s (old default) -> 180 s (later revert decision).
CONFIG_MINOR_VERSION = 5

DEVICE_NAME = "Smart Pool"

# ---------------------------------------------------------------------------
# Config keys – Vistapool hardware
# ---------------------------------------------------------------------------
CONF_PUMP_MODE_SELECT = "pump_mode_select_entity"
CONF_PUMP_SWITCH = "pump_switch_entity"
CONF_PUMP_SPEED_SELECT = "pump_speed_select_entity"
CONF_INTERVAL_STARTS = ("interval1_start_entity", "interval2_start_entity", "interval3_start_entity")
CONF_INTERVAL_ENDS = ("interval1_end_entity", "interval2_end_entity", "interval3_end_entity")
CONF_INTERVAL_SPEEDS = ("interval1_speed_entity", "interval2_speed_entity", "interval3_speed_entity")
CONF_HEAT_TARGET_NUMBER = "heat_target_number_entity"
CONF_PUMP_RUNNING_SENSOR = "pump_running_sensor_entity"
CONF_POOL_TEMP_SENSOR = "pool_temp_sensor_entity"
CONF_PUMP_POWER_SENSOR = "pump_power_sensor_entity"

# Sources
CONF_OUTDOOR_TEMP_SENSOR = "outdoor_temp_sensor_entity"
CONF_OUTDOOR_WEATHER = "outdoor_weather_entity"
CONF_OUTDOOR_TEMP_FALLBACK_SENSOR = "outdoor_temp_fallback_sensor_entity"
CONF_OUTDOOR_MAX_AGE_MIN = "outdoor_max_age_minutes"
CONF_OUTDOOR_FALLBACK_OFFSET_C = "outdoor_fallback_offset_c"  # 1.0.10
CONF_SOLAR_EXCESS_SENSOR = "solar_excess_sensor_entity"
CONF_NOTIFY_SERVICE = "notify_service"

# Summer
CONF_POOL_VOLUME_M3 = "pool_volume_m3"
CONF_FLOW_MEDIUM_M3H = "flow_medium_m3h"
CONF_SUMMER_MIN_RUNTIME_MIN = "summer_min_runtime_minutes"
CONF_SUMMER_MAX_RUNTIME_MIN = "summer_max_runtime_minutes"
CONF_REFILL_1_START = "refill_1_start"
CONF_REFILL_1_END = "refill_1_end"
CONF_REFILL_2_START = "refill_2_start"
CONF_REFILL_2_END = "refill_2_end"
CONF_SCHEDULE_THRESHOLD_MIN = "schedule_change_threshold_minutes"
CONF_HEAT_TARGET_C = "heat_target_temp_c"
CONF_HEAT_MIN_SWITCH_MIN = "heat_min_switch_minutes"
CONF_POOL_TEMP_SETTLE_MIN = "pool_temp_settle_minutes"

# Winter / frost
CONF_WINTER_RUNTIME_MIN = "winter_runtime_minutes"
CONF_WINTER_NIGHT_START = "winter_night_start"
CONF_WINTER_NIGHT_PAUSE_MIN = "winter_night_pause_minutes"
CONF_WINTER_DAY_START = "winter_day_start"
CONF_WINTER_DAY_LENGTH_MIN = "winter_day_length_minutes"
CONF_FROST_TEMP_C = "frost_temp_c"
CONF_EXTREME_FROST_TEMP_C = "extreme_frost_temp_c"
CONF_FROST_HYSTERESIS_C = "frost_hysteresis_c"
CONF_FROST_EXIT_DELAY_MIN = "frost_exit_delay_minutes"  # 1.0.10
CONF_STARTUP_GRACE_MIN = "startup_grace_minutes"  # 1.0.12
CONF_PUMP_MIN_POWER_W = "pump_min_power_w"
CONF_PUMP_VERIFY_S = "pump_verify_seconds"

# Price optimization (1.1.0)
CONF_SUMMER_WINDOW_START = "summer_window_start"
CONF_SUMMER_WINDOW_END = "summer_window_end"
CONF_PRICE_MIN_BLOCK_MIN = "price_min_block_minutes"
CONF_PRICE_MAX_GAP_H = "price_max_gap_hours"
CONF_PV_FREE_POWER_W = "pv_free_power_w"

# Timing / behaviour
CONF_HOLD_DURATION_MIN = "manual_hold_minutes"
CONF_VERIFY_TIMEOUT_MIN = "verify_timeout_minutes"
CONF_REAPPLY_AFTER_S = "reapply_after_seconds"
CONF_VERIFY_SETTLE_S = "verify_settle_seconds"
CONF_UPDATE_INTERVAL_MIN = "update_interval_minutes"
CONF_RETRY_DELAY_MIN = "retry_delay_minutes"
CONF_RETRY_DELAY_INVALID_MIN = "retry_delay_invalid_minutes"  # 1.1.1: first schedule retry while the pool schedule is invalid
CONF_RETRY_MAX_ATTEMPTS = "retry_max_attempts"
CONF_BACKWASH_INTERVAL_SUMMER_DAYS = "backwash_interval_summer_days"
CONF_BACKWASH_INTERVAL_WINTER_DAYS = "backwash_interval_winter_days"

DEFAULTS: dict[str, object] = {
    CONF_PUMP_MODE_SELECT: "select.pool_pumpenmodus",
    CONF_PUMP_SWITCH: "switch.pool_filtration_2",
    CONF_PUMP_SPEED_SELECT: "select.pool_pumpendrehzahl",
    CONF_INTERVAL_STARTS[0]: "time.pool_filtrationsintervall_1_start",
    CONF_INTERVAL_STARTS[1]: "time.pool_filtrationsintervall_2_start",
    CONF_INTERVAL_STARTS[2]: "time.pool_filtrationsintervall_3_start",
    CONF_INTERVAL_ENDS[0]: "time.pool_filtrationsintervall_1_ende",
    CONF_INTERVAL_ENDS[1]: "time.pool_filtrationsintervall_2_ende",
    CONF_INTERVAL_ENDS[2]: "time.pool_filtrationsintervall_3_ende",
    CONF_INTERVAL_SPEEDS[0]: "select.pool_filtrationstimergeschwindigkeit_1",
    CONF_INTERVAL_SPEEDS[1]: "select.pool_filtrationstimergeschwindigkeit_2",
    CONF_INTERVAL_SPEEDS[2]: "select.pool_filtrationstimergeschwindigkeit_3",
    CONF_HEAT_TARGET_NUMBER: "number.pool_heizung_mindesttemperatur",
    CONF_PUMP_RUNNING_SENSOR: "binary_sensor.pool_filtration",
    CONF_POOL_TEMP_SENSOR: "sensor.pool_temperatur",
    CONF_PUMP_POWER_SENSOR: "sensor.pool_pumpe_leistung",
    CONF_OUTDOOR_TEMP_SENSOR: "sensor.weather_station_netatmo_outdoor_temperatur",
    CONF_OUTDOOR_WEATHER: "weather.forecast_home",
    CONF_OUTDOOR_TEMP_FALLBACK_SENSOR: "sensor.thermometer_garage_temperatur",
    CONF_OUTDOOR_MAX_AGE_MIN: 120,
    CONF_OUTDOOR_FALLBACK_OFFSET_C: 1.5,
    CONF_SOLAR_EXCESS_SENSOR: "binary_sensor.pv_excess_control_pool_heating_active",
    CONF_NOTIFY_SERVICE: "",
    CONF_POOL_VOLUME_M3: 45.0,
    CONF_FLOW_MEDIUM_M3H: 6.0,
    CONF_SUMMER_MIN_RUNTIME_MIN: 120,
    CONF_SUMMER_MAX_RUNTIME_MIN: 720,
    CONF_REFILL_1_START: "09:00",
    CONF_REFILL_1_END: "09:30",
    CONF_REFILL_2_START: "18:00",
    CONF_REFILL_2_END: "18:30",
    CONF_SCHEDULE_THRESHOLD_MIN: 60,
    CONF_HEAT_TARGET_C: 31,
    CONF_HEAT_MIN_SWITCH_MIN: 15,
    CONF_POOL_TEMP_SETTLE_MIN: 5,
    CONF_WINTER_RUNTIME_MIN: 240,
    CONF_WINTER_NIGHT_START: "01:00",
    CONF_WINTER_NIGHT_PAUSE_MIN: 120,
    CONF_WINTER_DAY_START: "13:00",
    CONF_WINTER_DAY_LENGTH_MIN: 60,
    CONF_FROST_TEMP_C: 2.0,
    CONF_EXTREME_FROST_TEMP_C: -10.0,
    CONF_FROST_HYSTERESIS_C: 1.0,
    CONF_FROST_EXIT_DELAY_MIN: 10,
    CONF_STARTUP_GRACE_MIN: 3,
    CONF_PUMP_MIN_POWER_W: 150,
    CONF_PUMP_VERIFY_S: 60,
    CONF_SUMMER_WINDOW_START: "08:00",
    CONF_SUMMER_WINDOW_END: "20:00",
    CONF_PRICE_MIN_BLOCK_MIN: 45,
    CONF_PRICE_MAX_GAP_H: 10,
    CONF_PV_FREE_POWER_W: 1000,
    CONF_HOLD_DURATION_MIN: 120,
    CONF_VERIFY_TIMEOUT_MIN: 15,
    CONF_REAPPLY_AFTER_S: 120,
    CONF_VERIFY_SETTLE_S: 180,
    CONF_UPDATE_INTERVAL_MIN: 1,
    CONF_RETRY_DELAY_MIN: 30,
    CONF_RETRY_DELAY_INVALID_MIN: 5,
    CONF_RETRY_MAX_ATTEMPTS: 4,
    CONF_BACKWASH_INTERVAL_SUMMER_DAYS: 10,
    CONF_BACKWASH_INTERVAL_WINTER_DAYS: 21,
}

# Hardware option values (Vistapool)
MODE_MANUAL = "manual"
MODE_AUTO = "auto"
MODE_HEAT = "heat"
SPEED_SLOW = "slow"
SPEED_MEDIUM = "medium"
SPEED_HIGH = "high"

# Season
SEASON_SUMMER = "summer"
SEASON_WINTER = "winter"
SEASON_OPTIONS = [SEASON_WINTER, SEASON_SUMMER]
DEFAULT_SEASON = SEASON_WINTER

HEATING_ON = "on"
HEATING_OFF = "off"
HEATING_OPTIONS = [HEATING_ON, HEATING_OFF]

# Signal sent once per tick to all entities of an entry
SIGNAL_UPDATE = "smart_pool_pump_update_{}"

# Keys kept from v0.x (dashboards use them) – unique_ids must not change
UID_SEASON = "smart_pool_season_mode"
UID_HEATING = "smart_pool_summer_heating"
UID_ACTUAL_RUNTIME = "smart_pool_actual_runtime"
UID_BACKWASH = "smart_pool_backwash_reminder"
UID_BACKWASH_DONE = "smart_pool_backwash_done"
# New in 1.0.0
UID_STATUS = "smart_pool_status"
UID_DECISION_LOG = "smart_pool_decision_log"
UID_UNAVAILABILITY = "smart_pool_unavailability"
UID_HOLD_UNTIL = "smart_pool_manual_hold_until"
UID_HOLD_ACTIVE = "smart_pool_manual_hold"
UID_PUMP_VERIFIED = "smart_pool_pump_verified_running"
UID_CANCEL_HOLD = "smart_pool_cancel_manual_hold"
UID_TEST_MODE = "smart_pool_test_mode_switch"
UID_DETAILED_LOG = "smart_pool_detailed_log"
# New in 1.1.0
UID_PRICE_OPTIMIZATION = "smart_pool_price_optimization"
# New in 1.2.0
UID_SAVINGS_TODAY = "smart_pool_price_savings_today"
UID_SAVINGS_MONTH = "smart_pool_price_savings_month"
UID_SAVINGS_TOTAL = "smart_pool_price_savings_total"

# (platform, unique_id) of every entity this version creates. Registry entries of
# this config entry that are not listed here are removed at setup (old v0.x entities).
CURRENT_ENTITIES = {
    ("select", UID_SEASON),
    ("select", UID_HEATING),
    ("sensor", UID_ACTUAL_RUNTIME),
    ("sensor", UID_BACKWASH),
    ("button", UID_BACKWASH_DONE),
    ("sensor", UID_STATUS),
    ("sensor", UID_DECISION_LOG),
    ("sensor", UID_UNAVAILABILITY),
    ("sensor", UID_HOLD_UNTIL),
    ("binary_sensor", UID_HOLD_ACTIVE),
    ("binary_sensor", UID_PUMP_VERIFIED),
    ("button", UID_CANCEL_HOLD),
    ("switch", UID_TEST_MODE),
    ("switch", UID_DETAILED_LOG),
    ("switch", UID_PRICE_OPTIMIZATION),
    ("sensor", UID_SAVINGS_TODAY),
    ("sensor", UID_SAVINGS_MONTH),
    ("sensor", UID_SAVINGS_TOTAL),
}

# Documented entity ID per unique_id. Set explicitly on the entities so the IDs do not
# depend on the device name (1.0.0 derived them from it, e.g. `sensor.pool_smart_pool_status`).
# Existing registry entries keep their entity ID; see RENAMED_IN_1_0_1 for the migration.
ENTITY_IDS = {
    UID_SEASON: "select.smart_pool_season_mode",
    UID_HEATING: "select.smart_pool_summer_heating",
    UID_ACTUAL_RUNTIME: "sensor.smart_pool_actual_runtime",
    UID_BACKWASH: "sensor.smart_pool_backwash_reminder",
    UID_BACKWASH_DONE: "button.smart_pool_backwash_done",
    UID_STATUS: "sensor.smart_pool_status",
    UID_DECISION_LOG: "sensor.smart_pool_decision_log",
    UID_UNAVAILABILITY: "sensor.smart_pool_unavailability",
    UID_HOLD_UNTIL: "sensor.smart_pool_manual_hold_until",
    UID_HOLD_ACTIVE: "binary_sensor.smart_pool_manual_hold",
    UID_PUMP_VERIFIED: "binary_sensor.smart_pool_pump_verified_running",
    UID_CANCEL_HOLD: "button.smart_pool_cancel_manual_hold",
    UID_TEST_MODE: "switch.smart_pool_test_mode",
    UID_DETAILED_LOG: "switch.smart_pool_detailed_log",
    UID_PRICE_OPTIMIZATION: "switch.smart_pool_price_optimization",
    UID_SAVINGS_TODAY: "sensor.smart_pool_price_savings_today",
    UID_SAVINGS_MONTH: "sensor.smart_pool_price_savings_month",
    UID_SAVINGS_TOTAL: "sensor.smart_pool_price_savings_total",
}

# Entities new in 1.0.0 whose registry entries are renamed once to ENTITY_IDS (config entry 2.1 -> 2.2).
RENAMED_IN_1_0_1 = (
    UID_TEST_MODE,
    UID_DETAILED_LOG,
    UID_STATUS,
    UID_DECISION_LOG,
    UID_UNAVAILABILITY,
    UID_HOLD_ACTIVE,
    UID_HOLD_UNTIL,
    UID_CANCEL_HOLD,
    UID_PUMP_VERIFIED,
)
