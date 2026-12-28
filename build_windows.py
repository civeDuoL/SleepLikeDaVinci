"""Build a portable, windowed executable with the companion APK inside."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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
# Supersample the original moon artwork and render native frames for Windows DPI steps.
icon = Image.new("RGBA", (2048, 2048))
draw = ImageDraw.Draw(icon)
def scaled(points):
    return tuple(v * 4 for v in points)
draw.rounded_rectangle(scaled((8,8,504,504)), 520, fill="#192849")
draw.ellipse(scaled((75,92,417,434)), fill="#b7dbff")
draw.ellipse(scaled((173,36,457,320)), fill="#192849")
draw.polygon(scaled((342,66,367,136,435,161,367,186,342,257,317,186,249,161,317,136)), fill="#fdbe76")
sizes = (16,20,24,28,32,36,40,44,45,48,52,54,56,60,63,64,72,80,81,90,96,108,128,160,192,256)
# Readers (including a live desktop and its tray) must never see partial ICO headers.
with tempfile.TemporaryDirectory(dir=root) as staging:
    dest = Path(staging)
    icon.save(dest/"sld.ico",sizes=[(n,n) for n in sizes])
    icon.resize((1024,1024),Image.Resampling.LANCZOS).save(dest/"sld.png", optimize=True)
    for filename in ("sld.ico","sld.png"):
        (dest/filename).replace(root/filename)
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
for source in [apk, root/"sld.ico", *libraries]:
    if archive.extract(source.name) != source.read_bytes():
        raise SystemExit(f"Packaged dependency differs from build environment: {source.name}")
print(f"Verified {name}.exe with {apk.name} and Tcl {tkinter.Tcl().eval('info patchlevel')}")
