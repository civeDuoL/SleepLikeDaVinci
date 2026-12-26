"""Collect only the two public artifacts and publish checksums for the static site."""
from pathlib import Path
from hashlib import sha256
from shutil import copyfile

root = Path(__file__).resolve().parent
version = "0.5.1"
downloads = root / "site" / "downloads"
downloads.mkdir(exist_ok=True)
hashes = []
for source in [root/"dist"/version/"SleepLikeDaVinci.exe", root/f"SleepLikeDaVinci-{version}.apk"]:
    filename = f"SleepLikeDaVinci-{version}{source.suffix}"
    target = downloads / filename
    copyfile(source, target)
    assert target.stat().st_size < 25*1024**2
    hashes.append(sha256(target.read_bytes()).hexdigest()+"  "+filename)
(downloads/"SHA256SUMS.txt").write_text("\n".join(hashes)+"\n",encoding="ascii")
print("\n".join(hashes))
