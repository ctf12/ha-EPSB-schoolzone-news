"""Fail if manifest version, CHANGELOG and (optionally) a release tag disagree.

Usage: python3 scripts/check_version.py [vX.Y.Z]
"""

import json
import pathlib
import re
import sys

root = pathlib.Path(__file__).resolve().parents[1]
version = json.loads((root / "custom_components/schoolzone_news/manifest.json").read_text())["version"]
errors = []

if not re.fullmatch(r"\d+\.\d+\.\d+", version):
    errors.append(f"manifest version {version!r} is not X.Y.Z")
if f"## [{version}]" not in (root / "CHANGELOG.md").read_text():
    errors.append(f"CHANGELOG.md has no '## [{version}]' section")
if len(sys.argv) > 1 and sys.argv[1] != f"v{version}":
    errors.append(f"tag {sys.argv[1]} does not match manifest version v{version}")

if errors:
    print("\n".join(errors))
    sys.exit(1)
print(f"version {version} OK")
