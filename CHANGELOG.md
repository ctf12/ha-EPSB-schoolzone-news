# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
The version in `custom_components/schoolzone_news/manifest.json` always matches the
latest release tag (`vX.Y.Z`).

## [Unreleased]

## [0.4.0] - 2026-12-02

Keeps each post's PDFs and pictures, adds health sensors and diagnostics, and fixes
problems found in a code review.

### Added: PDFs and pictures
- Keeps a copy of each post's PDFs and pictures in Home Assistant, for the newest 15
  posts of each stream. A post's files are deleted as soon as it drops off the list.
- Each PDF also gets a picture of every page (up to 12), so a dashboard can show the
  document under the message on any device. Page pictures use `pypdfium2`, installed
  the first time it's needed; without it PDFs are still kept.
- Each announcement in the sensor's `announcements` attribute has a `files` list
  (`name`, `type`, `url`, `content_type`, `size`, `pages`, `page_count`), and new-post
  events include it too.
- `images`: every picture in a post, not only the first.

### Security
- Files are stored in `<config>/schoolzone_news/`, not in `www/`, which Home Assistant
  serves to anyone. They're served at `/api/schoolzone_news/files/...` to signed-in
  users only; dashboards use a short-lived signed address (`auth/sign_path`).

### Added: health and diagnostics
- **Last successful check** sensor (diagnostic, timestamp). Attributes: `last_attempt`,
  `last_error`, `consecutive_failures`, `next_check` (the next scheduled check or a
  pending retry), `posts` per stream, `files_kept`, `files_size_mb`.
- **Problem** binary sensor (diagnostic). On after 3 failed checks in a row, after a
  failed check when the scheduled check before it was missed too, or when SchoolZone's
  news page can't be read in any stream. Attributes say why.
- Repair issues under Settings → System → Repairs for the same two problems ("can't
  check for new posts", "news page can't be read"). They clear by themselves once a
  check works.
- Diagnostics download (integration menu → Download diagnostics) with the username,
  password and account name removed: schedule, health, each stream's newest posts, the
  kept files, the PDF renderer's state, disk use, and the start of any news page that
  had no readable announcements (what a layout change looks like).

### Fixed
- If SchoolZone answers with no announcements in any stream (a maintenance page or a new
  layout), the check now counts as failed: the last posts and their files are kept,
  instead of every sensor going empty and every downloaded file being deleted.
- One rejected sign-in no longer asks for the password again; it has to happen on two
  checks in a row. "Could not stay signed in" (SchoolZone misbehaving) never does.
- Requests now time out (60 s, downloads 180 s) and a timeout counts as a failed check, so
  it's retried. Before, a hanging SchoolZone could hold a check for 5 minutes and skip the
  retries.
- Only one check runs at a time (scheduled, retry, Check now, catch-up), so two checks
  can't sign each other out or delete each other's files. PDF pages are rendered one at a
  time, since PDFium isn't thread-safe.
- Checks run as background tasks of the config entry, so reloading or removing the
  integration cancels a check in progress instead of leaving it running.
- The catch-up check after a restart runs in the background, so downloads don't hold up
  Home Assistant's startup.
- Sensors for streams you untick in the options are removed.

### Changed
- A failed check is retried after 15 minutes, then hourly, 6 times in all (about 5 hours),
  so a failed Friday evening check doesn't leave the weekend without news.
- New-post events include `entry_id`.

## [0.2.3] - 2026-11-20

### Changed
- Weekdays keep the configurable morning and evening checks. Saturday has no check;
  Sunday has a single check at 19:00. The startup cache check uses the same schedule,
  so a restart doesn't trigger an unnecessary check on a weekend.

## [0.2.2] - 2026-11-20

### Fixed
- An expired SchoolZone session (HTTP 401/403 on the news request) no longer causes a
  reauthentication prompt: the integration signs in again and retries once.
- Each check signs in fresh instead of reusing a session from hours earlier.

## [0.2.1] - 2026-11-20

### Added
- Published the integration in this repository (HACS layout).

### Fixed
- Unloading the integration failed with "a coroutine was expected, got Task", leaving
  the entry half-unloaded. The SchoolZone session is now closed directly on unload.

## 0.2.0 - 2026-11-19 (not published)

### Changed
- SchoolZone is now checked at two fixed times a day, 07:00 and 17:00 in Home
  Assistant's time zone, instead of every 60 minutes. Both times can be changed
  under the integration's Configure button.
- The last result is cached on disk, so restarting Home Assistant doesn't trigger
  an extra check. If a scheduled check was missed while Home Assistant was down,
  one catch-up check runs at startup.
- Sensors keep showing the last good announcements when a check fails, instead of
  becoming unavailable until the next scheduled check.
- `schoolzone_news_new_announcement` events no longer include the post's HTML body,
  which kept the recorder database growing. `text`, `links` and `attachments` are
  still included.

### Added
- "Check now" button for an on-demand check.
- Up to two automatic retries, 15 minutes apart, when a scheduled check fails.
- Sensor attributes `last_checked`, `last_check_ok` and `check_times`.
- Integration icon (SchoolZone's app icon) shown in Home Assistant 2026.3 and later.
- Warning in the log if SchoolZone's page layout changes and no announcements can
  be read.

### Fixed
- The SchoolZone web session is closed when the integration is reloaded or
  removed, instead of leaking one session per reload.
- Seen-post history is pruned by post number instead of text order.

### Removed
- The "Check every (minutes)" option, replaced by the two check times.

## 0.1.0 - 2026-11-02 (not published)

### Added
- Initial version: sign-in to SchoolZone, one sensor per news stream (School, Class,
  Division, Trustee, SchoolZone, Transportation), `schoolzone_news_new_announcement`
  event for new posts, automatic re-sign-in and reauthentication flow.

[Unreleased]: https://github.com/ctf12/ha-EPSB-schoolzone-news/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/ctf12/ha-EPSB-schoolzone-news/compare/v0.2.3...v0.4.0
[0.2.3]: https://github.com/ctf12/ha-EPSB-schoolzone-news/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/ctf12/ha-EPSB-schoolzone-news/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/ctf12/ha-EPSB-schoolzone-news/releases/tag/v0.2.1
