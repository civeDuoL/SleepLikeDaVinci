"""Offline Android SDK build. Uses a persistent, local test signing key."""
import os
import subprocess
import secrets
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UNITY = Path(r"D:\Download\Tool\UnityHub\Editor\6000.3.27f2\Editor\Data\PlaybackEngines\AndroidPlayer")
SDK = Path(os.getenv("ANDROID_SDK_ROOT") or os.getenv("ANDROID_HOME") or UNITY/"SDK")
JDK = Path(os.getenv("JAVA_HOME") or UNITY/"OpenJDK") / "bin"
BT = SDK/"build-tools"/"36.0.0"
JAR = SDK/"platforms"/"android-36"/"android.jar"
release = ROOT.parent / "dist"
release.mkdir(exist_ok=True)
version = ET.parse(ROOT/"AndroidManifest.xml").getroot().get("{http://schemas.android.com/apk/res/android}versionName")
APK = release / f"SleepLikeDaVinci-{version}.apk"
KEY = ROOT/"local-test.p12"
PASSWORD = ROOT/"local-test.password"


def run(*args):
    subprocess.run(list(map(str, args)), cwd=ROOT, check=True)


def java(tool, *args):
    run(JDK/"java.exe", "-cp", BT/"lib"/tool[0], tool[1], *args)


signer = ("apksigner.jar", "com.android.apksigner.ApkSignerTool")
def compile_apk(out):
    run(BT/"aapt2.exe", "compile", "--dir", "res", "-o", out/"res.zip")
    run(BT/"aapt2.exe", "link", "-I", JAR, "--manifest", "AndroidManifest.xml",
        "--java", out, "-o", out/"base.apk", out/"res.zip")
    classes = out/"classes"
    classes.mkdir()
    run(JDK/"javac.exe", "-encoding", "UTF-8", "-source", "8", "-target", "8",
        "-bootclasspath", str(JAR)+os.pathsep+str(BT/"core-lambda-stubs.jar"),
        "-d", classes, out/"app/sld/local/R.java", *sorted(ROOT.glob("src/*.java")))
    java(("d8.jar", "com.android.tools.r8.D8"), "--lib", JAR, "--min-api", "26",
         "--output", out, *sorted(classes.rglob("*.class")))
    with zipfile.ZipFile(out/"base.apk", "a") as archive:
        archive.write(out/"classes.dex", "classes.dex")
    run(BT/"zipalign.exe", "-f", "4", out/"base.apk", out/"aligned.apk")

if not KEY.exists():
    PASSWORD.write_text(secrets.token_hex(20), encoding="ascii")
    run(JDK/"keytool.exe", "-genkeypair", "-alias", "sld", "-storetype", "PKCS12",
        "-keystore", KEY, "-storepass:file", PASSWORD, "-keyalg", "RSA", "-keysize", "3072",
        "-validity", "10000", "-dname", "CN=SLD Local Development")
with tempfile.TemporaryDirectory(prefix="sld-android-", dir=release) as tmp:
    out = Path(tmp)
    compile_apk(out)
    signed = out/"signed.apk"
    java(signer, "sign", "--ks", KEY, "--ks-pass", "file:"+str(PASSWORD),
         "--v4-signing-enabled", "false", "--out", signed, out/"aligned.apk")
    java(signer, "verify", "--verbose", signed)
    run(BT/"zipalign.exe", "-c", "4", signed)
    signed.replace(APK)
print(APK)
