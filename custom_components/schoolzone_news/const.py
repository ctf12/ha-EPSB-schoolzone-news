"""Constants for the SchoolZone News integration."""

DOMAIN = "schoolzone_news"

BASE_URL = "https://schoolzone.epsb.ca"
LOGIN_PAGE = f"{BASE_URL}/cf/index.cfm"
LOGIN_POST = f"{BASE_URL}/cf/login.cfm"
NEWS_URL = f"{BASE_URL}/cf/news/loadNews.cfm"
NEWS_PAGE = f"{BASE_URL}/cf/news/index.cfm"

CONF_NEWS_TYPES = "news_types"
CONF_MORNING_TIME = "morning_time"
CONF_EVENING_TIME = "evening_time"

# newsType values used by SchoolZone -> friendly names
NEWS_TYPES: dict[str, str] = {
    "school": "School",
    "class": "Class",
    "division": "Division",
    "trustee": "Trustee",
    "schoolzone": "SchoolZone",
    "transportation": "Transportation",
}

DEFAULT_NEWS_TYPES = ["school"]
# The morning and evening checks, in Home Assistant's time zone.
DEFAULT_MORNING_TIME = "07:00:00"
DEFAULT_EVENING_TIME = "17:00:00"
# Weekends: no check on Saturday, a single check on Sunday evening. Weekdays use
# the configurable morning and evening times.
SUNDAY_CHECK_TIME = "19:00:00"

# If a scheduled check fails (network blip, SchoolZone down), retry: first after
# RETRY_FIRST_MIN, then every RETRY_DELAY_MIN, MAX_RETRIES times in all (about 5 hours),
# so a failed Friday evening check doesn't leave the weekend without news.
RETRY_FIRST_MIN = 15
RETRY_DELAY_MIN = 60
MAX_RETRIES = 6
# A sign-in rejected this many checks in a row asks for the password again. One
# rejection can be SchoolZone having a bad moment.
AUTH_FAILURES_BEFORE_REAUTH = 2
# Per-request time limits, in seconds.
REQUEST_TIMEOUT = 60
DOWNLOAD_TIMEOUT = 180

EVENT_NEW_ANNOUNCEMENT = f"{DOMAIN}_new_announcement"

# Downloaded PDFs and pictures. They live under <config>/schoolzone_news/, never under
# www/ (which Home Assistant serves to anyone), and are served behind login.
FILES_URL = f"/api/{DOMAIN}/files"
MAX_FILE_BYTES = 25 * 1024 * 1024
PDF_PREVIEW_MAX_PAGES = 12
PDF_PREVIEW_WIDTH = 1200
# Installed on first use; if it can't be installed, PDFs are still kept, just without page pictures.
PDF_RENDER_REQUIREMENT = "pypdfium2==5.15.2"

# Health: the Problem sensor turns on (and a repair issue is raised) after this many
# failed checks in a row, or when two scheduled checks in a row have gone without a
# successful one, or when SchoolZone's page can't be read.
FAILURES_BEFORE_PROBLEM = 3
UNPARSED_SNIPPET_CHARS = 4000

STORAGE_VERSION = 1
MAX_ITEMS_IN_ATTRIBUTES = 15
MAX_SEEN_IDS = 500


def store_key(entry_id: str) -> str:
    """Storage key holding seen ids and the last fetched announcements."""
    return f"{DOMAIN}.{entry_id}"
