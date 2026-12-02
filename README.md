# SchoolZone News for Home Assistant

[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![Release](https://img.shields.io/github/v/release/ctf12/ha-EPSB-schoolzone-news)](https://github.com/ctf12/ha-EPSB-schoolzone-news/releases)

Brings announcements from Edmonton Public Schools' SchoolZone (`schoolzone.epsb.ca`) into Home Assistant.

- One sensor per news stream (School, Class, Division, Trustee, SchoolZone, Transportation)
- Checks SchoolZone at **07:00 and 17:00 Monday to Friday, 19:00 on Sunday, and not on Saturday** (Home Assistant's time zone). You can change the weekday times.
- A **Check now** button for an extra check whenever you want one
- A `schoolzone_news_new_announcement` event for every new post, so you can send it to your phone
- Signs back in automatically when the SchoolZone session expires. If your password changes, Home Assistant asks you for the new one.

## Install

### HACS (recommended)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/ctf12/ha-EPSB-schoolzone-news`, type **Integration**.
2. Find **SchoolZone News** in HACS, download it, and restart Home Assistant.
3. **Settings → Devices & services → Add integration → SchoolZone News.**
4. Enter your SchoolZone username and password, choose the streams you want (School is selected by default), and confirm the check times.

HACS will offer updates when new releases are published here.

### Manual

Download `schoolzone_news.zip` from the [latest release](https://github.com/ctf12/ha-EPSB-schoolzone-news/releases/latest). Unzip it into `/config/custom_components/schoolzone_news/`, restart, then follow step 3 above.

## When it checks

| Situation | What happens |
|---|---|
| 07:00 and 17:00, Monday to Friday | Checks every selected stream, starting from a fresh sign-in |
| 19:00 on Sunday | The same, to catch posts for the week ahead |
| Saturday | No checks |
| A check fails (network or SchoolZone down, or every stream comes back empty) | Retries after 15 minutes, then hourly, 6 times in all. The sensors and files keep the last good posts. |
| SchoolZone rejects the sign-in | Tried again; if it's rejected on two checks in a row, Home Assistant asks for the password |
| Home Assistant restarts | Uses the saved posts and doesn't check, unless it missed a scheduled check while it was down. Then it checks once. |
| First setup, or you add a stream | Checks right away |
| You press **Check now** | Checks right away |

Change the weekday times under **Settings → Devices & services → SchoolZone News → Configure**. The Sunday time is fixed.

## Entities

**`sensor.schoolzone_school_news`** (one per stream). The state is the title of the newest post.

| Attribute | What it is |
|---|---|
| `count`, `new_count` | Posts on the page, and how many SchoolZone marks as "New" |
| `latest_id`, `latest_posted`, `latest_text` | The newest post |
| `announcements` | The 15 newest posts: `id`, `title`, `posted`, `pinned`, `new`, `text`, `links`, `attachments` |
| `last_checked`, `last_check_ok` | When SchoolZone was last checked successfully, and whether the most recent check worked |
| `check_times` | The daily check times |
| `page_url` | Link to the stream in SchoolZone |

**`button.schoolzone_check_now`** runs a check immediately.

### Health

**`sensor.schoolzone_last_successful_check`** (diagnostic) is when SchoolZone was last read successfully. Its attributes show the last attempt, the last error, failures in a row, the next check (scheduled or retry), posts per stream, and how many files are kept and their size.

**`binary_sensor.schoolzone_problem`** (diagnostic) turns on when:
- 3 checks in a row have failed;
- a check fails and the scheduled check before it was missed too; or
- SchoolZone answers but no announcements can be read in any stream (a maintenance page or a new layout).

The same problems appear under **Settings → System → Repairs**, and clear by themselves once a check works. A wrong password shows as Home Assistant's own "reauthenticate" prompt instead.

### Diagnostics

Integration menu (⋮) → **Download diagnostics**. The username, password and account name are removed. It includes the schedule, health, each stream's newest posts, the kept files, whether PDF page pictures work, disk use, and the start of any news page that couldn't be read. That last part is what's needed to update the integration if EPSB changes its page.

Posts are sorted newest first by posting date. SchoolZone pins some older posts at the top, so the order can differ from the website. The full post text isn't saved in the recorder database, which keeps history small.

## PDFs and pictures

Each post's PDFs and pictures are downloaded and kept in Home Assistant while the post is listed (the newest 15 of each stream). They're deleted as soon as the post drops off the list, and all of them when you remove the integration. Other attachment types, such as Word files, stay as links to SchoolZone. Files over 25 MB are skipped.

Each PDF also gets a picture of every page (up to 12), so a dashboard can show the document under the message, including on an iPhone, where an embedded PDF only shows its first page. This uses `pypdfium2`, which the integration installs the first time it's needed. If it can't be installed, PDFs are still kept, just without page pictures.

Each announcement in `announcements` has a `files` list:

```yaml
files:
  - name: Mustang Mercury.pdf
    type: pdf                 # or image
    url: /api/schoolzone_news/files/<entry>/school-226382/s165120.pdf
    content_type: application/pdf
    size: 1843120
    pages: [/api/schoolzone_news/files/<entry>/school-226382/s165120-p1.webp, ...]
    page_count: 4
```

The files are stored in `<config>/schoolzone_news/`, **not** in `www/` (`/local`), because Home Assistant serves `www/` to anyone without signing in. These addresses need a signed-in user. In a custom dashboard, get a short-lived address for each one with the `auth/sign_path` WebSocket command, then use that in `<img src>` or a link.

## Notify on new announcements

The first check of a stream doesn't fire events, because it would announce every existing post. After that, each new post fires one event.

```yaml
alias: SchoolZone – new announcement
triggers:
  - trigger: event
    event_type: schoolzone_news_new_announcement
actions:
  - action: notify.mobile_app_your_phone   # change to your phone's notify service
    data:
      title: "🏫 {{ trigger.event.data.title }}"
      message: "{{ trigger.event.data.text | truncate(250) }}"
      data:
        url: "https://schoolzone.epsb.ca/cf/news/index.cfm?type={{ trigger.event.data.news_type }}"
        clickAction: "https://schoolzone.epsb.ca/cf/news/index.cfm?type={{ trigger.event.data.news_type }}"
```

Event data: `entry_id`, `news_type`, `news_type_name`, `id`, `title`, `posted`, `pinned`, `is_new`, `text`, `links`, `attachments`, `image`, `images`, `files`.

## Notes

- This reads the same page your browser loads (`/cf/news/loadNews.cfm`). If EPSB changes the page layout, a warning appears in the log and the parser will need an update.
- Your password is stored in Home Assistant's config entry storage, like other cloud integrations.
- Attachment and image links need a browser that's signed in to SchoolZone, so link to them rather than embedding them.
- For a family account with several students, news is for the student SchoolZone selects by default after sign-in.
- The integration icon appears in Home Assistant 2026.3 and later.

## Development

```bash
python3 tests/test_parser.py        # parser, against real SchoolZone markup
python3 tests/test_coordinator.py   # schedule, cache and event logic
python3 tests/test_files.py         # downloads, clean-up, served paths
python3 tests/test_diagnostics.py   # nothing secret in the diagnostics
python3 scripts/check_version.py    # manifest version matches CHANGELOG
```

### Releasing

1. Update `version` in `custom_components/schoolzone_news/manifest.json`, following [SemVer](https://semver.org).
2. Move the `[Unreleased]` notes in `CHANGELOG.md` under a new `## [X.Y.Z] - date` heading.
3. Commit, then `git tag vX.Y.Z && git push --tags`. The Release workflow checks that the tag matches the manifest version and publishes the GitHub release, with notes from the changelog and the zip attached.

## License

MIT. Not affiliated with or endorsed by Edmonton Public Schools.
