"""One-shot pairing. Windows initiates TCP and presents a fresh TLS certificate."""
import hashlib
import secrets
import socket
import ssl
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sld

# Support project-local build dependencies when running directly from source.
if not sld.FROZEN:
    tools = Path(__file__).resolve().parent / ".build-tools"
    if tools.is_dir() and str(tools) not in sys.path:
        sys.path.append(str(tools))


def _session_identity():
    # A fresh key per attempt. Only the transient TLS context retains the key.
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError as exc:
        raise ValueError("快速配对组件缺失，请安装 requirements.txt 或使用新版 EXE。") from exc
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SLD one-time pairing")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("sld.local")]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    # SSLContext requires a path. Encrypt the short-lived PEM even in the temp folder.
    password = secrets.token_hex(24).encode("ascii")
    with tempfile.TemporaryDirectory(prefix="sld-tls-") as directory:
        path = Path(directory) / "session.pem"
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.BestAvailableEncryption(password))
                         + cert.public_bytes(serialization.Encoding.PEM))
        ctx.load_cert_chain(path, password=password)
    return ctx, cert.public_bytes(serialization.Encoding.DER)


def _connect(host):
    for attempt in range(4):
        try:
            return socket.create_connection((host, sld.PORT + 1), timeout=3)
        except ConnectionRefusedError:
            if attempt == 3:
                raise ConnectionError(f"{host} 的配对端口未开启。请先点手机「快速配对」。") from None
            time.sleep(0.4)
        except TimeoutError:
            raise ConnectionError(f"连不上 {host} 的配对端口。请核对手机当前 IP 和 Wi-Fi 隔离设置。") from None


def request(host, show):
    host = sld.local_ip(host)
    with _connect(host) as sock:
        # Older phones were TLS servers and wait for ClientHello without a greeting.
        sock.settimeout(1.2)
        try:
            prefix = sock.recv(1)
        except TimeoutError:
            prefix = None
        sock.settimeout(12)
        if prefix is None:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            tls = ctx.wrap_socket(sock, server_hostname=host)
            certificate = tls.getpeercert(True)
        elif prefix == b"S" and sld.read_exact(sock, 3) == b"LD6":
            ctx, certificate = _session_identity()
            sock.sendall(len(certificate).to_bytes(2, "big") + certificate)
            tls = ctx.wrap_socket(sock, server_side=True)
        else:
            raise ConnectionError("该地址未返回配对标识，请检查手机当前 IP，再重新发起配对。")
        with tls:
            client = secrets.token_bytes(16)
            tls.sendall(client)
            server = sld.read_exact(tls, 16)
            digest = hashlib.sha256(certificate + client + server).hexdigest()
            show(digest[:8].upper())
            tls.settimeout(68)
            try:
                code = sld.read_exact(tls, 32).decode("ascii")
            except TimeoutError:
                raise ConnectionError("未在 60 秒内收到手机确认，请重新发起配对。") from None
            except ConnectionError:
                raise ConnectionError("手机已取消配对或连接中断，请重新发起。") from None
    return sld.pairing(host, code)


def latest_apk():
    packages = []
    folders = [Path(__file__).parent, Path(__file__).parent / "dist"]
    if getattr(sys, "frozen", False):
        folders.append(Path(sys.executable).parent)
    for path in (p for folder in folders for p in folder.glob("SleepLikeDaVinci-*.apk")):
        version = path.stem.split("-", 1)[1]
        if all(p.isdecimal() for p in version.split(".")):
            packages.append((tuple(map(int, version.split("."))), path))
    if not packages:
        raise ValueError("未找到本地 SLD 安装包")
    return max(packages)[1]
