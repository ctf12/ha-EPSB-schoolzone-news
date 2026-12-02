"""Sensors: one per SchoolZone news stream."""

from __future__ import annotations

from typing import Any

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SchoolZoneConfigEntry
from .api import Announcement
from .const import MAX_ITEMS_IN_ATTRIBUTES, NEWS_PAGE, NEWS_TYPES
from .coordinator import SchoolZoneCoordinator
from .entity import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SchoolZoneConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(SchoolZoneNewsSensor(coordinator, entry.entry_id, t) for t in coordinator.news_types),
            SchoolZoneLastCheckSensor(coordinator, entry.entry_id),
        ]
    )


class SchoolZoneNewsSensor(CoordinatorEntity[SchoolZoneCoordinator], SensorEntity):
    """State = title of the newest post; attributes = recent posts."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:school"
    # Full post bodies are large; keep them out of the recorder database.
    _unrecorded_attributes = frozenset({"announcements", "latest_text"})

    def __init__(self, coordinator: SchoolZoneCoordinator, entry_id: str, news_type: str) -> None:
        super().__init__(coordinator)
        self._news_type = news_type
        self._attr_unique_id = f"{entry_id}_{news_type}_news"
        self._attr_name = f"{NEWS_TYPES.get(news_type, news_type)} news"
        self._attr_device_info = device_info(entry_id)

    @property
    def _items(self) -> list[Announcement]:
        return (self.coordinator.data or {}).get(self._news_type, [])

    @property
    def available(self) -> bool:
        # Checks only run twice a day; keep showing the last good posts if a
        # check fails. `last_check_ok` tells you when that happened.
        return self._news_type in (self.coordinator.data or {})

    @property
    def native_value(self) -> str | None:
        items = self._items
        if not items:
            return "No announcements"
        return items[0].title[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        items = self._items
        latest = items[0] if items else None
        last = self.coordinator.last_checked
        return {
            "news_type": self._news_type,
            "count": len(items),
            "new_count": sum(1 for a in items if a.is_new),
            "latest_id": latest.id if latest else None,
            "latest_posted": latest.posted if latest else None,
            "latest_text": latest.text if latest else None,
            "last_checked": last.isoformat() if last else None,
            "last_check_ok": self.coordinator.last_update_success,
            "check_times": [t.strftime("%H:%M") for t in self.coordinator.check_times],
            "page_url": f"{NEWS_PAGE}?type={self._news_type}",
            "announcements": [
                {
                    "id": a.id,
                    "title": a.title,
                    "posted": a.posted,
                    "pinned": a.pinned,
                    "new": a.is_new,
                    "text": a.text,
                    "links": a.links,
                    "attachments": [{"name": x.name, "url": x.url} for x in a.attachments],
                    # Local copies, served behind login: sign them (auth/sign_path) to use in <img>.
                    "files": a.files,
                }
                for a in items[:MAX_ITEMS_IN_ATTRIBUTES]
            ],
        }


class SchoolZoneLastCheckSensor(CoordinatorEntity[SchoolZoneCoordinator], SensorEntity):
    """When SchoolZone was last read successfully, with the health of the checks as attributes."""

    _attr_has_entity_name = True
    _attr_name = "Last successful check"
    _attr_icon = "mdi:clock-check-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: SchoolZoneCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_last_successful_check"
        self._attr_device_info = device_info(entry_id)

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.last_checked

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        data = c.data or {}
        kept = [f for items in data.values() for a in items for f in a.files]
        return {
            "last_attempt": c.last_attempt.isoformat() if c.last_attempt else None,
            "last_error": c.last_error,
            "consecutive_failures": c.consecutive_failures,
            "next_check": c.next_check.isoformat(),
            "posts": {t: len(items) for t, items in data.items()},
            "files_kept": len(kept),
            "files_size_mb": round(sum(f.get("size") or 0 for f in kept) / 1048576, 1),
        }

