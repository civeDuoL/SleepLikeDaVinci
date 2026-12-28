"""Release safeguards. No network or production staging directory needed."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import build_site
import sld


class ReleaseTest(unittest.TestCase):
    def test_version_alignment(self):
        version = sld.VERSION
        manifest = ElementTree.parse("android/AndroidManifest.xml").getroot()
        self.assertEqual(manifest.get("{http://schemas.android.com/apk/res/android}versionName"), version)
        for filename in ["README.md", "site/index.html", "site/_headers"]:
            text = Path(filename).read_text(encoding="utf8")
            self.assertEqual(set(re.findall(r"SleepLikeDaVinci-[0-9.]+\.(?:exe|apk)", text)),
                             set(build_site.ARTIFACTS), filename)

    def test_site_excludes_local_material_and_old_versions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"dist").mkdir()
            (root/"site").mkdir()
            (root/"android").mkdir()
            (root/"android"/"AndroidManifest.xml").write_bytes(Path("android/AndroidManifest.xml").read_bytes())
            for name in build_site.ASSETS:
                (root/"site"/name).write_bytes((Path("site")/name).read_bytes())
            for name in [*build_site.ARTIFACTS, "SleepLikeDaVinci-0.2.apk", "debug.exe"]:
                (root/"dist"/name).write_bytes(name.encode())
            (root/"site"/"phone.json").write_text("private", encoding="utf8")
            with patch.object(build_site, "ROOT", root), redirect_stdout(io.StringIO()):
                with build_site.staged_site() as public:
                    staged = {f.relative_to(public).as_posix() for f in public.rglob("*") if f.is_file()}
                    expected = set(build_site.ASSETS) | {"downloads/"+n for n in build_site.ARTIFACTS}
                    self.assertEqual(staged, expected | {"downloads/SHA256SUMS.txt", "android.txt"})
                    version, code, size, digest = (public/"android.txt").read_text().split()
                    apk = build_site.ARTIFACTS[1].encode()
                    self.assertEqual((version,int(size),digest), (sld.VERSION,len(apk),sha256(apk).hexdigest()))
                    self.assertGreater(int(code), 7)
                    hashes = (public/"downloads/SHA256SUMS.txt").read_text().splitlines()
                    for name in build_site.ARTIFACTS:
                        self.assertIn(sha256(name.encode()).hexdigest()+"  "+name, hashes)
                self.assertFalse(public.exists())

    def test_docs_links_resolve(self):
        for source in [Path("README.md"), *Path("docs").glob("*.md")]:
            data = source.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)]+)\)", data):
                if target.startswith(("https://", "#")):
                    continue
                self.assertTrue((source.parent/target.split("#")[0]).is_file(), (source, target))
