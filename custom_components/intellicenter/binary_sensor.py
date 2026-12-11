"""Pentair Intellicenter binary sensors."""

import logging

from custom_components.intellicenter.pyintellicenter.attributes import (
    BODY_ATTR,
    CIRCUIT_TYPE,
    HEATER_TYPE,
    NULL_OBJNAM,
)
from custom_components.intellicenter.water_heater import HEATER_ATTR, HTMODE_ATTR

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from . import PoolEntity
from .const import DOMAIN
from .pyintellicenter import STATUS_ATTR, ModelController, PoolObject

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Load pool sensors based on a config entry."""

    controller: ModelController = hass.data[DOMAIN][entry.entry_id].controller

    sensors = []

    obj: PoolObject
    for obj in controller.model.objectList:
        if obj.objtype == CIRCUIT_TYPE and obj.subtype == "FRZ":
            sensors.append(
                PoolBinarySensor(
                    entry,
                    controller,
                    obj,
                    icon = "mdi:snowflake"
                )
            )
        elif obj.objtype == HEATER_TYPE:
            sensors.append(
                HeaterBinarySensor(
                    entry,
                    controller,
                    obj,
                )
            )
        elif obj.objtype == "SCHED":
            sensors.append(
                PoolBinarySensor(
                    entry,
                    controller,
                    obj,
                    attribute_key="ACT",
                    name="+ (schedule)",
                    enabled_by_default=False,
                    extraStateAttributes={"VACFLO"},
                )
            )
        elif obj.objtype == "PUMP":
            sensors.append(PoolBinarySensor(entry, controller, obj, valueForON="10"))
    async_add_entities(sensors)


# -------------------------------------------------------------------------------------


class PoolBinarySensor(PoolEntity, BinarySensorEntity):
    """Representation of a Pentair Binary Sensor."""

    def __init__(
        self,
        entry: ConfigEntry,
        controller: ModelController,
        poolObject: PoolObject,
        valueForON="ON",
        **kwargs,
    ):
        """Initialize."""
        super().__init__(entry, controller, poolObject, **kwargs)
        self._valueForON = valueForON

    @property
    def is_on(self):
        """Return true if sensor is on."""
        return self._poolObject[self._attribute_key] == self._valueForON


# -------------------------------------------------------------------------------------


class HeaterBinarySensor(PoolEntity, BinarySensorEntity):
    """Representation of a Heater binary sensor."""

    def __init__(
        self,
        entry: ConfigEntry,
        controller: ModelController,
        poolObject: PoolObject,
        **kwargs,
    ):
        """Initialize."""
        super().__init__(entry, controller, poolObject, **kwargs)
        self._bodies = set((poolObject[BODY_ATTR] or "").split())
        self._attr_icon = "mdi:fire-circle"

    @property
    def is_on(self) -> bool:
        """Return true if sensor is on."""
        for bodyObjnam in self._bodies:
            body = self._controller.model[bodyObjnam]
            if body is None or body[STATUS_ATTR] != "ON":
                continue
            heat_mode = body[HTMODE_ATTR]
            if not heat_mode or heat_mode == "0":
                continue
            if body[HEATER_ATTR] == self._poolObject.objnam:
                return True

            # Manual Heat can report active heating without a selected heater
            # (issue #11). Attribute it only when the heater is unambiguous.
            if body[HEATER_ATTR] == NULL_OBJNAM and heat_mode == "1":
                eligible = [
                    heater.objnam
                    for heater in self._controller.model.getByType(HEATER_TYPE)
                    if bodyObjnam in (heater[BODY_ATTR] or "").split()
                ]
                if eligible == [self._poolObject.objnam]:
                    return True
        return False

    def isUpdated(self, updates: dict[str, dict[str, str]]) -> bool:
        """Return true if the entity is updated by the updates from Intellicenter."""

        for objnam in self._bodies & updates.keys():
            if {STATUS_ATTR, HEATER_ATTR, HTMODE_ATTR} & updates[objnam].keys():
                return True
        return False
