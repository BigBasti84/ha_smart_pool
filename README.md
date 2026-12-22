# Smart Pool Pump

Home Assistant custom integration that controls a **Vistapool** pool pump: summer filtration
via the pool's own schedule (volume and water temperature), PV heating, winter runtime and
frost protection, robust against Vistapool cloud unavailability, with a test mode and a
decision log. See `docs/LOGIC.md`.

## Installation with HACS

1. Open HACS in Home Assistant.
2. Add custom repository `BigBasti84/ha_smart_pool` as type `Integration`.
3. Install the latest release.
4. Restart Home Assistant.
5. Add integration: Settings -> Devices & Services -> Add Integration -> Smart Pool Pump.

## Repository Structure

- `custom_components/smart_pool_pump/logic.py` – pure decision logic (unit tested)
- `custom_components/smart_pool_pump/controller.py` – HA glue: lifecycle (setup/unload, triggers, store, settings) and the evaluation run
- `custom_components/smart_pool_pump/pool_state.py`, `writer.py`, `verification.py`, `manual.py`, `notifications.py`, `status.py`, `util.py` – the controller's parts: reading the pool, writing, read-back verification and pump check, manual-change detection, decision log and notifications, status attributes
- `custom_components/smart_pool_pump/price_plan.py` – pure planner of the price-optimised schedule (unit tested); `pricing.py` – Tibber prices, PV forecast, plan in effect
- `custom_components/smart_pool_pump/tracking.py` – HA-free bookkeeping (own writes, pending verification, retry backoff)
- `tests/` – pytest unit tests (`python -m pytest tests`)
- `docs/LOGIC.md` – states, priorities, options, migration

## Notes

- Price optimization (`switch.smart_pool_price_optimization`, on by default) plans the daily schedule by Tibber price and Forecast.Solar. Without Tibber prices the fixed schedule is used. `sensor.smart_pool_price_savings_today`, `_month` and `_total` show the measured savings.
- Test mode (`switch.smart_pool_test_mode`, on by default) logs every decision without writing to the pool.
