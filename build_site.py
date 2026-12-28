"""Check a release and stage only public files for a one-off Pages upload."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
import subprocess
import tempfile
from xml.etree import ElementTree

from sld import VERSION

ROOT = Path(__file__).resolve().parent
ASSETS = ("index.html", "_headers", "style.css", "site.js", "moon.svg")
ARTIFACTS = tuple(f"SleepLikeDaVinci-{VERSION}.{suffix}" for suffix in ("exe", "apk"))


@contextmanager
def staged_site():
    release = ROOT / "dist"
    html = (ROOT/"site"/"index.html").read_text(encoding="utf-8")
    headers = (ROOT/"site"/"_headers").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="sld-public-") as directory:
        public = Path(directory)
        for asset in ASSETS:
            copyfile(ROOT/"site"/asset, public/asset)
        downloads = public/"downloads"
        downloads.mkdir()
        checksums = []
        for name in ARTIFACTS:
            source = release/name
            if not source.is_file() or not 0 < source.stat().st_size < 25*1024**2:
                raise ValueError(f"Missing or invalid release file: {name}")
            if f'href="downloads/{name}"' not in html or f"/downloads/{name}" not in headers:
                raise ValueError(f"Check the download link and headers for {name}")
            copyfile(source, downloads/name)
            checksums.append(sha256(source.read_bytes()).hexdigest()+"  "+name)
        manifest = ("\n".join(checksums)+"\n").encode("ascii")
        (release/"SHA256SUMS.txt").write_bytes(manifest)
        (downloads/"SHA256SUMS.txt").write_bytes(manifest)
        android = ElementTree.parse(ROOT/"android"/"AndroidManifest.xml").getroot()
        ns = "{http://schemas.android.com/apk/res/android}"
        code = int(android.get(ns+"versionCode", 0))
        apk = downloads/ARTIFACTS[1]
        if (code <= 0 or android.get(ns+"versionName") != VERSION
                or android.get("package") != "app.sld.local" or apk.stat().st_size > 8*1024**2):
            raise ValueError("Android package metadata does not match this release")
        metadata = f"{VERSION} {code} {apk.stat().st_size} {sha256(apk.read_bytes()).hexdigest()}\n"
        (public/"android.txt").write_bytes(metadata.encode("ascii"))
        print("\n".join(checksums))
        yield public


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--deploy", action="store_true", help="Publish to the configured Cloudflare Pages site")
    parser.add_argument("--wrangler", default="wrangler.cmd")
    parser.add_argument("--project", help="Existing Pages project name")
    args = parser.parse_args()
    if args.deploy and not args.project:
        parser.error("Specify the target Pages project with --project")
    with staged_site() as folder:
        if args.deploy:
            subprocess.run([args.wrangler, "pages", "deploy", str(folder), "--project-name", args.project,
                            "--branch", "main", "--commit-message", f"Release SLD {VERSION}"], check=True)
