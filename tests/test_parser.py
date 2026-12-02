"""Parser tests that run without Home Assistant installed."""

import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "schoolzone_news"

try:
    import aiohttp  # noqa: F401
except ImportError:  # parser tests don't touch the network
    stub = types.ModuleType("aiohttp")
    stub.ClientError = Exception
    stub.ClientSession = object
    stub.ClientTimeout = lambda **kw: kw
    sys.modules["aiohttp"] = stub

# Load const + api as a tiny package, skipping __init__ (which needs HA).
pkg = types.ModuleType("szn")
pkg.__path__ = [str(PKG)]
sys.modules["szn"] = pkg
for name in ("const", "api"):
    spec = importlib.util.spec_from_file_location(f"szn.{name}", PKG / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"szn.{name}"] = mod
    spec.loader.exec_module(mod)
api = sys.modules["szn.api"]

html = (ROOT / "tests" / "fixture_school.html").read_text(encoding="utf-8").replace("\n", "\r\n")
items = api.parse_news(html)

assert len(items) == 5, len(items)
# Newest first by posted date, not by pinned page order
assert [a.id for a in items] == ["224932", "224266", "223605", "221804", "206703"], [a.id for a in items]

first = items[0]
assert first.title == "Parent–Teacher Conferences: November 18 & 19", repr(first.title)
assert first.posted == "2026-11-02"
assert first.pinned and first.is_new
assert first.links == [{"text": "Book Parent–Teacher Conferences", "url": "https://www.schoolinterviews.ca/"}]
assert first.text.startswith("Dear Families,\n\nBookings open"), repr(first.text)

msg = next(a for a in items if a.id == "224266")
assert msg.text == "A Message from Craig Michaud", repr(msg.text)
assert not msg.is_new
assert len(msg.attachments) == 1
assert msg.attachments[0].name.endswith(".pdf")
assert msg.attachments[0].url.startswith("https://schoolzone.epsb.ca/cf/planner/displayBinary.cfm")

absent = next(a for a in items if a.id == "206703")
assert absent.image and absent.image.startswith("https://schoolzone.epsb.ca/")
assert absent.images == [absent.image] and first.images == [] and first.files == []
assert "1. Login SchoolZone" in absent.text, repr(absent.text)

kids = next(a for a in items if a.id == "223605")
assert not kids.pinned
assert "don’t forget" in kids.text

concert = next(a for a in items if a.id == "221804")
assert "chères familles" in concert.text

# Auth detection
assert api.looks_like_login_page('<form id="loginForm"><input name="loginPassword">')
assert not api.looks_like_login_page(html)
assert api.parse_news("") == []

print("All parser tests passed")
for a in items:
    print(f"  {a.posted}  {'📌' if a.pinned else '  '} {'NEW' if a.is_new else '   '}  {a.title}")
