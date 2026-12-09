"""Base entity for Smart Pool Pump."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DEVICE_NAME, DOMAIN, ENTITY_IDS
from .controller import SmartPoolController


class SmartPoolEntity(Entity):
    """Updated once per controller run via the dispatcher signal."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, controller: SmartPoolController, unique_id: str, name: str) -> None:
        self.controller = controller
        self._attr_unique_id = unique_id
        self._attr_name = name
        # Documented entity ID, independent of the device name (only used when the
        # entity is not in the registry yet; existing entries keep their ID).
        self.entity_id = ENTITY_IDS[unique_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, controller.entry.entry_id)},
            name=DEVICE_NAME,
            manufacturer="Smart Pool",
            model="Vistapool pump control",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, self.controller.signal, self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()
