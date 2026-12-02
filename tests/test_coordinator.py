"""Coordinator logic tests using small Home Assistant stand-ins.

Covers schedule-slot math, cache freshness, new-post events and seen-id pruning.
Runs with plain Python; no Home Assistant install needed.
"""

import asyncio
import importlib.util
import pathlib
import sys
import types
from datetime import datetime, time, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "schoolzone_news"
TZ = timezone(timedelta(hours=-7))  # Edmonton, MST
NOW = [datetime(2026, 11, 19, 10, 0, tzinfo=TZ)]


def mod(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


class DataUpdateCoordinator:
    def __class_getitem__(cls, _):
        return cls

    def __init__(self, hass, logger, *, config_entry, name, update_interval):
        self.hass, self.update_interval, self.data = hass, update_interval, None
        self.config_entry = config_entry
        self.last_update_success = True


class Store:
    saved = {}

    def __init__(self, hass, version, key):
        self.key = key

    async def async_load(self):
        return Store.saved.get(self.key)

    async def async_save(self, data):
        Store.saved[self.key] = data


def parse_datetime(s):
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


try:
    import aiohttp  # noqa: F401
    from aiohttp import web  # noqa: F401
except ImportError:
    web = mod("aiohttp.web", Request=object, StreamResponse=object, FileResponse=object)
    mod("aiohttp", ClientError=Exception, ClientSession=object, ClientTimeout=lambda **kw: kw, web=web)
mod("homeassistant.components")
mod("homeassistant.components.http", HomeAssistantView=object)
mod("homeassistant.requirements", async_process_requirements=None)
mod("homeassistant")
mod("homeassistant.config_entries", ConfigEntry=object)
mod("homeassistant.core", CALLBACK_TYPE=object, HomeAssistant=object, callback=lambda f: f)
mod("homeassistant.exceptions", ConfigEntryAuthFailed=type("ConfigEntryAuthFailed", (Exception,), {}))
mod("homeassistant.helpers")
mod("homeassistant.helpers.event", async_call_later=lambda *a: (lambda: None), async_track_time_change=None)
ISSUES = {}
mod(
    "homeassistant.helpers.issue_registry",
    IssueSeverity=types.SimpleNamespace(WARNING="warning"),
    async_create_issue=lambda hass, domain, issue_id, **kw: ISSUES.__setitem__(issue_id, kw),
    async_delete_issue=lambda hass, domain, issue_id: ISSUES.pop(issue_id, None),
)
sys.modules["homeassistant.helpers"].issue_registry = sys.modules["homeassistant.helpers.issue_registry"]
mod("homeassistant.helpers.storage", Store=Store)
mod(
    "homeassistant.helpers.update_coordinator",
    DataUpdateCoordinator=DataUpdateCoordinator,
    UpdateFailed=type("UpdateFailed", (Exception,), {}),
)
mod("homeassistant.util")
mod("homeassistant.util.dt", now=lambda: NOW[0], parse_datetime=parse_datetime, as_local=lambda d: d)
sys.modules["homeassistant.util"].dt = sys.modules["homeassistant.util.dt"]

pkg = types.ModuleType("szn")
pkg.__path__ = [str(PKG)]
sys.modules["szn"] = pkg
for name in ("const", "api", "files", "schedule", "coordinator"):
    spec = importlib.util.spec_from_file_location(f"szn.{name}", PKG / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[f"szn.{name}"] = m
    spec.loader.exec_module(m)
api, coord_mod = sys.modules["szn.api"], sys.modules["szn.coordinator"]


class Bus:
    def __init__(self):
        self.events = []

    def async_fire(self, event_type, data):
        self.events.append((event_type, data))


hass = types.SimpleNamespace(bus=Bus(), config=types.SimpleNamespace(path=lambda *p: "/nonexistent/" + "/".join(p)))
entry = types.SimpleNamespace(entry_id="abc", options={})


def ann(i, posted="2026-11-02"):
    return api.Announcement(
        id=str(i), title=f"Post {i}", posted=posted, pinned=False, is_new=False,
        text="t", html="<b>t</b>", attachments=[api.Attachment("a.pdf", "https://x/a.pdf")],
        sort_key=i,
    )


c = coord_mod.SchoolZoneCoordinator(hass, entry, client=None)
assert c.update_interval is None
assert c.check_times == [time(7, 0), time(17, 0)], c.check_times

# Slot math: 10:00 -> today 07:00; 06:00 -> yesterday 17:00; 17:00 exactly -> today 17:00
assert c._last_scheduled_slot() == datetime(2026, 11, 19, 7, 0, tzinfo=TZ)
NOW[0] = datetime(2026, 11, 19, 6, 0, tzinfo=TZ)
assert c._last_scheduled_slot() == datetime(2026, 11, 18, 17, 0, tzinfo=TZ)
NOW[0] = datetime(2026, 11, 19, 17, 0, tzinfo=TZ)
assert c._last_scheduled_slot() == datetime(2026, 11, 19, 17, 0, tzinfo=TZ)

# Weekends: no checks on Saturday, one at 19:00 on Sunday (2026-11-21 is a Saturday)
def at(d, h, m=0):
    return datetime(2026, 11, d, h, m, tzinfo=TZ)
for now, expected in [
    (at(21, 10), at(20, 17)),  # Saturday morning -> Friday evening
    (at(22, 18), at(20, 17)),  # Sunday before 19:00 -> still Friday evening
    (at(22, 20), at(22, 19)),  # Sunday after 19:00 -> Sunday 19:00
    (at(23, 6), at(22, 19)),   # Monday before 07:00 -> Sunday 19:00
    (at(23, 7, 30), at(23, 7)),
]:
    NOW[0] = now
    assert c._last_scheduled_slot() == expected, (now, c._last_scheduled_slot())
sched = sys.modules["szn.schedule"]
assert sched.all_check_times(c.check_times) == [time(7), time(17), time(19)]
assert sched.times_for_day(at(21, 0).date(), c.check_times) == []
assert sched.times_for_day(at(22, 0).date(), c.check_times) == [time(19)]
assert sched.times_for_day(at(23, 0).date(), c.check_times) == [time(7), time(17)]

# Custom times from options, deduplicated and sorted
c2 = coord_mod.SchoolZoneCoordinator(
    hass, types.SimpleNamespace(entry_id="x", options={"morning_time": "18:30:00", "evening_time": "06:15"}), None
)
assert c2.check_times == [time(6, 15), time(18, 30)], c2.check_times

# First load of a stream: no events. Second load: only the new post fires.
c._fire_new_item_events({"school": [ann(1), ann(2)]})
assert hass.bus.events == []
c._fire_new_item_events({"school": [ann(1), ann(2), ann(3)]})
assert len(hass.bus.events) == 1
etype, data = hass.bus.events[0]
assert etype == "schoolzone_news_new_announcement"
assert data["id"] == "3" and data["news_type"] == "school" and "html" not in data
assert data["attachments"] == [{"name": "a.pdf", "url": "https://x/a.pdf"}]
# A post that drops off and comes back (re-pinned) does not fire again
c._fire_new_item_events({"school": [ann(3)]})
c._fire_new_item_events({"school": [ann(1), ann(3)]})
assert len(hass.bus.events) == 1

# Seen-id pruning keeps the numerically newest ids
c._seen["school"] = {str(i) for i in range(1, 600)}
c._fire_new_item_events({"school": [ann(1000)]})
assert len(c._seen["school"]) == 500 and "1000" in c._seen["school"] and "1" not in c._seen["school"]


async def cache_tests():
    key = "schoolzone_news.abc"
    NOW[0] = datetime(2026, 11, 19, 10, 0, tzinfo=TZ)
    items = {"school": [ann(5).to_storage()]}

    # Fetched after today's 07:00 -> current
    Store.saved[key] = {"seen": {"school": ["5"]}, "items": items, "files": {},
                        "fetched_at": datetime(2026, 11, 19, 7, 0, 5, tzinfo=TZ).isoformat()}
    c3 = coord_mod.SchoolZoneCoordinator(hass, entry, None)
    assert await c3.async_load_cache() is True
    assert c3.data["school"][0].title == "Post 5"
    assert c3.data["school"][0].attachments[0].name == "a.pdf"
    assert c3._seen == {"school": {"5"}}

    # Fetched yesterday evening, now past 07:00 -> stale but data still loaded
    Store.saved[key]["fetched_at"] = datetime(2026, 11, 18, 17, 0, 3, tzinfo=TZ).isoformat()
    c4 = coord_mod.SchoolZoneCoordinator(hass, entry, None)
    assert await c4.async_load_cache() is False and c4.data is not None

    # Saved by 0.2.0 (no files yet): data is used, but a check runs once to fetch files
    Store.saved[key]["fetched_at"] = datetime(2026, 11, 19, 7, 0, 5, tzinfo=TZ).isoformat()
    del Store.saved[key]["files"]
    c4b = coord_mod.SchoolZoneCoordinator(hass, entry, None)
    assert await c4b.async_load_cache() is False and c4b.data is not None
    Store.saved[key]["files"] = {}

    # A newly added stream isn't cached -> no data, forces a fresh fetch
    c5 = coord_mod.SchoolZoneCoordinator(
        hass, types.SimpleNamespace(entry_id="abc", options={"news_types": ["school", "class"]}), None
    )
    assert await c5.async_load_cache() is False and c5.data is None

    # Nothing stored
    Store.saved.clear()
    c6 = coord_mod.SchoolZoneCoordinator(hass, entry, None)
    assert await c6.async_load_cache() is False and c6.data is None


asyncio.run(cache_tests())


class FakeClient:
    def __init__(self):
        self.result = {}
        self.login_error = None
        self.logins = 0

    async def login(self):
        self.logins += 1
        if self.login_error:
            raise self.login_error

    async def fetch_news(self, news_type):
        return list(self.result.get(news_type, []))


async def check_tests():
    exc = sys.modules["homeassistant.exceptions"].ConfigEntryAuthFailed
    failed = sys.modules["homeassistant.helpers.update_coordinator"].UpdateFailed
    client = FakeClient()
    c7 = coord_mod.SchoolZoneCoordinator(hass, entry, client)
    c7._sync_files = lambda result: asyncio.sleep(0)

    # A normal check: signs in first, saves, returns posts
    client.result = {"school": [ann(1), ann(2)]}
    data = await c7._async_update_data()
    assert [a.id for a in data["school"]] == ["1", "2"] and client.logins == 1
    c7.data = data

    # SchoolZone returns nothing anywhere (maintenance page): keep the last posts
    client.result = {}
    try:
        await c7._async_update_data()
        raise AssertionError("expected UpdateFailed")
    except failed as err:
        assert "keeping the last ones" in str(err)

    # One rejected sign-in is retried; two in a row ask for the password
    client.login_error = api.SchoolZoneAuthError("rejected")
    try:
        await c7._async_update_data()
        raise AssertionError("expected UpdateFailed")
    except failed:
        pass
    try:
        await c7._async_update_data()
        raise AssertionError("expected ConfigEntryAuthFailed")
    except exc:
        pass
    # A good sign-in resets the count
    client.login_error = None
    client.result = {"school": [ann(3)]}
    await c7._async_update_data()
    client.login_error = api.SchoolZoneAuthError("rejected")
    try:
        await c7._async_update_data()
        raise AssertionError("expected UpdateFailed")
    except failed:
        pass

    # Checks never overlap
    client.login_error = None
    order = []

    async def slow_fetch(news_type):
        order.append("start")
        await asyncio.sleep(0.01)
        order.append("end")
        return [ann(4)]

    client.fetch_news = slow_fetch
    await asyncio.gather(c7._async_update_data(), c7._async_update_data())
    assert order == ["start", "end", "start", "end"], order

    # New-post events say which account they came from
    assert all(d["entry_id"] == "abc" for _, d in hass.bus.events)


asyncio.run(check_tests())


async def health_tests():
    ISSUES.clear()
    client = FakeClient()
    c8 = coord_mod.SchoolZoneCoordinator(hass, entry, client)
    c8._sync_files = lambda result: asyncio.sleep(0)
    failed = sys.modules["homeassistant.helpers.update_coordinator"].UpdateFailed
    NOW[0] = datetime(2026, 11, 19, 7, 0, 3, tzinfo=TZ)  # Thursday morning check

    client.result = {"school": [ann(1)]}
    c8.data = await c8._async_update_data()
    c8.last_checked = NOW[0]
    assert c8.problem is None and c8.consecutive_failures == 0 and c8.last_error is None
    assert c8.next_check == datetime(2026, 11, 19, 17, 0, tzinfo=TZ)

    # Network trouble: one failure isn't a problem yet (last success is recent)
    async def boom(news_type):
        raise api.SchoolZoneError("timeout")
    client.fetch_news = boom
    for n in range(1, 3):
        try:
            await c8._async_update_data()
        except failed:
            pass
        assert c8.consecutive_failures == n and c8.problem is None and not ISSUES, (n, c8.problem)
    assert c8.last_error == "timeout"
    # Third failure in a row: problem, and a repair issue
    try:
        await c8._async_update_data()
    except failed:
        pass
    assert c8.problem == "check_failing" and list(ISSUES) == ["check_failing_abc"]
    assert ISSUES["check_failing_abc"]["translation_placeholders"]["error"] == "timeout"

    # A working check clears it all
    async def ok(news_type):
        return [ann(2)]
    client.fetch_news = ok
    c8.data = await c8._async_update_data()
    assert c8.problem is None and not ISSUES and c8.consecutive_failures == 0

    # A failure after two missed scheduled checks is a problem straight away
    c8.last_checked = datetime(2026, 11, 18, 7, 0, 3, tzinfo=TZ)  # Wed 07:00; Wed 17:00 was missed
    client.fetch_news = boom
    try:
        await c8._async_update_data()
    except failed:
        pass
    assert c8.consecutive_failures == 1 and c8.problem == "check_failing"

    # Every stream empty: layout problem, its own issue
    async def empty(news_type):
        return []
    client.fetch_news = empty
    c8.data = {"school": [ann(2)]}
    try:
        await c8._async_update_data()
    except failed:
        pass
    assert c8.problem == "layout_changed" and list(ISSUES) == ["layout_changed_abc"]


asyncio.run(health_tests())
print("All coordinator tests passed")
