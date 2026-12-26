"""User-confirmed, one-shot pairing with Android, independent of the Stop hook."""
import hashlib
import secrets
import socket
import ssl
import sys
import time
from pathlib import Path

import sld


def request(host, show):
    # The two screens compare a session code instead of using a public certificate authority.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    address = (sld.local_ip(host), sld.PORT+1)
    for attempt in range(5):
        try:
            sock = socket.create_connection(address, timeout=4)
            break
        except ConnectionRefusedError:
            if attempt == 4:
                raise ConnectionError("手机配对端口未开启。请先点手机上的「快速配对」。") from None
            time.sleep(0.6)
    with sock:
        sock.settimeout(12)
        with ctx.wrap_socket(sock, server_hostname=host) as secure:
            client = secrets.token_bytes(16)
            secure.sendall(client)
            server = sld.read_exact(secure, 16)
            digest = hashlib.sha256(secure.getpeercert(True) + client + server).hexdigest()
            show(digest[:8].upper())
            secure.settimeout(68)
            code = sld.read_exact(secure, 32).decode("ascii")
    return sld.pairing(host, code)


def latest_apk():
    packages = []
    folders = [Path(__file__).parent]
    if getattr(sys, "frozen", False):
        folders.append(Path(sys.executable).parent)
    for path in (p for folder in folders for p in folder.glob("SleepLikeDaVinci-*.apk")):
        version = path.stem.split("-", 1)[1]
        if all(p.isdecimal() for p in version.split(".")):
            packages.append((tuple(map(int, version.split("."))), path))
    if not packages:
        raise ValueError("未找到本地 SLD 安装包")
    return max(packages)[1]
