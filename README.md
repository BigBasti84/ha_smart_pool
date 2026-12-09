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
- `custom_components/smart_pool_pump/controller.py` – HA glue: inputs, writes, verification
- `tests/` – pytest unit tests (`python -m pytest tests`)
- `docs/LOGIC.md` – states, priorities, options, migration

## Notes

- Test mode (`switch.smart_pool_test_mode`, on by default) logs every decision without writing to the pool.
