"""Diagnostics: the password and username never appear; the useful parts do."""

import asyncio
import importlib.util
import json
import pathlib
import sys
import tempfile
import types
from datetime import datetime, time, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "schoolzone_news"


def mod(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


def redact(data, keys):
    if isinstance(data, dict):
        return {k: ("**REDACTED**" if k in keys else redact(v, keys)) for k, v in data.items()}
    return data


try:
    import aiohttp  # noqa: F401
    from aiohttp import web  # noqa: F401
except ImportError:
    web = mod("aiohttp.web", Request=object, StreamResponse=object, FileResponse=object)
    mod("aiohttp", ClientError=Exception, ClientSession=object, ClientTimeout=lambda **kw: kw, web=web)
mod("homeassistant")
mod("homeassistant.components")
mod("homeassistant.components.http", HomeAssistantView=object)
mod("homeassistant.components.diagnostics", async_redact_data=redact)
mod("homeassistant.const", CONF_USERNAME="username", CONF_PASSWORD="password")
mod("homeassistant.core", HomeAssistant=object)
mod("homeassistant.requirements", async_process_requirements=None)
pkg = types.ModuleType("szn")
pkg.__path__ = [str(PKG)]
sys.modules["szn"] = pkg
for name in ("const", "api", "files"):
    spec = importlib.util.spec_from_file_location(f"szn.{name}", PKG / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[f"szn.{name}"] = m
    spec.loader.exec_module(m)
sys.modules["szn"].SchoolZoneConfigEntry = object  # what "from . import SchoolZoneConfigEntry" needs
spec = importlib.util.spec_from_file_location("szn.diagnostics", PKG / "diagnostics.py")
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)
api, files = sys.modules["szn.api"], sys.modules["szn.files"]

tmp = tempfile.mkdtemp()
TZ = timezone(timedelta(hours=-7))
now = datetime(2026, 12, 2, 7, 0, 3, tzinfo=TZ)


class Hass:
    config = types.SimpleNamespace(path=lambda *p: str(pathlib.Path(tmp, *p)))

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


hass = Hass()
fm = files.FileManager(hass, "E1", None)
fm.index = {"school-1": {"s1": {"name": "A.pdf", "kind": "pdf", "file": "s1.pdf", "pages": [], "size": 10},
                         "s2": {"name": "Form.docx", "kind": "skipped", "reason": "unsupported"}}}
fm._pdfium = False
post = api.Announcement(id="1", title="Winter concert", posted="2026-12-01", pinned=False, is_new=True,
                        text="", html="", files=[{"type": "pdf", "pages": [], "size": 10}])
coord = types.SimpleNamespace(
    data={"school": [post]}, check_times=[time(7), time(17)], next_check=now + timedelta(hours=10),
    next_retry=None, _retries_left=6, last_checked=now, last_attempt=now, last_error=None,
    consecutive_failures=0, problem=None, layout_suspected=False, last_update_success=True,
    files=fm, client=types.SimpleNamespace(unparsed={"class": "<html>maintenance</html>"}),
)
entry = types.SimpleNamespace(
    entry_id="E1", title="SchoolZone (j.doe)", unique_id="j.doe",
    data={"username": "j.doe", "password": "hunter2"},
    options={"news_types": ["school"], "morning_time": "07:00:00"}, runtime_data=coord,
)

out = asyncio.run(diag.async_get_config_entry_diagnostics(hass, entry))
text = json.dumps(out)
assert "hunter2" not in text and "j.doe" not in text, text
assert out["entry"]["options"]["news_types"] == ["school"]
assert out["streams"]["school"]["newest"][0]["title"] == "Winter concert"
assert out["unparsed_pages"] == {"class": "<html>maintenance</html>"}
assert out["files"]["pdfs"] == 1 and out["files"]["skipped"] == [{"name": "Form.docx", "reason": "unsupported"}]
assert out["files"]["pdf_renderer"] == "unavailable" and out["files"]["folder_exists"] is False
assert out["schedule"]["weekday_times"] == ["07:00", "17:00"]
print("All diagnostics tests passed")
