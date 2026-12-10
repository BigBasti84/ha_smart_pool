"""Config entry migration v1 (0.5.x) -> v2 (1.0.0)."""

from conftest import const as C
from conftest import migration as M

# Shape of the live v0.5.2 entry (entry.data, options empty).
V1 = {
    "pump_switch_entity": "switch.pool_filtration_2",
    "pump_mode_select_entity": "select.pool_pumpenmodus",
    "pump_speed_select_entity": "select.pool_filtrationstimergeschwindigkeit_1",
    "outdoor_temp_sensor_entity": "sensor.weather_station_netatmo_outdoor_temperatur",
    "pool_temp_sensor_entity": "sensor.pool_temperatur",
    "solar_excess_sensor_entity": "binary_sensor.pv_excess_control_pool_heating_active",
    "backwash_sensor_entity": "binary_sensor.pool_ruckspulung",
    "update_interval_minutes": 5,
    "test_mode": True,
    "notify_service": "",
    "slot1_start_entity": "time.pool_filtrationsintervall_1_start",
    "winter_min_runtime_minutes": 240,
    "freeze_temp_c": 2.0,
    "extreme_freeze_temp_c": -10.0,
    "summer_pool_volume_m3": 45.0,
    "summer_pump_flow_m3h": 12.0,
    "pump_flow_factor_medium": 50,
    "summer_min_runtime_minutes": 120,
    "summer_max_runtime_minutes": 720,
    "summer_heat_target_temp_c": 31.5,
    "summer_mandatory_2_start": "19:00",
}


def test_migration_keeps_values_and_fills_defaults():
    new = M.migrate_v1_data(V1)
    assert new[C.CONF_PUMP_SWITCH] == "switch.pool_filtration_2"
    assert new[C.CONF_PUMP_MODE_SELECT] == "select.pool_pumpenmodus"
    # v1 speed select pointed at a timer speed; v2 uses the manual speed select
    assert new[C.CONF_PUMP_SPEED_SELECT] == "select.pool_pumpendrehzahl"
    assert new[C.CONF_FLOW_MEDIUM_M3H] == 6.0
    assert new[C.CONF_HEAT_TARGET_C] == 32  # step 1 °C on the pool
    assert new[C.CONF_WINTER_RUNTIME_MIN] == 240
    assert new[C.CONF_FROST_TEMP_C] == 2.0
    assert new[C.CONF_OUTDOOR_WEATHER] == "weather.forecast_home"
    assert new[C.CONF_REFILL_2_START] == "18:00"  # spec default, not the v1 mandatory window
    assert new[C.CONF_UPDATE_INTERVAL_MIN] == 1


def test_migration_drops_unused_v1_keys():
    new = M.migrate_v1_data(V1)
    for gone in ("backwash_sensor_entity", "test_mode", "summer_pump_flow_m3h", "pump_flow_factor_medium",
                 "summer_mandatory_2_start", "summer_heat_target_temp_c"):
        assert gone not in new
    assert set(new) == set(C.DEFAULTS)


# Interval mapping of the live entry before 1.0.2 (interval 3 swapped, carried over from 0.5.x).
LIVE_INTERVALS = {
    C.CONF_INTERVAL_STARTS[0]: "time.pool_filtrationsintervall_1_start",
    C.CONF_INTERVAL_ENDS[0]: "time.pool_filtrationsintervall_1_ende",
    C.CONF_INTERVAL_STARTS[1]: "time.pool_filtrationsintervall_2_start",
    C.CONF_INTERVAL_ENDS[1]: "time.pool_filtrationsintervall_2_ende",
    C.CONF_INTERVAL_STARTS[2]: "time.pool_filtrationsintervall_3_ende",
    C.CONF_INTERVAL_ENDS[2]: "time.pool_filtrationsintervall_3_start",
}


def test_fix_swapped_intervals_live_entry():
    new, swapped = M.fix_swapped_intervals({**C.DEFAULTS, **LIVE_INTERVALS})
    assert swapped == [3]
    for i in range(3):
        assert new[C.CONF_INTERVAL_STARTS[i]] == C.DEFAULTS[C.CONF_INTERVAL_STARTS[i]]
        assert new[C.CONF_INTERVAL_ENDS[i]] == C.DEFAULTS[C.CONF_INTERVAL_ENDS[i]]
    assert new[C.CONF_INTERVAL_STARTS[2]].endswith("_3_start")
    assert new[C.CONF_INTERVAL_ENDS[2]].endswith("_3_ende")


def test_fix_swapped_intervals_leaves_correct_and_unclear_mappings():
    new, swapped = M.fix_swapped_intervals(dict(C.DEFAULTS))
    assert swapped == [] and new == C.DEFAULTS
    # Not clearly swapped (only one side looks wrong, or custom names): unchanged.
    odd = {**C.DEFAULTS, C.CONF_INTERVAL_STARTS[0]: "time.custom_a", C.CONF_INTERVAL_ENDS[0]: "time.x_start"}
    assert M.fix_swapped_intervals(odd) == (odd, [])


def test_migration_v1_fixes_swapped_interval():
    old = dict(V1)
    old.update({
        "slot3_start_entity": "time.pool_filtrationsintervall_3_ende",
        "slot3_end_entity": "time.pool_filtrationsintervall_3_start",
    })
    new = M.migrate_v1_data(old)
    assert new[C.CONF_INTERVAL_STARTS[2]] == "time.pool_filtrationsintervall_3_start"
    assert new[C.CONF_INTERVAL_ENDS[2]] == "time.pool_filtrationsintervall_3_ende"


def test_winter_night_start_old_default_moves_to_01_00():
    # 1.0.6: the old default 22:00 (one night block) becomes the new default 01:00
    for old in ("22:00", "22:00:00"):
        new, changed = M.migrate_winter_night_start({C.CONF_WINTER_NIGHT_START: old, "x": 1})
        assert changed and new[C.CONF_WINTER_NIGHT_START] == "01:00" and new["x"] == 1
    # a value the user chose is kept; missing key is left alone (DEFAULTS apply)
    for kept in ({C.CONF_WINTER_NIGHT_START: "23:00"}, {}):
        new, changed = M.migrate_winter_night_start(kept)
        assert not changed and new == kept
    assert C.CONFIG_MINOR_VERSION >= 4


def test_verify_settle_old_default_moves_to_180():
    for old in ({C.CONF_VERIFY_SETTLE_S: 90, "x": 1}, {C.CONF_VERIFY_SETTLE_S: 90.0}):
        new, changed = M.migrate_verify_settle(old)
        assert changed and new[C.CONF_VERIFY_SETTLE_S] == 180
    for kept in ({C.CONF_VERIFY_SETTLE_S: 120}, {}, {C.CONF_VERIFY_SETTLE_S: None}):
        new, changed = M.migrate_verify_settle(kept)
        assert not changed and new == kept
    assert C.DEFAULTS[C.CONF_VERIFY_SETTLE_S] == 180 and C.CONFIG_MINOR_VERSION == 5
