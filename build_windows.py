"""Build a portable, windowed executable with the companion APK inside."""
import os
from pathlib import Path
import subprocess
import sys
import tkinter

root = Path(__file__).resolve().parent
tools = root / ".build-tools"
if tools.is_dir():
    sys.path.insert(0, str(tools))
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [str(tools), os.environ.get("PYTHONPATH")]))

from PIL import Image, ImageDraw
from PyInstaller.archive.readers import CArchiveReader
from sld import VERSION

os.chdir(root)
name = f"SleepLikeDaVinci-{VERSION}"
apk = root / "dist" / f"{name}.apk"
if not apk.is_file():
    raise SystemExit("Build android/build.py first")
icon = Image.new("RGBA", (512,512))
draw = ImageDraw.Draw(icon)
draw.rounded_rectangle((10,10,502,502),130,fill="#192849")
draw.ellipse((85,97,409,421),fill="#b7dbff")
draw.ellipse((178,42,455,315),fill="#192849")
draw.polygon([(340,72),(364,137),(428,161),(364,185),(340,254),(316,185),(252,161),(316,137)],fill="#fdbe76")
icon.save("sld.ico",sizes=[(n,n) for n in (16,24,32,48,64,128,256)])
# Conda's base environment can appear earlier on PATH than this interpreter.
# Mixing a Tcl patch release with another release's init.tcl breaks frozen Tk.
runtime = Path(sys.prefix) / "Library" / "bin"
libraries = []
extra = []
if runtime.is_dir():
    os.environ["PATH"] = str(runtime) + os.pathsep + os.environ.get("PATH", "")
    for module, version in (("tcl", tkinter.TclVersion), ("tk", tkinter.TkVersion)):
        dll = runtime / (module + str(version).replace(".", "") + "t.dll")
        if dll.is_file():
            libraries.append(dll)
            extra += ["--add-binary", f"{dll}:."]
subprocess.run([sys.executable,"-m","PyInstaller","--noconfirm","--onefile","--windowed",
                "--name",name,"--distpath","dist","--specpath","build",
                "--icon",str(root/"sld.ico"),"--add-data",f"{root/'sld.ico'}:.",
                "--add-data",f"{apk}:.",
                *extra, "--paths",str(root),"--log-level","WARN","desktop.py"],check=True)
archive = CArchiveReader(str(root/"dist"/f"{name}.exe"))
for source in [apk, *libraries]:
    if archive.extract(source.name) != source.read_bytes():
        raise SystemExit(f"Packaged dependency differs from build environment: {source.name}")
print(f"Verified {name}.exe with {apk.name} and Tcl {tkinter.Tcl().eval('info patchlevel')}")
