"""SchoolZone News: Edmonton Public Schools SchoolZone announcements in Home Assistant."""

from __future__ import annotations

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store

from .api import SchoolZoneClient
from .const import CONF_NEWS_TYPES, DEFAULT_NEWS_TYPES, DOMAIN, STORAGE_VERSION, store_key
from .coordinator import SchoolZoneCoordinator
from .files import SchoolZoneFileView, remove_all

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]

type SchoolZoneConfigEntry = ConfigEntry[SchoolZoneCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: SchoolZoneConfigEntry) -> bool:
    if not hass.data.get(f"{DOMAIN}_view"):
        hass.http.register_view(SchoolZoneFileView(hass))
        hass.data[f"{DOMAIN}_view"] = True

    # Own cookie jar so the SchoolZone sign-in never mixes with HA's shared session.
    session = async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    _remove_unused_sensors(hass, entry)
    entry.async_on_unload(session.close)

    client = SchoolZoneClient(session, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
    coordinator = SchoolZoneCoordinator(hass, entry, client)

    cache_is_current = await coordinator.async_load_cache()
    if coordinator.data is None:
        # Nothing cached yet (first install or new stream): fetch now. A failure
        # here raises ConfigEntryNotReady and HA retries setup with backoff.
        await coordinator.async_config_entry_first_refresh()
        coordinator.async_start_schedule()
    else:
        coordinator.async_start_schedule()
        if not cache_is_current:
            # A scheduled check was missed while HA was down; catch up once, in the
            # background so downloads don't hold up Home Assistant's startup. On failure
            # the cached posts stay in place and a retry is queued.
            coordinator.async_start_refresh("catch-up check")

    entry.async_on_unload(coordinator.async_stop_schedule)
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


def _remove_unused_sensors(hass: HomeAssistant, entry: SchoolZoneConfigEntry) -> None:
    """Drop the sensors of streams that were unticked in the options."""
    streams = entry.options.get(CONF_NEWS_TYPES, DEFAULT_NEWS_TYPES)
    wanted = {f"{entry.entry_id}_{t}_news" for t in streams}
    registry = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
        if ent.domain == "sensor" and ent.unique_id.endswith("_news") and ent.unique_id not in wanted:
            registry.async_remove(ent.entity_id)


async def _async_reload(hass: HomeAssistant, entry: SchoolZoneConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SchoolZoneConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SchoolZoneConfigEntry) -> None:
    await Store(hass, STORAGE_VERSION, store_key(entry.entry_id)).async_remove()
    await hass.async_add_executor_job(remove_all, hass, entry.entry_id)
