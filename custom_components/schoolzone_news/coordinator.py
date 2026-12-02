"""Coordinator for SchoolZone News.

Checks SchoolZone at fixed times instead of polling on an interval: the morning and
evening times (default 07:00 and 17:00, Home Assistant's local time) Monday to Friday,
none on Saturday, and 19:00 on Sunday (see schedule.py). The last result is
cached on disk so a Home Assistant restart doesn't trigger an extra check,
unless a scheduled check was missed while Home Assistant was down.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from functools import partial
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import Announcement, SchoolZoneAuthError, SchoolZoneClient, SchoolZoneError
from .files import FileManager, post_key
from .schedule import all_check_times, last_slot, next_slot, previous_slot, times_for_day
from .const import (
    AUTH_FAILURES_BEFORE_REAUTH,
    FAILURES_BEFORE_PROBLEM,
    CONF_EVENING_TIME,
    CONF_MORNING_TIME,
    CONF_NEWS_TYPES,
    DEFAULT_EVENING_TIME,
    DEFAULT_MORNING_TIME,
    DEFAULT_NEWS_TYPES,
    DOMAIN,
    EVENT_NEW_ANNOUNCEMENT,
    MAX_ITEMS_IN_ATTRIBUTES,
    MAX_RETRIES,
    MAX_SEEN_IDS,
    NEWS_TYPES,
    RETRY_DELAY_MIN,
    RETRY_FIRST_MIN,
    STORAGE_VERSION,
    store_key,
)

_LOGGER = logging.getLogger(__name__)


class LayoutSuspected(UpdateFailed):
    """SchoolZone answered, but no announcements could be read in any stream."""


def _parse_time(value: str, fallback: str) -> time:
    try:
        return time.fromisoformat(value)
    except (TypeError, ValueError):
        return time.fromisoformat(fallback)


class SchoolZoneCoordinator(DataUpdateCoordinator[dict[str, list[Announcement]]]):
    """Fetches every configured news stream and fires events for new posts."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: SchoolZoneClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=None,  # fixed-time schedule, see async_start_schedule
        )
        self.client = client
        self.news_types: list[str] = list(entry.options.get(CONF_NEWS_TYPES, DEFAULT_NEWS_TYPES))
        self.check_times: list[time] = sorted(
            {
                _parse_time(entry.options.get(CONF_MORNING_TIME), DEFAULT_MORNING_TIME),
                _parse_time(entry.options.get(CONF_EVENING_TIME), DEFAULT_EVENING_TIME),
            }
        )
        self.last_checked: datetime | None = None
        self.files = FileManager(hass, entry.entry_id, client)
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, store_key(entry.entry_id))
        self._seen: dict[str, set[str]] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._retry_unsub: CALLBACK_TYPE | None = None
        self._retries_left = MAX_RETRIES
        self._auth_failures = 0
        # Health, for the diagnostic sensors, the repair issue and diagnostics.
        self.last_attempt: datetime | None = None
        self.last_error: str | None = None
        self.consecutive_failures = 0
        self.layout_suspected = False
        self.next_retry: datetime | None = None
        # One check at a time: a scheduled check, a retry, "Check now" and the catch-up
        # check at startup share the sign-in and the files on disk.
        self._lock = asyncio.Lock()

    # ---------- startup / cache ----------

    async def async_load_cache(self) -> bool:
        """Load seen ids and cached posts. Return True if the cache is current.

        Current means it was fetched after the most recent scheduled check time
        and covers every configured stream.
        """
        stored = await self._store.async_load() or {}
        self._seen = {k: set(v) for k, v in stored.get("seen", {}).items()}
        self.files.load(stored.get("files"))

        items = stored.get("items") or {}
        fetched_at = dt_util.parse_datetime(stored.get("fetched_at") or "")
        if not fetched_at or any(t not in items for t in self.news_types):
            return False
        try:
            data = {
                t: [Announcement.from_storage(a) for a in items[t]] for t in self.news_types
            }
        except (TypeError, KeyError):
            _LOGGER.debug("Ignoring unreadable SchoolZone cache")
            return False

        self.data = data
        self.last_checked = fetched_at
        if "files" not in stored:
            # Saved by a version that didn't keep files: check once now to fetch them.
            return False
        return fetched_at >= self._last_scheduled_slot()

    def _last_scheduled_slot(self) -> datetime:
        return last_slot(dt_util.now(), self.check_times)

    # ---------- schedule ----------

    @callback
    def async_start_schedule(self) -> None:
        for t in all_check_times(self.check_times):
            self._unsubs.append(
                async_track_time_change(
                    self.hass,
                    partial(self._scheduled_check, t),
                    hour=t.hour,
                    minute=t.minute,
                    second=t.second,
                )
            )

    @callback
    def async_stop_schedule(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._cancel_retry()

    @callback
    def _cancel_retry(self) -> None:
        self.next_retry = None
        if self._retry_unsub:
            self._retry_unsub()
            self._retry_unsub = None

    @callback
    def _scheduled_check(self, slot: time, _now: datetime) -> None:
        # Listeners fire daily; weekends only run their own slots (see schedule.py).
        if slot not in times_for_day(dt_util.now().date(), self.check_times):
            return
        self._cancel_retry()
        self._retries_left = MAX_RETRIES
        self.async_start_refresh("scheduled check")

    @callback
    def _retry_check(self, _now: datetime) -> None:
        self._retry_unsub = None
        self.next_retry = None
        self.async_start_refresh("retry")

    @callback
    def async_start_refresh(self, why: str) -> None:
        """Run a check in the background, tied to the config entry so unloading cancels it."""
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{DOMAIN} {why}", eager_start=True
        )

    # ---------- fetching ----------

    async def _async_update_data(self) -> dict[str, list[Announcement]]:
        async with self._lock:
            self.last_attempt = dt_util.now()
            try:
                data = await self._check()
            except (UpdateFailed, ConfigEntryAuthFailed) as err:
                self.consecutive_failures += 1
                self.last_error = str(err)
                self.layout_suspected = isinstance(err, LayoutSuspected)
                self._update_repair_issue()
                raise
            self.consecutive_failures = 0
            self.last_error = None
            self.layout_suspected = False
            self._update_repair_issue()
            return data

    # ---------- health ----------

    @property
    def next_check(self) -> datetime:
        scheduled = next_slot(dt_util.now(), self.check_times)
        return min(scheduled, self.next_retry) if self.next_retry else scheduled

    @property
    def problem(self) -> str | None:
        """Why the integration needs attention, or None. Keys match the repair issues."""
        if self.layout_suspected:
            return "layout_changed"
        if self.consecutive_failures >= FAILURES_BEFORE_PROBLEM:
            return "check_failing"
        if self.consecutive_failures and (
            self.last_checked is None or self.last_checked < previous_slot(dt_util.now(), self.check_times)
        ):
            return "check_failing"
        return None

    @callback
    def _update_repair_issue(self) -> None:
        entry_id = self.config_entry.entry_id
        problem = self.problem
        for key in ("check_failing", "layout_changed"):
            issue_id = f"{key}_{entry_id}"
            if key != problem:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=key,
                translation_placeholders={
                    "error": self.last_error or "unknown",
                    "last_success": (
                        dt_util.as_local(self.last_checked).strftime("%a %d %b %H:%M")
                        if self.last_checked
                        else "never"
                    ),
                },
            )

    async def _check(self) -> dict[str, list[Announcement]]:
        result: dict[str, list[Announcement]] = {}
        try:
            # Checks are hours apart, so any session held from the last one has
            # almost certainly expired. Sign in fresh once per check rather than
            # guessing; fetch_news still recovers if the session drops mid-check.
            await self.client.login()
            for news_type in self.news_types:
                result[news_type] = await self.client.fetch_news(news_type)
        except SchoolZoneAuthError as err:
            self._auth_failures += 1
            if self._auth_failures >= AUTH_FAILURES_BEFORE_REAUTH:
                raise ConfigEntryAuthFailed(str(err)) from err
            self._schedule_retry()
            raise UpdateFailed(f"{err}; trying again before asking for the password") from err
        except SchoolZoneError as err:
            self._schedule_retry()
            raise UpdateFailed(str(err)) from err
        self._auth_failures = 0

        had_posts = any(self.data.get(t) for t in self.news_types) if self.data else False
        if had_posts and not any(result.values()):
            # Every stream empty at once is SchoolZone showing a maintenance page or a new
            # layout, not the school deleting everything. Keep what we have (and its files).
            self._schedule_retry()
            raise LayoutSuspected(
                "SchoolZone returned no announcements in any stream; keeping the last ones"
            )

        self._cancel_retry()
        self._retries_left = MAX_RETRIES
        self.last_checked = dt_util.now()
        await self._sync_files(result)
        self._fire_new_item_events(result)
        await self._store.async_save(
            {
                "seen": {k: sorted(v, key=_id_key) for k, v in self._seen.items()},
                "files": self.files.dump(),
                "items": {k: [a.to_storage() for a in v] for k, v in result.items()},
                "fetched_at": self.last_checked.isoformat(),
            }
        )
        return result

    async def _sync_files(self, result: dict[str, list[Announcement]]) -> None:
        """Keep local copies of the PDFs and pictures of the posts that are listed; delete the rest."""
        wanted = {
            post_key(news_type, a.id): a
            for news_type, items in result.items()
            for a in items[:MAX_ITEMS_IN_ATTRIBUTES]
        }
        try:
            await self.files.async_sync(wanted)
        except SchoolZoneAuthError as err:
            # The news itself came through, so keep it; files are tried again next check.
            _LOGGER.warning("Signed out of SchoolZone while downloading files: %s", err)
        except Exception:  # noqa: BLE001 - files must never cost the news
            _LOGGER.exception("Unexpected error while keeping SchoolZone files")
        for news_type, items in result.items():
            for a in items:
                a.files = self.files.public_files(post_key(news_type, a.id))

    @callback
    def _schedule_retry(self) -> None:
        if self._retry_unsub or self._retries_left <= 0 or not self._unsubs:
            return
        minutes = RETRY_FIRST_MIN if self._retries_left == MAX_RETRIES else RETRY_DELAY_MIN
        self._retries_left -= 1
        _LOGGER.info("SchoolZone check failed; retrying in %s minutes", minutes)
        self.next_retry = dt_util.now() + timedelta(minutes=minutes)
        self._retry_unsub = async_call_later(self.hass, timedelta(minutes=minutes), self._retry_check)

    @callback
    def _fire_new_item_events(self, result: dict[str, list[Announcement]]) -> None:
        for news_type, items in result.items():
            first_time = news_type not in self._seen
            seen = self._seen.setdefault(news_type, set())
            new_items = [a for a in items if a.id not in seen]
            # The first load of a stream only records what's there; announcing
            # every existing post would flood notifications.
            if not first_time:
                for item in sorted(new_items, key=lambda a: a.sort_key):
                    data = item.as_dict()
                    # Body HTML can be large and events are written to the
                    # recorder database; plain text and links are enough.
                    data.pop("html", None)
                    self.hass.bus.async_fire(
                        EVENT_NEW_ANNOUNCEMENT,
                        {
                            "entry_id": self.config_entry.entry_id,
                            "news_type": news_type,
                            "news_type_name": NEWS_TYPES.get(news_type, news_type),
                            **data,
                        },
                    )
            seen.update(a.id for a in items)
            if len(seen) > MAX_SEEN_IDS:
                self._seen[news_type] = set(sorted(seen, key=_id_key)[-MAX_SEEN_IDS:])


def _id_key(value: str) -> tuple[int, str]:
    return (int(value), value) if value.isdigit() else (-1, value)
