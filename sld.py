"""Sleep Like DaVinci – Windows Codex Stop hook and local settings."""
import hashlib
import hmac
import ipaddress
import json
import ntpath
import os
import re
import secrets
import socket
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path


HOME = Path.home() / ".sld"
CODEX = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
SETTINGS = HOME / "settings.json"
HOOKS = CODEX / "hooks.json"
FROZEN = getattr(sys, "frozen", False)
ORIGIN = Path(sys.executable) if FROZEN else Path(__file__)
SCRIPT = HOME / ("sld-hook.exe" if FROZEN else "sld.py")
LEVELS = {2: "静默", 3: "普通", 4: "高", 5: "紧急"}
VERSION = "0.9.1"
RETRY_WINDOW = 90
MAX_RETRIES = 3
PORT = 47861
DISCOVERY_PORT = PORT + 2
LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
WEEK = 7 * 86400


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, data):
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())


def settings():
    if not SETTINGS.exists():
        return {"projects": {}}
    cfg = json.loads(SETTINGS.read_text(encoding="utf-8"))
    if not isinstance(cfg.get("projects"), dict):
        raise ValueError("请检查 " + str(SETTINGS))
    return cfg


def membership_settings():
    """Read just the desktop's project links. The JSON file can predate SQLite migration."""
    keys = ("thread-project-assignments", "thread-project-membership-host-ids",
            "app-server-project-id-by-legacy-project-id-by-host", "projectless-thread-ids")
    db = CODEX / ".codex-global-state.sqlite"
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
                rows = con.execute("SELECT key, value FROM settings WHERE scope='global' "
                                   "AND key IN (?,?,?,?)", keys)
                return {key: json.loads(value) for key, value in rows}
        except (sqlite3.Error, ValueError, TypeError):
            # A stale JSON snapshot could move a thread back to an old project.
            return {}
    state = CODEX / ".codex-global-state.json"
    if state.is_file():
        try:
            data = json.loads(state.read_text(encoding="utf-8"))
            return {k: data[k] for k in keys if k in data}
        except (OSError, ValueError, TypeError):
            pass
    return {}


def thread_owners():
    """Missing entry permits a path fallback. None means explicitly outside local projects."""
    data = membership_settings()
    assignments = data.get("thread-project-assignments") or {}
    hosts = data.get("thread-project-membership-host-ids") or {}
    mappings = data.get("app-server-project-id-by-legacy-project-id-by-host") or {}
    if not all(isinstance(v, dict) for v in (assignments, hosts, mappings)):
        return {}
    aliases = next((ids for host, ids in mappings.items()
                    if host.startswith("local:") and normalize(host[6:]) == normalize(str(CODEX))
                    and isinstance(ids, dict)), {})
    owners = {}
    for thread, link in assignments.items():
        if not isinstance(link, dict):
            continue
        if hosts.get(thread, "local") != "local" or link.get("projectKind", "local") != "local":
            owners[thread] = None
            continue
        project = link.get("projectId")
        if isinstance(project, str) and project:
            owners[thread] = aliases.get(project, project)
    for thread in data.get("projectless-thread-ids") or []:
        owners[thread] = None
    return owners


def activity(con, projects, now, owners=None):
    if owners is None:
        owners = thread_owners()
    fields = {row[1] for row in con.execute("PRAGMA table_info(threads)")}
    if "id" not in fields:
        return
    dates = [field for field in ("recency_at_ms", "recency_at", "updated_at_ms", "updated_at")
             if field in fields]
    if not dates:
        return
    clock = "coalesce(" + ",".join(d if d.endswith("_ms") else d+"*1000" for d in dates) + ",0)"
    project_id = "project_id" if "project_id" in fields else "NULL"
    cwd_field = "cwd" if "cwd" in fields else "NULL"
    archived_field = "archived" if "archived" in fields else "0"
    exclude = " AND coalesce(lower(source),'') NOT LIKE '%subagent%'" if "source" in fields else ""
    rows = con.execute(f"SELECT id,{project_id},{cwd_field},{clock},{archived_field} FROM threads "
                       f"WHERE {clock} BETWEEN ? AND ?{exclude}", ((now-WEEK)*1000, now*1000))
    for project in projects.values():
        project.update(count=0, recent=0, assigned=0, archived=0)
    for thread, direct, cwd, stamp, archived in rows:
        if direct and (thread not in owners or (owners[thread] and owners[thread] not in projects)):
            owners[thread] = direct
        if thread in owners:
            key = owners[thread]
            if key not in projects:
                continue
            projects[key]["assigned"] += 1
        else:
            keys = matching(projects, cwd or "")
            if len(keys) != 1:
                continue
            key = keys.pop()
        item = projects[key]
        item["count"] += 1
        item["archived"] += int(bool(archived))
        item["recent"] = max(item["recent"], stamp)


def discover(owners=None, extra=None):
    """Prefer the desktop app's ordered project list. Never open its DB for writing."""
    databases = sorted(CODEX.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    for db in databases:
        try:
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as con:
                rows = con.execute("""
                    SELECT p.id, p.name, r.path FROM projects p
                    LEFT JOIN project_roots r ON p.id = r.project_id
                    ORDER BY p.position, r.position
                """).fetchall()
                projects = {}
                for key, name, root in rows:
                    item = projects.setdefault(key, {"name": name, "roots": []})
                    if root:
                        item["roots"].append(root)
                for key, item in (extra or {}).items():
                    if key.startswith("manual:"):
                        projects[key] = dict(item)
                activity(con, projects, time.time(), owners)
            return projects, "Codex"
        except sqlite3.Error:
            continue
    state = CODEX / ".codex-global-state.json"
    if state.exists():
        legacy = json.loads(state.read_text(encoding="utf-8")).get("local-projects", {})
        if legacy:
            return {k: {"name": v["name"], "roots": v["rootPaths"]}
                    for k, v in legacy.items()}, "旧版清单，可能不完整"
    return {}, "未读取到 Codex 项目"


def sync(cfg, persist=True, owners=None):
    old = cfg["projects"]
    projects, source = discover(owners, old)
    for key, project in projects.items():
        prev = old.get(key, {})
        project.update(enabled=prev.get("enabled", False), level=prev.get("level", 0))
    # Preserve the saved rules if the app database is temporarily unavailable.
    if source == "Codex" or not old:
        for key, item in old.items():
            if key.startswith("manual:"):
                projects.setdefault(key, item)
        cfg["projects"] = projects
    else:
        source = "使用上次保存的清单，请稍后刷新"
    # Imported entries are local snapshots. They never participate in Codex routing.
    for key, item in old.items():
        if key.startswith("chatgpt:"):
            cfg["projects"][key] = dict(item, enabled=False, roots=[])
    if persist and cfg["projects"] != old:
        save(SETTINGS, cfg)
    return source


def normalize(path):
    return ntpath.normcase(ntpath.normpath(path.removeprefix("\\\\?\\")))


def visible(projects):
    active, _, unknown = project_groups(projects)
    return active | unknown


def project_groups(projects, now=None):
    """Keep alert rules independent of whether their rows are collapsed."""
    now = time.time() if now is None else now
    active, inactive, unknown = {}, {}, {}
    for key, item in projects.items():
        if key.startswith("chatgpt:"):
            stamp = item.get("recent")
            fresh = (now-WEEK)*1000 <= stamp <= now*1000 if stamp else None
        else:
            fresh = item["count"] > 0 if "count" in item else None
        (unknown if fresh is None else active if fresh else inactive)[key] = item

    def ordered(items):
        return dict(sorted(items.items(), key=lambda pair: -pair[1].get("recent", 0)))
    return ordered(active), ordered(inactive), unknown


def import_projects(path):
    """Accept an explicitly selected project index, never open chat bodies or follow paths."""
    if path.stat().st_size > 2*1024*1024:
        raise ValueError("请选择小于 2 MB 的项目清单。")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = data.get("projects") if isinstance(data, dict) else data
    if isinstance(rows, dict):
        rows = [dict(v, id=k) if isinstance(v, dict) else v for k, v in rows.items()]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
        raise ValueError("请选择包含 projects 数组的本地项目清单。")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise ValueError("项目清单中的每一项都需包含 name。")
        name = " ".join(row["name"].split())
        identity = row.get("id", name)
        if not name or len(name) > 150 or not isinstance(identity, (int, str)) or not str(identity).strip():
            raise ValueError("项目名称或 ID 无效。")
        key = "chatgpt:" + hashlib.sha256(str(identity).encode()).hexdigest()
        if key in result:
            raise ValueError("检测到重复项目，请检查项目 ID。")
        stamp = row.get("updated_at", row.get("update_time"))
        if isinstance(stamp, str):
            try:
                stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            except (ValueError, OSError, OverflowError):
                raise ValueError("更新时间应为 ISO 日期、秒或毫秒时间戳。") from None
        if stamp is not None:
            if type(stamp) not in (int, float) or not 0 < stamp < 10**14:
                raise ValueError("项目更新时间无效。")
            stamp = int(stamp if stamp >= 10**11 else stamp * 1000)
            if stamp > time.time()*1000 + 60000:
                raise ValueError("项目更新时间晚于当前时间。")
        result[key] = dict(name=name, roots=[], recent=stamp or 0, enabled=False, level=0)
    return result


def effective(project):
    n = project.get("count", 0)
    return project["level"] or (5 if n >= 8 else 4 if n >= 3 else 3)


def matching(projects, cwd):
    cwd = normalize(cwd)
    matches = []
    for key, project in projects.items():
        for root in project["roots"]:
            root = normalize(root)
            if cwd == root or cwd.startswith(root.rstrip("\\") + "\\"):
                matches.append((len(root), key))
    if not matches:
        return set()
    longest = max(n for n, _ in matches)
    return {key for n, key in matches if n == longest}


def route(cfg, cwd, *, thread=None, owners=None):
    projects = cfg["projects"]
    if owners is not None and thread in owners:
        project = projects.get(owners[thread])
        if project is not None:
            # A just-finished turn can arrive before the recency index catches up.
            return (effective(project) if project["enabled"] else 0), project["name"]
        # Explicitly projectless or deleted projects cannot inherit another Codex rule.
        projects = {k: v for k, v in projects.items() if k.startswith("manual:")}
    keys = matching(projects, cwd)
    if len(keys) != 1:
        return 0, ""
    project = projects[keys.pop()]
    level = effective(project) if project["enabled"] and (thread or project.get("count", 1)) else 0
    return level, project["name"]


def priority(cfg, cwd, **kwargs):
    return route(cfg, cwd, **kwargs)[0]


def local_ip(host):
    try:
        address = ipaddress.IPv4Address(host.strip())
        if not any(address in net for net in LAN):
            raise ValueError()
    except ValueError:
        raise ValueError("请输入手机显示的局域网 IPv4 地址") from None
    return str(address)


def pairing(host, code):
    address = local_ip(host)
    code = re.sub(r"[\s-]", "", code).lower()
    if not re.fullmatch("[0-9a-f]{32}", code):
        raise ValueError("请输入手机上的 32 位配对码，可保留空格")
    return {"host": str(address), "code": code}


def phone():
    path = HOME / "phone.json"
    return pairing(**json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None


def find_phones(code=None, *, timeout=1.25, destination="255.255.255.255"):
    """Broadcast once per round to SLD only. Public hints require user pairing."""
    nonce = secrets.token_bytes(16)
    key = bytes.fromhex(code) if code else None
    query = (b"SLD6F" if key else b"SLD6Q") + nonce
    if key:
        query += hmac.digest(key, query, "sha256")
    expected = (b"SLD6R" if key else b"SLD6P") + nonce
    found = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(2):
            udp.sendto(query, (destination, DISCOVERY_PORT))
            end = time.monotonic() + timeout / 2
            while time.monotonic() < end:
                udp.settimeout(max(0.001, end - time.monotonic()))
                try:
                    response, (host, port) = udp.recvfrom(64)
                except TimeoutError:
                    break
                if (port != DISCOVERY_PORT or len(response) != (57 if key else 25)
                        or not response.startswith(expected)
                        or socket.inet_ntoa(response[21:25]) != host):
                    continue
                if key and not hmac.compare_digest(response[25:], hmac.digest(key, response[:25], "sha256")):
                    continue
                try:
                    found.add(local_ip(host))
                except ValueError:
                    continue
            if found and key:
                break
    return sorted(found)


def rediscover(device):
    """Return a verified address or None. Never accept a public pairing hint here."""
    try:
        hosts = find_phones(device["code"])
        if len(hosts) != 1:
            return None
        new = pairing(hosts[0], device["code"])
        if new != device:
            publish(new, 2, 0)
            if phone() != device:
                return None  # Keep any pairing completed while the query was in flight.
            save(HOME / "phone.json", new)
        return new
    except (OSError, ValueError):
        return None


def read_exact(conn, count):
    data = bytearray()
    while len(data) < count:
        chunk = conn.recv(count - len(data))
        if not chunk:
            raise ConnectionError("连接中断，请检查配对码")
        data.extend(chunk)
    return bytes(data)


def connect_phone(device, retry=False, *, recover=False):
    address = (device["host"], PORT)
    try:
        return socket.create_connection(address, timeout=4)
    except OSError:
        if recover:
            current = rediscover(device)
            if current:
                return socket.create_connection((current["host"], PORT), timeout=4)
        if not retry:
            raise
        # Only retry if no command has been sent.
        time.sleep(0.6)
        return socket.create_connection(address, timeout=4)


def reception(device):
    """Silent authenticated health check, never send a notification or pairing event."""
    key = bytes.fromhex(device["code"])
    try:
        with socket.create_connection((device["host"], PORT), timeout=1.5) as conn:
            challenge = read_exact(conn, 20)
            if challenge[:8] != b"SLD2SLD4":
                return "offline"
            command = bytes((6, 2))
            tag = hmac.digest(key, challenge + command, "sha256")
            conn.sendall(command + tag)
            try:
                ack = read_exact(conn, 33)
            except ConnectionError:
                # Older phones close an unknown command. An authenticated UDP
                # answer confirms the service, without overwriting "最近提醒".
                hosts = find_phones(device["code"], timeout=.65, destination=device["host"])
                return "legacy" if device["host"] in hosts else "offline"
            proof = hmac.digest(key, b"ack" + tag + ack[:1], "sha256")
            if not hmac.compare_digest(proof, ack[1:]):
                return "offline"
            return {0:"online", 1:"blocked"}.get(ack[0], "offline")
    except OSError:
        return "offline"


class NotSent(ConnectionError):
    """No notification command has been written to this connection."""


def network_reason(error):
    if isinstance(error, TimeoutError):
        return "连接超时"
    if isinstance(error, ConnectionRefusedError):
        return "手机拒绝连接，请检查接收开关"
    if isinstance(error, ConnectionError):
        return "连接中断"
    code = getattr(error, "winerror", None) or error.errno
    return f"网络不可达（{code}）" if code else "无法连接手机"


def publish(device, level, kind=1, apk=None, *, project=""):
    # kind 0 = connection check, 1 = test, 2 = Codex Stop, 3 = APK transfer
    if not device:
        raise ValueError("请先配对 Android 手机")
    if level not in LEVELS or kind not in (0, 1, 2, 3):
        raise ValueError("通知参数无效")
    key = bytes.fromhex(device["code"])
    try:
        connection = connect_phone(device, retry=kind in (2, 3), recover=kind != 0)
    except OSError as exc:
        if kind != 2:
            raise
        raise NotSent(network_reason(exc)) from exc
    with connection as conn:
        try:
            challenge = read_exact(conn, 20)
        except OSError as exc:
            if kind != 2:
                raise
            raise NotSent("等待手机握手时" + network_reason(exc)) from exc
        if challenge[:4] != b"SLD2":
            raise ConnectionError("手机协议版本不匹配")
        # 0.4 phones advertise name support. Older receivers keep the generic notification.
        if kind == 2 and project and challenge[4:8] == b"SLD4":
            kind = 4
        command = bytes([kind, level])
        tag = hmac.digest(key, challenge + command, "sha256")
        conn.sendall(command + tag)
        if kind == 4:
            proof = hmac.digest(key, b"phone" + tag, "sha256")
            if not hmac.compare_digest(read_exact(conn, 32), proof):
                raise ConnectionError("手机身份校验失败")
            name = " ".join(project.split())[:100].encode("utf-8")
            conn.sendall(len(name).to_bytes(4, "big") + name + hmac.digest(key, tag + name, "sha256"))
        if kind == 3:
            if not apk or len(apk) > 8*1024*1024:
                raise ValueError("更新包大小不符合要求")
            conn.settimeout(15)
            conn.sendall(len(apk).to_bytes(4, "big") + apk + hmac.digest(key, tag + apk, "sha256"))
        ack = read_exact(conn, 33)
        expected = hmac.digest(key, b"ack" + tag + ack[:1], "sha256")
        if not hmac.compare_digest(expected, ack[1:]):
            raise ConnectionError("手机回执验证失败")
        if ack[0] and kind == 3:
            raise ConnectionError("手机拒绝更新，请检查安装包版本和签名")
        if ack[0]:
            raise ConnectionError("请检查手机通知权限和对应的通知类别")
        return kind


def claim(turn):
    """A desktop window and a Stop hook may observe the same turn."""
    if not turn:
        return True
    with closing(sqlite3.connect(HOME / "deliveries.sqlite", timeout=2)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS seen (digest TEXT PRIMARY KEY, stamp INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS retryable (digest TEXT PRIMARY KEY, binding TEXT, failed REAL, attempt INTEGER)")
        db.execute("DELETE FROM retryable WHERE failed < ?", (time.time()-120,))
        db.execute("DELETE FROM seen WHERE stamp < ?", (time.time()-86400,))
        digest = hashlib.sha256(turn.encode()).hexdigest()
        return db.execute("INSERT OR IGNORE INTO seen VALUES (?,?)", (digest, int(time.time()))).rowcount == 1


def delivery_receipt(turn, *, record=False):
    """The window and the optional Stop hook can win the same delivery race."""
    if not turn or not (HOME/"deliveries.sqlite").is_file():
        return False
    digest = hashlib.sha256(turn.encode()).hexdigest()
    try:
        with closing(sqlite3.connect(HOME / "deliveries.sqlite", timeout=1)) as db, db:
            if record:
                db.execute("CREATE TABLE IF NOT EXISTS received (digest TEXT PRIMARY KEY, stamp INTEGER)")
                db.execute("DELETE FROM received WHERE stamp < ?", (time.time()-300,))
                db.execute("INSERT OR REPLACE INTO received VALUES (?,?)", (digest, int(time.time())))
            return db.execute("SELECT 1 FROM received WHERE digest=? AND stamp>=?",
                              (digest, time.time()-120)).fetchone() is not None
    except sqlite3.Error:
        return False


def retry_binding(device, name):
    return hmac.digest(bytes.fromhex(device["code"]), b"retry:"+name.encode(), "sha256").hex()


def defer(turn, device, name, attempt):
    digest = hashlib.sha256(turn.encode()).hexdigest()
    with closing(sqlite3.connect(HOME/"deliveries.sqlite", timeout=1)) as db, db:
        db.execute("INSERT OR REPLACE INTO retryable VALUES(?,?,?,?)",
                   (digest, retry_binding(device, name), time.time(), attempt))


def retry(event, confirmed):
    """Only a live watcher may retry, after a newer, successful silent check.

    Keep 'seen' intact. Deleting a single retry ticket atomically prevents a
    second window or a late hook from dispatching the same alert again.
    """
    turn = event["turn_id"]
    age = time.time() - event["completed_at"]
    expired = not 0 <= age < RETRY_WINDOW
    if (not confirmed and not expired) or not (HOME/"deliveries.sqlite").exists():
        return
    digest = hashlib.sha256(turn.encode()).hexdigest()
    with closing(sqlite3.connect(HOME/"deliveries.sqlite", timeout=1)) as db, db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retryable'").fetchone():
            return
        row = db.execute("SELECT binding,failed,attempt FROM retryable WHERE digest=?", (digest,)).fetchone()
        if not row:
            return
        binding, failed, attempt = row
        if not expired and not failed < confirmed <= time.time():
            return
        if not db.execute("DELETE FROM retryable WHERE digest=? AND failed=? AND attempt=?",
                          (digest,failed,attempt)).rowcount:
            return
    level, name = destination(event)
    device = phone()
    if not level or not device or not hmac.compare_digest(binding, retry_binding(device, name)):
        result = "提醒已取消 · 配对或项目设置已变化"
    elif expired or time.time()-event["completed_at"] >= RETRY_WINDOW:
        result = f"{name} · 发送失败 · 90 秒内未恢复连接，已停止补发"
    else:
        return deliver(event, device, level, name, attempt)
    log(result)
    return result


def destination(event):
    cfg = settings()
    owners = thread_owners()
    sync(cfg, persist=False, owners=owners)
    return route(cfg, event.get("cwd") or "", thread=event.get("session_id") or event.get("thread_id"),
                 owners=owners)


def handle(event):
    thread = event.get("session_id") or event.get("thread_id")
    cwd = event.get("cwd") or ""
    if (event.get("hook_event_name") != "Stop" or event.get("agent_id")
            or not (cwd or thread) or not SETTINGS.exists()):
        return
    level, name = destination(event)
    if not level or not claim(event.get("turn_id")):
        return
    try:
        device = phone()
    except (OSError, ValueError, TypeError):
        result = f"{name} · 发送失败 · 请检查手机配对设置"
        log(result)
        return result
    return deliver(event, device, level, name)


def deliver(event, device, level, name, attempt=0):
    try:
        version = publish(device, level, 2, project=name)
        delivery_receipt(event.get("turn_id"), record=True)
        status = "补发成功，手机已接收" if attempt else "手机已接收"
        result = f"{name} · {status} · {LEVELS[level]}"
        if version == 2:
            result += "（旧版手机不显示项目名）"
    except NotSent as exc:
        result = f"{name} · 发送失败 · {exc}"
        if (event.get("turn_id") and attempt < MAX_RETRIES and device
                and time.time()-event.get("completed_at",time.time()) < RETRY_WINDOW):
            defer(event["turn_id"], device, name, attempt+1)
            result += " · 电脑端运行中可在 90 秒内恢复后补发"
    except (OSError, ValueError) as exc:
        reason = str(exc) if type(exc) in (ConnectionError, ValueError) else "未收到回执，送达情况未知"
        result = f"{name} · 发送失败 · {reason}"
    log(result)
    return result


def log(text):
    atomic_write(HOME / "last.txt", f"{datetime.now():%m-%d %H:%M:%S}  {text}".encode())


def read_hooks():
    data = json.loads(HOOKS.read_text(encoding="utf-8-sig")) if HOOKS.exists() else {}
    groups = data.setdefault("hooks", {}).setdefault("Stop", [])
    if not isinstance(groups, list):
        raise ValueError("现有 Stop 配置格式异常，未修改")
    return data, groups


def ours(group):
    handlers = group.get("hooks", [])
    if len(handlers) != 1:
        return False
    command = handlers[0].get("command", "")
    return command.endswith(f' -I "{HOME / "sld.py"}" hook') or command == f'"{HOME / "sld-hook.exe"}" hook'


def installed():
    return any(map(ours, read_hooks()[1]))


def needs_update():
    return not SCRIPT.exists() or SCRIPT.read_bytes() != ORIGIN.read_bytes() or not any(
        ours(group) and str(SCRIPT) in group["hooks"][0]["command"] for group in read_hooks()[1])


def configure(enable):
    data, groups = read_hooks()
    if not enable and not any(map(ours, groups)):
        return
    groups[:] = [g for g in groups if not ours(g)]
    if enable:
        exe = sys.executable
        if ntpath.basename(exe).lower() == "pythonw.exe":
            exe = str(Path(exe).with_name("python.exe"))
        if re.search(r'[\s&()^]', exe):
            exe = f'"{exe}"'
        atomic_write(SCRIPT, ORIGIN.read_bytes())
        command = f'"{SCRIPT}" hook' if FROZEN else f'{exe} -I "{SCRIPT}" hook'
        groups.append({"hooks": [{"type": "command", "command": command,
                                  "async": True, "timeout": 15}]})
    elif not groups:
        del data["hooks"]["Stop"]
    if HOOKS.exists() and not (HOME / "hooks.before-sld.json").exists():
        atomic_write(HOME / "hooks.before-sld.json", HOOKS.read_bytes())
    save(HOOKS, data)


def hook_command():
    return next((group["hooks"][0]["command"] for group in read_hooks()[1] if ours(group)), "")


def hook_seen():
    try:
        return (HOME / "hook-seen.txt").stat().st_mtime_ns >= max(
            SCRIPT.stat().st_mtime_ns, HOOKS.stat().st_mtime_ns)
    except OSError:
        return False


def run_hook():
    try:
        if sys.stdin is not None:
            event = json.load(sys.stdin.buffer)
        else:
            # A GUI executable has no Python console, but Codex passes a Windows pipe.
            import ctypes
            import msvcrt
            get_handle = ctypes.windll.kernel32.GetStdHandle
            get_handle.restype = ctypes.c_void_p
            fd = msvcrt.open_osfhandle(get_handle(-10), os.O_RDONLY | os.O_BINARY)
            with os.fdopen(fd, "rb") as stream:
                event = json.load(stream)
        if event.get("hook_event_name") == "Stop":
            try:
                atomic_write(HOME / "hook-seen.txt", str(int(time.time())).encode("ascii"))
            except OSError:
                pass
        handle(event)
    except Exception as error:
        try:
            log("通知失败 · " + type(error).__name__)
        except OSError:
            pass
    if sys.stdout is not None:
        print("{}")


if __name__ == "__main__" and sys.argv[1:] == ["hook"]:
    run_hook()
