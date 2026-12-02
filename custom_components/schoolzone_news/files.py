"""Local copies of each post's PDFs and pictures.

Files are kept under <config>/schoolzone_news/<entry_id>/<stream>-<post id>/ for as long
as the post is listed (the newest MAX_ITEMS_IN_ATTRIBUTES posts of each stream). When a
post drops off the list its folder is deleted. Nothing is written under www/, because
Home Assistant serves that folder to anyone; files are served by SchoolZoneFileView,
which requires a signed-in user or a signed path (auth/sign_path).

Each PDF also gets a picture of each page (up to PDF_PREVIEW_MAX_PAGES), so a dashboard
can show the document under the message on any device, including an iPhone, where an
embedded PDF only shows its first page.
"""

from __future__ import annotations

import hashlib
import importlib
import logging
import re
import shutil
import threading
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import parse_qs, urlsplit

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant
from homeassistant.requirements import async_process_requirements

from .api import Announcement, SchoolZoneAuthError, SchoolZoneClient, SchoolZoneError, SchoolZoneTooLarge
from .const import (
    BASE_URL,
    DOMAIN,
    FILES_URL,
    MAX_FILE_BYTES,
    PDF_PREVIEW_MAX_PAGES,
    PDF_PREVIEW_WIDTH,
    PDF_RENDER_REQUIREMENT,
)

_LOGGER = logging.getLogger(__name__)

# Every part of a served path must match this; it rules out "..", slashes and hidden files.
_SAFE_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}(\.[a-z0-9]{1,5})?")

_EXT = {"pdf": "pdf", "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def entry_root(hass: HomeAssistant, entry_id: str) -> Path:
    return Path(hass.config.path(DOMAIN, entry_id))


def post_key(news_type: str, post_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", f"{news_type}-{post_id}")[:64]


def sniff(data: bytes) -> str | None:
    """What the bytes really are, whatever the server said: "pdf", an image MIME type, or None."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def source_id(url: str) -> str:
    """A stable id for a SchoolZone file. The signature in its address changes; sequence_no doesn't."""
    query = parse_qs(urlsplit(url).query)
    seq = (query.get("sequence_no") or [""])[0]
    if seq.isdigit():
        return f"s{seq}"
    stable = re.sub(r"([?&])signature=[^&]*", r"\1", url)
    return "h" + hashlib.sha1(stable.encode()).hexdigest()[:15]


def candidates(item: Announcement) -> list[tuple[str, str, str]]:
    """(source id, display name, url) for every SchoolZone-hosted file in a post."""
    out: dict[str, tuple[str, str, str]] = {}

    def add(name: str, url: str) -> None:
        if url.startswith(BASE_URL + "/"):
            sid = source_id(url)
            out.setdefault(sid, (sid, name.strip() or "Attachment", url))

    for att in item.attachments:
        add(att.name, att.url)
    for link in item.links:
        if "displayBinary" in link.get("url", ""):
            add(link.get("text", ""), link["url"])
    for n, url in enumerate(item.images, start=1):
        add("Picture" if len(item.images) == 1 else f"Picture {n}", url)
    return list(out.values())


# PDFium isn't thread-safe; executor jobs run on many threads (and two accounts can check
# at the same minute), so only one PDF is rendered at a time.
_RENDER_LOCK = threading.Lock()


def render_pdf(pdfium: ModuleType, pdf_path: Path, prefix: str) -> tuple[list[str], int]:
    """Save a WebP picture of each page next to the PDF. Returns (file names, page count)."""
    with _RENDER_LOCK:
        return _render_pdf(pdfium, pdf_path, prefix)


def _render_pdf(pdfium: ModuleType, pdf_path: Path, prefix: str) -> tuple[list[str], int]:
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        count = len(pdf)
        names: list[str] = []
        for i in range(min(count, PDF_PREVIEW_MAX_PAGES)):
            page = pdf[i]
            try:
                width_pt = page.get_width() or 612
                scale = max(0.5, min(3.0, PDF_PREVIEW_WIDTH / width_pt))
                image = page.render(scale=scale).to_pil()
                name = f"{prefix}-p{i + 1}.webp"
                image.convert("RGB").save(pdf_path.parent / name, "WEBP", quality=80, method=4)
                names.append(name)
            finally:
                page.close()
        return names, count
    finally:
        pdf.close()


class FileManager:
    """Keeps the files on disk in step with the posts that are listed."""

    def __init__(self, hass: HomeAssistant, entry_id: str, client: SchoolZoneClient) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.client = client
        self.root = entry_root(hass, entry_id)
        # {post key: {source id: entry}}
        self.index: dict[str, dict[str, dict[str, Any]]] = {}
        self._pdfium: ModuleType | None | bool = None  # None = not tried yet, False = unavailable

    def load(self, stored: Any) -> None:
        self.index = {}
        if isinstance(stored, dict):
            for key, entries in stored.items():
                if isinstance(entries, dict) and _SAFE_PART.fullmatch(key):
                    self.index[key] = {
                        sid: e for sid, e in entries.items() if isinstance(e, dict) and "kind" in e
                    }

    def dump(self) -> dict[str, dict[str, dict[str, Any]]]:
        return self.index

    def public_files(self, key: str) -> list[dict[str, Any]]:
        """What the sensor attributes and events show for a post. URLs need a login or signed path."""
        base = f"{FILES_URL}/{self.entry_id}/{key}"
        out = []
        for e in self.index.get(key, {}).values():
            if e["kind"] not in ("pdf", "image"):
                continue
            out.append(
                {
                    "name": e["name"],
                    "type": e["kind"],
                    "url": f"{base}/{e['file']}",
                    "content_type": "application/pdf" if e["kind"] == "pdf" else e.get("content_type"),
                    "size": e.get("size"),
                    "pages": [f"{base}/{p}" for p in e.get("pages") or []],
                    "page_count": e.get("page_count"),
                }
            )
        return out

    async def async_sync(self, wanted: dict[str, Announcement]) -> bool:
        """Download what's new for the listed posts and delete what isn't listed. True if anything changed."""
        changed = False

        for key in [k for k in self.index if k not in wanted]:
            await self.hass.async_add_executor_job(self._remove_dir, key)
            del self.index[key]
            changed = True

        for key, item in wanted.items():
            entries = self.index.setdefault(key, {})
            found = candidates(item)
            live = {sid for sid, _, _ in found}
            for sid in [s for s in entries if s not in live]:
                await self.hass.async_add_executor_job(self._remove_files, key, entries.pop(sid))
                changed = True
            for sid, name, url in found:
                if sid in entries:
                    if await self._maybe_render(key, entries[sid]):
                        changed = True
                    continue
                entry = await self._fetch(key, sid, name, url)
                if entry is not None:
                    entries[sid] = entry
                    changed = True
            if not entries:
                self.index.pop(key, None)

        await self.hass.async_add_executor_job(self._remove_orphans)
        return changed

    async def _fetch(self, key: str, sid: str, name: str, url: str) -> dict[str, Any] | None:
        try:
            dl = await self.client.download(url, MAX_FILE_BYTES)
        except SchoolZoneTooLarge:
            _LOGGER.info("Not keeping %s: it is over %s MB", name, MAX_FILE_BYTES // 1048576)
            return {"name": name, "kind": "skipped", "reason": "too_large"}
        except SchoolZoneAuthError:
            raise
        except SchoolZoneError as err:
            # Network trouble: try again at the next check.
            _LOGGER.debug("Could not download %s: %s", name, err)
            return None

        kind = sniff(dl.data)
        if kind is None:
            _LOGGER.debug("Not keeping %s: not a PDF or picture (%s)", name, dl.content_type)
            return {"name": name, "kind": "skipped", "reason": "unsupported"}

        ext = _EXT[kind]
        file_name = f"{sid}.{ext}"
        display = name if name.lower().endswith(f".{ext}") or kind != "pdf" else f"{name}.pdf"
        await self.hass.async_add_executor_job(self._write, key, file_name, dl.data)
        entry: dict[str, Any] = {
            "name": display,
            "kind": "pdf" if kind == "pdf" else "image",
            "content_type": "application/pdf" if kind == "pdf" else kind,
            "file": file_name,
            "size": len(dl.data),
        }
        if kind == "pdf":
            entry["pages"] = None  # not rendered yet
            await self._maybe_render(key, entry)
        return entry

    async def _maybe_render(self, key: str, entry: dict[str, Any]) -> bool:
        """Make page pictures for a PDF that doesn't have them yet. True if it now has them."""
        if entry["kind"] != "pdf" or entry.get("pages") is not None:
            return False
        pdfium = await self._get_pdfium()
        if not pdfium:
            return False
        pdf_path = self.root / key / entry["file"]
        try:
            pages, count = await self.hass.async_add_executor_job(
                render_pdf, pdfium, pdf_path, entry["file"].rsplit(".", 1)[0]
            )
        except Exception as err:  # noqa: BLE001 - a broken PDF must not stop the check
            _LOGGER.warning("Could not make page pictures for %s: %s", entry["name"], err)
            pages, count = [], None
        entry["pages"] = pages
        entry["page_count"] = count
        return True

    async def _get_pdfium(self) -> ModuleType | bool:
        if self._pdfium is None:
            try:
                self._pdfium = await self.hass.async_add_executor_job(
                    importlib.import_module, "pypdfium2"
                )
            except ImportError:
                try:
                    await async_process_requirements(self.hass, DOMAIN, [PDF_RENDER_REQUIREMENT])
                    self._pdfium = await self.hass.async_add_executor_job(
                        importlib.import_module, "pypdfium2"
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning(
                        "PDF page pictures are off: %s could not be installed (%s). "
                        "PDFs are still downloaded",
                        PDF_RENDER_REQUIREMENT,
                        err,
                    )
                    self._pdfium = False
        return self._pdfium

    # ---------- file system (executor) ----------

    def _write(self, key: str, file_name: str, data: bytes) -> None:
        folder = self.root / key
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / f".{file_name}.part"
        tmp.write_bytes(data)
        tmp.replace(folder / file_name)

    def _remove_files(self, key: str, entry: dict[str, Any]) -> None:
        for name in [entry.get("file"), *(entry.get("pages") or [])]:
            if name and _SAFE_PART.fullmatch(name):
                (self.root / key / name).unlink(missing_ok=True)

    def _remove_dir(self, key: str) -> None:
        if _SAFE_PART.fullmatch(key):
            shutil.rmtree(self.root / key, ignore_errors=True)

    def _remove_orphans(self) -> None:
        """Delete folders and files on disk that the index doesn't know (left by a crash)."""
        if not self.root.is_dir():
            return
        for path in self.root.iterdir():
            if path.is_dir() and path.name in self.index:
                keep = set()
                for e in self.index[path.name].values():
                    keep.update(n for n in [e.get("file"), *(e.get("pages") or [])] if n)
                for f in path.iterdir():
                    if f.name not in keep:
                        _delete(f)
            else:
                _delete(path)
        if not any(self.root.iterdir()):
            self.root.rmdir()


def _delete(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def remove_all(hass: HomeAssistant, entry_id: str) -> None:
    """Delete every file kept for a config entry (executor)."""
    shutil.rmtree(entry_root(hass, entry_id), ignore_errors=True)
    parent = Path(hass.config.path(DOMAIN))
    if parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()


class SchoolZoneFileView(HomeAssistantView):
    """Serves downloaded files to signed-in users (or to a signed path from auth/sign_path)."""

    url = FILES_URL + "/{entry_id}/{key}/{file_name}"
    name = f"api:{DOMAIN}:files"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, key: str, file_name: str) -> web.StreamResponse:
        if not all(_SAFE_PART.fullmatch(p) for p in (entry_id, key, file_name)):
            raise web.HTTPNotFound
        entries = self.hass.config_entries.async_get_entry(entry_id)
        if entries is None or entries.domain != DOMAIN:
            raise web.HTTPNotFound
        path = entry_root(self.hass, entry_id) / key / file_name
        if not await self.hass.async_add_executor_job(path.is_file):
            raise web.HTTPNotFound
        return web.FileResponse(
            path,
            headers={
                "Cache-Control": "private, max-age=86400",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "inline",
            },
        )
