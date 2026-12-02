"""Diagnostics download (Settings, Devices and services, SchoolZone News, three dots)."""

from __future__ import annotations

import shutil
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import SchoolZoneConfigEntry
from .files import entry_root

TO_REDACT = {CONF_USERNAME, CONF_PASSWORD, "unique_id", "title"}


def _disk(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    root = entry_root(hass, entry_id)
    files = [p for p in root.rglob("*") if p.is_file()] if root.is_dir() else []
    usage = shutil.disk_usage(hass.config.path())
    return {
        "folder_exists": root.is_dir(),
        "files_on_disk": len(files),
        "bytes_on_disk": sum(p.stat().st_size for p in files),
        "config_disk_free_gb": round(usage.free / 1e9, 1),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SchoolZoneConfigEntry
) -> dict[str, Any]:
    c = entry.runtime_data
    data = c.data or {}

    def iso(v):
        return v.isoformat() if v else None

    index = c.files.dump()
    file_entries = [e for entries in index.values() for e in entries.values()]
    pdfium = c.files._pdfium  # noqa: SLF001
    return {
        "entry": async_redact_data(
            {"title": entry.title, "unique_id": entry.unique_id, "data": dict(entry.data), "options": dict(entry.options)},
            TO_REDACT,
        ),
        "schedule": {
            "weekday_times": [t.strftime("%H:%M") for t in c.check_times],
            "next_check": iso(c.next_check),
            "retry_pending_at": iso(c.next_retry),
            "retries_left": c._retries_left,  # noqa: SLF001
        },
        "health": {
            "last_successful_check": iso(c.last_checked),
            "last_attempt": iso(c.last_attempt),
            "last_error": c.last_error,
            "consecutive_failures": c.consecutive_failures,
            "problem": c.problem,
            "layout_suspected": c.layout_suspected,
            "last_update_success": c.last_update_success,
        },
        "streams": {
            t: {
                "posts": len(items),
                "newest": [
                    {
                        "id": a.id,
                        "posted": a.posted,
                        "title": a.title,
                        "attachments": len(a.attachments),
                        "images": len(a.images),
                        "files": [{"type": f["type"], "pages": len(f["pages"]), "size": f["size"]} for f in a.files],
                    }
                    for a in items[:15]
                ],
            }
            for t, items in data.items()
        },
        # The start of any news page with no readable announcements: what a layout change looks like.
        "unparsed_pages": dict(c.client.unparsed),
        "files": {
            "posts_with_files": len(index),
            "kept": sum(1 for e in file_entries if e["kind"] in ("pdf", "image")),
            "pdfs": sum(1 for e in file_entries if e["kind"] == "pdf"),
            "pdfs_without_page_pictures": sum(1 for e in file_entries if e["kind"] == "pdf" and not e.get("pages")),
            "skipped": [{"name": e["name"], "reason": e.get("reason")} for e in file_entries if e["kind"] == "skipped"],
            "pdf_renderer": "not tried yet" if pdfium is None else ("unavailable" if pdfium is False else getattr(pdfium, "V_PYPDFIUM2", "available")),
            **await hass.async_add_executor_job(_disk, hass, entry.entry_id),
        },
    }
