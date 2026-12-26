"""Build a portable, windowed executable with the companion APK inside."""
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parent
os.chdir(root)
version = "0.5.1"
apk = root / f"SleepLikeDaVinci-{version}.apk"
if not apk.is_file():
    raise SystemExit("Build android/build.py first")
icon = Image.new("RGBA", (512,512))
draw = ImageDraw.Draw(icon)
draw.rounded_rectangle((10,10,502,502),130,fill="#192849")
draw.ellipse((85,97,409,421),fill="#b7dbff")
draw.ellipse((178,42,455,315),fill="#192849")
draw.polygon([(340,72),(364,137),(428,161),(364,185),(340,254),(316,185),(252,161),(316,137)],fill="#fdbe76")
icon.save("sld.ico",sizes=[(n,n) for n in (16,24,32,48,64,128,256)])
subprocess.run([sys.executable,"-m","PyInstaller","--noconfirm","--onefile","--windowed",
                "--name","SleepLikeDaVinci","--distpath",f"dist/{version}","--icon","sld.ico","--add-data","sld.ico:.",
                "--add-data",f"{apk.name}:.",
                "--paths",str(root),"--log-level","WARN","desktop.py"],check=True)
