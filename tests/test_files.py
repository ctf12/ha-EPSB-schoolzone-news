"""File keeping tests: what gets downloaded, what gets deleted, what the sensor shows.

Uses small Home Assistant stand-ins and a fake SchoolZone client; no network.
"""

import asyncio
import importlib.util
import pathlib
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "schoolzone_news"


def mod(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    sys.modules[name] = m
    return m


try:
    import aiohttp  # noqa: F401
    from aiohttp import web  # noqa: F401
except ImportError:
    web = mod("aiohttp.web", Request=object, StreamResponse=object, FileResponse=object,
              HTTPNotFound=type("HTTPNotFound", (Exception,), {}))
    mod("aiohttp", ClientError=Exception, ClientSession=object, ClientTimeout=lambda **kw: kw, web=web)
mod("homeassistant")
mod("homeassistant.components")
mod("homeassistant.components.http", HomeAssistantView=object)
mod("homeassistant.core", HomeAssistant=object)
REQS = []


async def fake_requirements(hass, domain, reqs):
    REQS.append(reqs)
    raise RuntimeError("no network in tests")


mod("homeassistant.requirements", async_process_requirements=fake_requirements)

pkg = types.ModuleType("szn")
pkg.__path__ = [str(PKG)]
sys.modules["szn"] = pkg
for name in ("const", "api", "files"):
    spec = importlib.util.spec_from_file_location(f"szn.{name}", PKG / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[f"szn.{name}"] = m
    spec.loader.exec_module(m)
api, files = sys.modules["szn.api"], sys.modules["szn.files"]

B = "https://schoolzone.epsb.ca/cf/planner/displayBinary.cfm"
PDF = b"%PDF-1.7\n fake pdf body"
PNG = b"\x89PNG\r\n\x1a\n fake png"


class FakeClient:
    def __init__(self):
        self.calls = []
        self.files = {}

    async def download(self, url, max_bytes):
        self.calls.append(url)
        data, ctype = self.files[url]
        if isinstance(data, Exception):
            raise data
        if len(data) > max_bytes:
            raise api.SchoolZoneTooLarge("big")
        return api.Download(data=data, content_type=ctype, filename=None)


class Hass:
    def __init__(self, root):
        self.config = types.SimpleNamespace(path=lambda *p: str(pathlib.Path(root, *p)))

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


def post(pid, attachments=(), images=(), links=()):
    return api.Announcement(
        id=str(pid), title=f"Post {pid}", posted="2026-12-01", pinned=False, is_new=False,
        text="", html="", links=list(links),
        attachments=[api.Attachment(n, u) for n, u in attachments], images=list(images),
    )


# --- pure helpers ---
assert files.sniff(PDF) == "pdf" and files.sniff(PNG) == "image/png"
assert files.sniff(b"\xff\xd8\xff\xe0jpeg") == "image/jpeg"
assert files.sniff(b"RIFF\0\0\0\0WEBPVP8 ") == "image/webp"
assert files.sniff(b"<html>") is None
assert files.source_id(f"{B}?sequence_no=164558&type=schoolnews&signature=AAA") == "s164558"
assert files.source_id(f"{B}?sequence_no=164558&type=schoolnews&signature=BBB") == "s164558"
other = "https://schoolzone.epsb.ca/x.png?signature=1"
assert files.source_id(other) == files.source_id("https://schoolzone.epsb.ca/x.png?signature=2")
assert files.post_key("school", "227131") == "school-227131"
assert files.post_key("school", "../../etc") == "school-______etc"

p = post(
    1,
    attachments=[("Newsletter.pdf", f"{B}?sequence_no=1&signature=x")],
    images=[f"{B}?sequence_no=2&signature=y", "https://drive.google.com/pic.png"],
    links=[
        {"text": "Poster", "url": f"{B}?sequence_no=3&signature=z"},
        {"text": "Book", "url": "https://www.schoolinterviews.ca/"},
        {"text": "Same file", "url": f"{B}?sequence_no=1&signature=q"},
    ],
)
c = files.candidates(p)
assert [x[0] for x in c] == ["s1", "s3", "s2"], c  # external image and site skipped, duplicate merged
assert c[2][1] == "Picture 1"


# --- sync ---
async def run():
    tmp = tempfile.mkdtemp()
    hass = Hass(tmp)
    client = FakeClient()
    fm = files.FileManager(hass, "ENTRY1", client)
    fm._pdfium = False  # no renderer
    client.files = {
        f"{B}?sequence_no=1&signature=x": (PDF, "application/octet-stream"),
        f"{B}?sequence_no=2&signature=y": (PNG, "image/png"),
        f"{B}?sequence_no=3&signature=z": (b"PK\x03\x04 a docx", "application/zip"),
    }
    root = pathlib.Path(tmp, "schoolzone_news", "ENTRY1")

    assert await fm.async_sync({"school-1": p}) is True
    assert sorted(f.name for f in (root / "school-1").iterdir()) == ["s1.pdf", "s2.png"]
    pub = fm.public_files("school-1")
    assert [(f["name"], f["type"]) for f in pub] == [("Newsletter.pdf", "pdf"), ("Picture 1", "image")], pub
    assert pub[0]["url"] == "/api/schoolzone_news/files/ENTRY1/school-1/s1.pdf"
    assert pub[0]["pages"] == [] and pub[0]["content_type"] == "application/pdf"
    assert fm.index["school-1"]["s3"]["kind"] == "skipped"  # the docx: remembered, not kept

    # Next check, same post with fresh signatures: nothing downloaded again
    client.calls.clear()
    p2 = post(1, attachments=[("Newsletter.pdf", f"{B}?sequence_no=1&signature=NEW")],
              images=[f"{B}?sequence_no=2&signature=NEW"],
              links=[{"text": "Poster", "url": f"{B}?sequence_no=3&signature=NEW"}])
    assert await fm.async_sync({"school-1": p2}) is False
    assert client.calls == []

    # The school removes the picture from the post: only that file goes
    p3 = post(1, attachments=[("Newsletter.pdf", f"{B}?sequence_no=1&signature=x")])
    assert await fm.async_sync({"school-1": p3}) is True
    assert sorted(f.name for f in (root / "school-1").iterdir()) == ["s1.pdf"]

    # A network failure is retried next time, not remembered
    client.files[f"{B}?sequence_no=9&signature=x"] = (api.SchoolZoneError("timeout"), "")
    p4 = post(4, attachments=[("Flyer.pdf", f"{B}?sequence_no=9&signature=x")])
    await fm.async_sync({"school-1": p3, "class-4": p4})
    assert "class-4" not in fm.index
    client.files[f"{B}?sequence_no=9&signature=x"] = (PDF, "application/pdf")
    await fm.async_sync({"school-1": p3, "class-4": p4})
    assert (root / "class-4" / "s9.pdf").is_file()

    # Too large: remembered as skipped, nothing on disk
    client.files[f"{B}?sequence_no=10&signature=x"] = (b"%PDF" + b"0" * (26 * 1024 * 1024), "application/pdf")
    p5 = post(5, attachments=[("Huge.pdf", f"{B}?sequence_no=10&signature=x")])
    await fm.async_sync({"school-1": p3, "class-4": p4, "school-5": p5})
    assert fm.index["school-5"]["s10"]["kind"] == "skipped" and not (root / "school-5").exists()

    # Post 1 drops off the list: its folder is deleted
    (root / "stray-folder").mkdir()
    (root / "class-4" / ".s9.pdf.part").write_bytes(b"left by a crash")
    assert await fm.async_sync({"class-4": p4}) is True
    assert sorted(f.name for f in root.iterdir()) == ["class-4"]
    assert sorted(f.name for f in (root / "class-4").iterdir()) == ["s9.pdf"]

    # Restart: index comes back from storage and is trusted; nothing re-downloaded
    saved = fm.dump()
    fm2 = files.FileManager(hass, "ENTRY1", client)
    fm2._pdfium = False
    fm2.load(saved)
    fm2.load({**saved, "../evil": {"x": {"kind": "pdf", "file": "a.pdf"}}})
    assert "../evil" not in fm2.index
    client.calls.clear()
    await fm2.async_sync({"class-4": p4})
    assert client.calls == []

    # Nothing listed any more: everything goes, folder included
    await fm2.async_sync({})
    assert not root.exists()

    # PDF page pictures with a stand-in renderer; renderer installed later fills in old PDFs
    fm3 = files.FileManager(hass, "ENTRY1", client)
    fm3._pdfium = False
    await fm3.async_sync({"class-4": p4})
    assert fm3.index["class-4"]["s9"]["pages"] is None

    def fake_render(pdfium, pdf_path, prefix):
        for i in (1, 2):
            (pdf_path.parent / f"{prefix}-p{i}.webp").write_bytes(b"webp")
        return [f"{prefix}-p1.webp", f"{prefix}-p2.webp"], 3

    files.render_pdf = fake_render
    fm3._pdfium = types.ModuleType("pypdfium2")
    assert await fm3.async_sync({"class-4": p4}) is True
    pub = fm3.public_files("class-4")[0]
    assert pub["pages"] == [
        "/api/schoolzone_news/files/ENTRY1/class-4/s9-p1.webp",
        "/api/schoolzone_news/files/ENTRY1/class-4/s9-p2.webp",
    ] and pub["page_count"] == 3
    assert sorted(f.name for f in (root / "class-4").iterdir()) == ["s9-p1.webp", "s9-p2.webp", "s9.pdf"]
    await fm3.async_sync({})
    assert not root.exists()

    # The renderer can't be installed: one warning, PDFs still kept
    fm4 = files.FileManager(hass, "ENTRY1", client)
    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        assert await fm4._get_pdfium() is False
        assert REQS == [["pypdfium2==5.15.2"]], REQS
    files.remove_all(hass, "ENTRY1")


asyncio.run(run())

# Served paths must be plain names
SAFE = files._SAFE_PART
for good in ("01M7V4FAXKS5589VCNSGEYYMC7", "school-227131", "s164558.pdf", "s164558-p12.webp"):
    assert SAFE.fullmatch(good), good
for bad in ("..", "../x", ".s1.pdf.part", "a/b", "", "x.pdf.exe.sh"):
    assert not SAFE.fullmatch(bad), bad

print("All file tests passed")
