"""Problem sensor: on when the checks need attention."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SchoolZoneConfigEntry
from .const import FAILURES_BEFORE_PROBLEM
from .coordinator import SchoolZoneCoordinator
from .entity import device_info

_REASONS = {
    "check_failing": "SchoolZone checks keep failing",
    "layout_changed": "SchoolZone's news page can't be read (layout changed or maintenance)",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SchoolZoneConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([SchoolZoneProblemSensor(entry.runtime_data, entry.entry_id)])


class SchoolZoneProblemSensor(CoordinatorEntity[SchoolZoneCoordinator], BinarySensorEntity):
    """On after FAILURES_BEFORE_PROBLEM failed checks in a row, two missed scheduled checks,
    or an unreadable page. A wrong password is shown by Home Assistant's own reauth prompt."""

    _attr_has_entity_name = True
    _attr_name = "Problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: SchoolZoneCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_problem"
        self._attr_device_info = device_info(entry_id)

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.problem is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        problem = self.coordinator.problem
        return {
            "reason": problem,
            "description": _REASONS.get(problem) if problem else None,
            "last_error": self.coordinator.last_error,
            "consecutive_failures": self.coordinator.consecutive_failures,
            "failures_before_problem": FAILURES_BEFORE_PROBLEM,
        }
