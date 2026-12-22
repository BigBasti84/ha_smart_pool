"""Entity ID generation (documented IDs) and the one-time 1.0.0 -> 1.0.1 rename."""

from conftest import const as C
from conftest import migration as M

DOCUMENTED = {
    "switch.smart_pool_test_mode",
    "switch.smart_pool_detailed_log",
    "sensor.smart_pool_status",
    "sensor.smart_pool_decision_log",
    "sensor.smart_pool_unavailability",
    "binary_sensor.smart_pool_manual_hold",
    "sensor.smart_pool_manual_hold_until",
    "button.smart_pool_cancel_manual_hold",
    "binary_sensor.smart_pool_pump_verified_running",
}
KEPT = {
    "select.smart_pool_season_mode",
    "select.smart_pool_summer_heating",
    "sensor.smart_pool_actual_runtime",
    "sensor.smart_pool_backwash_reminder",
    "button.smart_pool_backwash_done",
}
NEW_1_1_0 = {"switch.smart_pool_price_optimization"}
NEW_1_2_0 = {
    "sensor.smart_pool_price_savings_today",
    "sensor.smart_pool_price_savings_month",
    "sensor.smart_pool_price_savings_total",
}

# Registry after the 1.0.0 install (device-name prefix on the new entities).
LIVE_1_0_0 = {
    C.UID_SEASON: "select.smart_pool_season_mode",
    C.UID_HEATING: "select.smart_pool_summer_heating",
    C.UID_ACTUAL_RUNTIME: "sensor.smart_pool_actual_runtime",
    C.UID_BACKWASH: "sensor.smart_pool_backwash_reminder",
    C.UID_BACKWASH_DONE: "button.smart_pool_backwash_done",
    C.UID_TEST_MODE: "switch.pool_smart_pool_test_mode",
    C.UID_DETAILED_LOG: "switch.pool_smart_pool_detailed_log",
    C.UID_STATUS: "sensor.pool_smart_pool_status",
    C.UID_DECISION_LOG: "sensor.pool_smart_pool_decision_log",
    C.UID_UNAVAILABILITY: "sensor.pool_smart_pool_unavailability",
    C.UID_HOLD_ACTIVE: "binary_sensor.pool_smart_pool_manual_hold",
    C.UID_HOLD_UNTIL: "sensor.pool_smart_pool_manual_hold_until",
    C.UID_CANCEL_HOLD: "button.pool_smart_pool_cancel_manual_hold",
    C.UID_PUMP_VERIFIED: "binary_sensor.pool_smart_pool_pump_verified_running",
}


def test_every_entity_has_its_documented_id():
    assert set(C.ENTITY_IDS.values()) == DOCUMENTED | KEPT | NEW_1_1_0 | NEW_1_2_0
    assert len(set(C.ENTITY_IDS.values())) == len(C.ENTITY_IDS)  # no duplicates
    # platform of the entity ID matches the platform the unique_id is created on
    assert {(eid.split(".")[0], uid) for uid, eid in C.ENTITY_IDS.items()} == C.CURRENT_ENTITIES
    # independent of the device name
    assert all(eid.split(".")[1].startswith("smart_pool_") for eid in C.ENTITY_IDS.values())


def test_rename_of_live_1_0_0_registry():
    renames, skipped = M.entity_id_renames(LIVE_1_0_0, lambda eid: False)
    assert skipped == []
    assert {new for _, new in renames} == DOCUMENTED
    assert {old for old, _ in renames} == {LIVE_1_0_0[uid] for uid in C.RENAMED_IN_1_0_1}
    # kept entities are never touched
    assert not {old for old, _ in renames} & KEPT


def test_rename_skips_taken_target_and_is_idempotent():
    taken = {"sensor.smart_pool_status"}
    renames, skipped = M.entity_id_renames(LIVE_1_0_0, lambda eid: eid in taken)
    assert ("sensor.pool_smart_pool_status", "sensor.smart_pool_status") in skipped
    assert "sensor.smart_pool_status" not in {new for _, new in renames}
    # already migrated (or fresh install): nothing to do
    assert M.entity_id_renames(dict((uid, C.ENTITY_IDS[uid]) for uid in C.ENTITY_IDS), lambda eid: True) == ([], [])
    # entities missing from the registry are ignored
    assert M.entity_id_renames({}, lambda eid: False) == ([], [])


def test_minor_version():
    assert (C.CONFIG_VERSION, C.CONFIG_MINOR_VERSION) == (2, 5)
