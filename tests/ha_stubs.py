"""Minimal Home Assistant stand-ins so the controller can be imported and run without HA.

Installed into `sys.modules` by conftest.py before the controller modules are loaded.
The stand-ins record what the controller does (service calls, timers, listeners,
dispatcher signals, store writes) on the `FakeHass` object, and the clock
(`dt_util.now()`) is set by the tests through `clock`.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import sys
import types

UTC = _dt.timezone.utc


class Clock:
    """`dt_util.now()` returns `clock.now`; tests move it with `clock.tick()`."""

    def __init__(self) -> None:
        self.now = _dt.datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    def set(self, value: _dt.datetime) -> None:
        self.now = value

    def tick(self, **kwargs) -> _dt.datetime:
        self.now = self.now + _dt.timedelta(**kwargs)
        return self.now


clock = Clock()


class Context:
    _counter = 0

    def __init__(self, user_id=None, parent_id=None, id=None) -> None:  # noqa: A002 - HA's signature
        Context._counter += 1
        self.id = id or f"ctx{Context._counter}"
        self.user_id = user_id
        self.parent_id = parent_id


class State:
    def __init__(self, entity_id, state, attributes=None, context=None, last_updated=None) -> None:
        self.entity_id = entity_id
        self.state = state
        self.attributes = dict(attributes or {})
        self.context = context or Context()
        self.last_updated = last_updated or clock.now
        self.last_reported = self.last_updated


class Event:
    def __init__(self, data) -> None:
        self.data = data


def callback(func):
    return func


class FakeStates:
    def __init__(self) -> None:
        self.data = {}

    def set(self, entity_id, state, attributes=None, context=None, last_updated=None) -> State:
        new = State(entity_id, str(state), attributes, context, last_updated)
        self.data[entity_id] = new
        return new

    def remove(self, entity_id) -> None:
        self.data.pop(entity_id, None)

    def get(self, entity_id):
        return self.data.get(entity_id)


class FakeServices:
    """Records every call. Entity writes are applied to the states (like the optimistic
    Vistapool entities) unless the entity is in `ignore`; entities in `fail` raise.
    `on_write(entity_id, value, context)` is called after a write was applied."""

    def __init__(self, hass) -> None:
        self.hass = hass
        self.calls = []
        self.registered = set()
        self.ignore = set()
        self.fail = set()
        self.fail_services = set()
        self.on_write = None
        self.responses = {}  # (domain, service) -> response data

    def has_service(self, domain, service) -> bool:
        return (domain, service) in self.registered

    def writes(self):
        """(entity_id, value) of the entity writes, in call order."""
        return [(c["entity_id"], c["value"]) for c in self.calls if c["entity_id"]]

    def by_domain(self, domain, service=None):
        return [c for c in self.calls if c["domain"] == domain and (service is None or c["service"] == service)]

    async def async_call(self, domain, service, data, blocking=False, context=None, return_response=False):
        entity_id = data.get("entity_id") if domain in ("time", "select", "number", "switch") else None
        value = None
        if entity_id:
            if service == "set_value":
                value = str(data["time"]) if domain == "time" else str(data["value"])
            elif service == "select_option":
                value = data["option"]
            else:
                value = "on" if service == "turn_on" else "off"
        self.calls.append({"domain": domain, "service": service, "data": dict(data), "blocking": blocking,
                           "context": context, "entity_id": entity_id, "value": value, "at": clock.now})
        if (domain, service) in self.fail_services:
            raise RuntimeError(f"{domain}.{service} failed")
        if return_response:
            return self.responses.get((domain, service))
        if not entity_id:
            return
        if entity_id in self.fail:
            raise RuntimeError(f"cannot write {entity_id}")
        if entity_id not in self.ignore:
            self.hass.states.set(entity_id, value, context=context)
            if self.on_write is not None:
                self.on_write(entity_id, value, context)


class FakeBus:
    def __init__(self) -> None:
        self.listeners = []

    def async_listen_once(self, event_type, action):
        entry = (event_type, action)
        self.listeners.append(entry)
        return lambda: self.listeners.remove(entry) if entry in self.listeners else None


class FakeConfigEntries:
    def __init__(self) -> None:
        self.entries = {}  # domain -> entries

    def async_entries(self, domain):
        return self.entries.get(domain, [])


class FakeHass:
    def __init__(self) -> None:
        self.states = FakeStates()
        self.services = FakeServices(self)
        self.bus = FakeBus()
        self.config_entries = FakeConfigEntries()
        self.solar_forecast = {}  # wh_hours of the forecast_solar energy platform
        self.is_running = True
        self.timers = []  # async_call_later
        self.tracked = []  # async_track_state_change_event: (entity_ids, action)
        self.time_listeners = []  # interval / time change listeners
        self.dispatched = []  # async_dispatcher_send signals
        self.tasks = []
        self.stores = {}  # key -> stored data
        self.delayed_saves = []  # (key, delay)
        self.saved = []  # (key, data) of async_save
        self.status_entity = None  # entity registry lookup of the status sensor

    def async_create_task(self, coro):
        task = asyncio.ensure_future(coro)
        self.tasks.append(task)
        return task

    async def async_add_executor_job(self, func, *args):
        return func(*args)

    async def drain(self) -> None:
        """Wait for every task the controller started (evaluations, logbook calls)."""
        while self.tasks:
            tasks, self.tasks = self.tasks, []
            await asyncio.gather(*tasks)

    def pending_timers(self):
        return [t for t in self.timers if not t["cancelled"] and not t["fired"]]

    def fire(self, timer) -> None:
        timer["fired"] = True
        timer["action"](clock.now)


class FakeEntry:
    def __init__(self, data=None, options=None, entry_id="entry1") -> None:
        self.entry_id = entry_id
        self.data = dict(data or {})
        self.options = dict(options or {})

    def async_create_background_task(self, hass, coro, name):
        return hass.async_create_task(coro)


class Store:
    def __init__(self, hass, version, key, *args, **kwargs) -> None:
        self.hass = hass
        self.version = version
        self.key = key

    def __class_getitem__(cls, _item):
        return cls

    async def async_load(self):
        return self.hass.stores.get(self.key)

    async def async_save(self, data) -> None:
        self.hass.stores[self.key] = data
        self.hass.saved.append((self.key, data))

    def async_delay_save(self, data_func, delay=0) -> None:
        self.hass.delayed_saves.append((self.key, delay, data_func))


class _Registry:
    def __init__(self, hass) -> None:
        self.hass = hass

    def async_get_entity_id(self, domain, platform, unique_id):
        return self.hass.status_entity


def _er_async_get(hass):
    return _Registry(hass)


def async_dispatcher_send(hass, signal, *args) -> None:
    hass.dispatched.append(signal)


def async_call_later(hass, delay, action):
    entry = {"delay": delay, "action": action, "cancelled": False, "fired": False}
    hass.timers.append(entry)

    def _cancel() -> None:
        entry["cancelled"] = True

    return _cancel


def async_track_state_change_event(hass, entity_ids, action):
    entry = (list(entity_ids), action)
    hass.tracked.append(entry)
    return lambda: hass.tracked.remove(entry) if entry in hass.tracked else None


def async_track_time_interval(hass, action, interval):
    entry = ("interval", action, interval)
    hass.time_listeners.append(entry)
    return lambda: hass.time_listeners.remove(entry) if entry in hass.time_listeners else None


def async_track_time_change(hass, action, hour=None, minute=None, second=None):
    entry = ("time", action, (hour, minute, second))
    hass.time_listeners.append(entry)
    return lambda: hass.time_listeners.remove(entry) if entry in hass.time_listeners else None


def _start_of_local_day(value=None):
    if value is None:
        value = clock.now
    if isinstance(value, _dt.datetime):
        value = value.date()
    return _dt.datetime(value.year, value.month, value.day, tzinfo=UTC)


class _SolarEnergyPlatform:
    @staticmethod
    async def async_get_solar_forecast(hass, _entry_id):
        return {"wh_hours": hass.solar_forecast}


class _Integration:
    async def async_get_platform(self, name):
        assert name == "energy"
        return _SolarEnergyPlatform


async def _async_get_integration(_hass, _domain):
    return _Integration()


def _module(name: str, **attrs) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod


def install() -> None:
    """Register the stand-in `homeassistant` modules (HA itself is not installed for the tests)."""
    dt_mod = _module(
        "homeassistant.util.dt",
        DEFAULT_TIME_ZONE=UTC,
        UTC=UTC,
        now=lambda: clock.now,
        utcnow=lambda: clock.now,
        start_of_local_day=_start_of_local_day,
    )
    er_mod = _module("homeassistant.helpers.entity_registry", async_get=_er_async_get)
    _module("homeassistant")
    _module("homeassistant.config_entries", ConfigEntry=FakeEntry)
    _module("homeassistant.const", EVENT_HOMEASSISTANT_STARTED="homeassistant_started",
            EVENT_HOMEASSISTANT_STOP="homeassistant_stop")
    _module("homeassistant.core", Context=Context, Event=Event, HomeAssistant=FakeHass, State=State,
            callback=callback)
    _module("homeassistant.helpers", entity_registry=er_mod)
    _module("homeassistant.helpers.dispatcher", async_dispatcher_send=async_dispatcher_send)
    _module("homeassistant.helpers.event", async_call_later=async_call_later,
            async_track_state_change_event=async_track_state_change_event,
            async_track_time_change=async_track_time_change,
            async_track_time_interval=async_track_time_interval)
    _module("homeassistant.helpers.storage", Store=Store)
    _module("homeassistant.loader", async_get_integration=_async_get_integration)
    _module("homeassistant.util", dt=dt_mod)
