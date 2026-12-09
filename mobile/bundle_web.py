#!/usr/bin/env python3
"""Package the public workspace under a versioned same-origin path for Android."""
from pathlib import Path
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

module = Path(__file__).resolve().parent
source = module.parent / "web"
target = Path(sys.argv[1]) / "www"
manifest = ET.parse(module / "app/src/main/AndroidManifest.xml").getroot()
version = manifest.attrib["{http://schemas.android.com/apk/res/android}versionCode"]
mount = f"/_speakflow_app/v{version}/"
target.mkdir(parents=True, exist_ok=True)
origin = os.environ.get("SPEAKFLOW_DEFAULT_ORIGIN", "").strip()
if origin:
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or url.path not in {"", "/"} or not url.netloc.isascii()
            or any(ch.isspace() or ch == chr(92) for ch in origin)):
        raise SystemExit("SPEAKFLOW_DEFAULT_ORIGIN must be a plain HTTPS origin without credentials or a path")
    # Access validates a numeric port and its range.
    _port = url.port
    (target.parent / "default-origin.txt").write_text("https://" + url.netloc + "\n", encoding="utf-8")

# Web server routes and private API paths must keep their existing origin-relative URLs.
names = [re.escape(f.name + ("/" if f.is_dir() else "")) for f in source.iterdir()]
static_url = re.compile(r"""(?P<delimiter>["'`(=])/(?P<name>""" + "|".join(names) + r""")""")
for item in sorted(source.rglob("*")):
    if not item.is_file() or item.is_symlink():
        continue
    relative = item.relative_to(source)
    if any(part.startswith(".") for part in relative.parts):
        continue
    # The app plays the rendered host films. Editable 3D sources remain in the repository.
    if relative.parts[0] == "studio" and not (relative.name.startswith("host-") or relative.name == "LICENSE.md"):
        continue
    if relative.as_posix() in {"sw.js", "update.js", "update.html", "podcast-stage.mjs"}:
        continue
    dest = target / relative
    dest.parent.mkdir(parents=True, exist_ok=True)
    if item.suffix in {".html", ".css", ".js", ".mjs", ".webmanifest"}:
        original = item.read_text(encoding="utf-8")
        dest.write_text(static_url.sub(lambda m: m["delimiter"] + mount + m["name"], original), encoding="utf-8")
    else:
        shutil.copyfile(item, dest)
