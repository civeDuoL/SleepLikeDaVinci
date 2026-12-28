import gc
import json
import os
import socket
import subprocess
import sqlite3
from datetime import datetime, timezone
import time
import watch
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import sld
import pairing


class SLDTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        patches = patch.multiple(sld, HOME=home, CODEX=home, SCRIPT=home/"sld.py",
                                 SETTINGS=home/"settings.json", HOOKS=home/"hooks.json")
        patches.start()
        self.addCleanup(patches.stop)
        self.cfg = sld.settings()
        self.device = sld.pairing("192.168.0.14", "1234 abcd " * 4)
        sld.save(home/"phone.json", self.device)
        self.cfg["projects"] = {
            "a": dict(name="一", roots=["D:/Dev", "C:/测试 目录"], enabled=True, level=4),
            "b": dict(name="二", roots=["D:/Dev/quiet"], enabled=False, level=5),
        }
        sld.save(sld.SETTINGS, self.cfg)

    def test_path_matching(self):
        for path, expected in [(r"d:\dev\sub", 4), ("D:/dev/quiet/src", 0),
                               (r"\\?\C:\测试 目录", 4), ("D:/Developer", 0), ("E:/dev", 0)]:
            self.assertEqual(sld.priority(self.cfg, path), expected)

    def test_shared_path(self):
        self.cfg["projects"]["b"]["roots"].append("D:/DEV")
        self.assertEqual(sld.priority(self.cfg, "D:/dev/src"), 0)

    @patch("sld.publish")
    def test_filter_and_privacy(self, send):
        e = dict(cwd="D:/dev", last_assistant_message="private", hook_event_name="Stop")
        for changes in ({"agent_id": "test"}, {"hook_event_name": "SubagentStop"},
                        {"hook_event_name": "Interrupt"}, {"cwd": "D:/Dev/quiet"}):
            sld.handle(e | changes)
        send.assert_not_called()
        sld.handle(e)
        send.assert_called_once_with(self.device, 4, 2, project="一")

    def test_pairing(self):
        self.assertEqual(sld.phone()["code"], "1234abcd" * 4)
        for host in ["localhost", "8.8.8.8", "172.32.0.1", "127.0.0.1"]:
            with self.assertRaises(ValueError):
                sld.pairing(host, self.device["code"])
        with self.assertRaises(ValueError):
            sld.pairing("10.0.0.2", "1234")

    @patch("sld.time.sleep")
    @patch("sld.socket.create_connection")
    def test_retry_only_before_delivery(self, connect, sleep):
        connection = object()
        connect.side_effect = [TimeoutError(), connection]
        self.assertIs(sld.connect_phone(self.device, retry=True), connection)
        self.assertEqual(connect.call_count, 2)

    def event(self, turn="first"):
        return dict(hook_event_name="Stop", session_id="demo", cwd="D:/dev",
                    turn_id=turn, completed_at=time.time())

    def test_timeout_then_verified_recovery_once(self):
        event = self.event()
        with patch("sld.connect_phone",side_effect=TimeoutError()):
            self.assertIn("连接超时", sld.handle(event))
        self.assertFalse(sld.delivery_receipt("first"))
        with patch("sld.publish",return_value=4) as send:
            self.assertIsNone(sld.handle(event))
            self.assertIsNone(sld.retry(event, event["completed_at"]))
            self.assertIsNone(sld.retry(event, 0))
            send.assert_not_called()
            moved = self.device | {"host":"192.168.0.35"}
            sld.save(sld.HOME/"phone.json",moved)
            self.assertIn("补发成功",sld.retry(event,time.time()))
            self.assertIsNone(sld.retry(event,time.time()))
            self.assertIsNone(sld.handle(event))
            send.assert_called_once_with(moved,4,2,project="一")
            self.assertTrue(sld.delivery_receipt("first"))

    def test_expiry_disabled_or_new_pairing_cancel_retry(self):
        with patch("sld.connect_phone",side_effect=TimeoutError()):
            events = [self.event(str(i)) for i in range(3)]
            for event in events:
                sld.handle(event)
        with patch("sld.publish") as send:
            expired = events[0] | {"completed_at":time.time()-91}
            self.assertIn("停止补发",sld.retry(expired,0))
            self.cfg["projects"]["a"]["enabled"] = False
            sld.save(sld.SETTINGS,self.cfg)
            self.assertIn("取消",sld.retry(events[1],time.time()))
            self.cfg["projects"]["a"]["enabled"] = True
            sld.save(sld.SETTINGS,self.cfg)
            sld.save(sld.HOME/"phone.json",self.device | {"code":"f"*32})
            self.assertIn("取消",sld.retry(events[2],time.time()))
            for event in events:
                self.assertIsNone(sld.retry(event,time.time()))
            send.assert_not_called()

    def test_no_retry_if_command_might_have_arrived(self):
        for i, error in enumerate([TimeoutError(), ConnectionResetError()]):
            event = self.event(str(i))
            with patch("sld.connect_phone") as connect:
                conn = connect.return_value.__enter__.return_value
                conn.recv.side_effect = [b"SLD2"+bytes(16),error]
                self.assertIn("送达情况未知",sld.handle(event))
                self.assertIsNone(sld.retry(event,time.time()))
                conn.sendall.assert_called_once()
                self.assertFalse(sld.delivery_receipt(str(i)))

    def test_retry_budget_and_no_command_before_handshake(self):
        event = self.event()
        with patch("sld.connect_phone") as connect:
            conn = connect.return_value.__enter__.return_value
            conn.recv.side_effect = TimeoutError()
            self.assertIn("握手",sld.handle(event))
            for _ in range(5):
                sld.retry(event,time.time())
            self.assertEqual(connect.call_count,1+sld.MAX_RETRIES)
            conn.sendall.assert_not_called()

    def test_watch_recovery_reports_only_real_receipt(self):
        event = self.event()
        monitor = watch.PhoneMonitor()
        stop = MagicMock()
        stop.is_set.return_value = False
        events = []
        def advance(seconds):
            monitor.confirmed = time.time()
            if "completion" in events or stop.wait.call_count >= 3:
                stop.is_set.return_value = True
        stop.wait.side_effect = advance
        with patch("watch.threading.Thread"), patch("watch.Watcher.poll",side_effect=[[event],[],[]]), \
                patch("sld.publish",side_effect=[sld.NotSent("连接超时"),4]) as send:
            watch.run(stop,lambda state,text:events.append(state),monitor)
        self.assertEqual(events,["active","notice","notice","completion"])
        self.assertEqual(send.call_count,2)

    def compile_receiver(self):
        java = Path(os.environ.get("JAVA_HOME") or
                    r"D:\Download\Tool\UnityHub\Editor\6000.3.27f2\Editor\Data\PlaybackEngines\AndroidPlayer\OpenJDK")/"bin"
        if not (java/"javac.exe").exists():
            self.skipTest("Set JAVA_HOME to run the Java protocol test")
        subprocess.run([java/"javac.exe", "-d", sld.HOME, "android/src/Protocol.java", "android/src/Discovery.java",
                        "android/test/Loopback.java"], check=True)
        return java

    def test_handover_delivers_once_to_a_new_address(self):
        java = self.compile_receiver()
        with subprocess.Popen([java/"java.exe", "-cp", sld.HOME, "app.sld.local.Loopback",
                               "handover"], stdout=subprocess.PIPE, text=True) as server:
            tcp, udp = map(int, server.stdout.readline().split())
            device = self.device | {"host": "127.0.0.2"}
            sld.save(sld.HOME/"phone.json", device)
            find = sld.find_phones
            def loopback(host):
                self.assertIn(host, ["127.0.0.1", "127.0.0.2"])
                return host
            with patch.multiple(sld, PORT=tcp, DISCOVERY_PORT=udp, local_ip=loopback,
                                find_phones=lambda code: find(code, destination="127.0.0.1")):
                self.assertEqual(sld.publish(sld.phone(), 4, 2, project="Demo"), 4)
                self.assertEqual(sld.phone(), device | {"host": "127.0.0.1"})
            self.assertEqual(server.wait(timeout=5), 0)
            self.assertEqual(server.stdout.read().splitlines(), ["verified", "delivered"])

    def test_java_interop(self):
        java = self.compile_receiver()
        for args in [[], ["pairing"]]:
            with subprocess.Popen([java/"java.exe", "-cp", sld.HOME, "app.sld.local.Loopback",
                                   "udp", *args], stdout=subprocess.PIPE, text=True) as udp:
                port = int(udp.stdout.readline())
                ip = "127.0.0.1"
                def discover(key=None):
                    return sld.find_phones(key, timeout=0.25, destination=ip)
                try:
                    with patch.object(sld, "DISCOVERY_PORT", port), patch.object(sld, "local_ip", return_value=ip):
                        self.assertEqual(discover(), [ip] if args else [])
                        self.assertEqual(discover("a"*32), [])
                        self.assertEqual(discover(self.device["code"]), [ip])
                finally:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as end:
                        end.sendto(b"!", (ip, port))
                self.assertEqual(udp.wait(timeout=4), 0)
        for args in [[], ["reject"]]:
            with subprocess.Popen([java/"java.exe", "-cp", sld.HOME, "app.sld.local.Loopback",
                                   "v6", *args], stdout=subprocess.PIPE, text=True) as tls:
                checks = []
                with patch.object(sld, "PORT", int(tls.stdout.readline())-1), patch.object(
                        sld, "local_ip", return_value="127.0.0.1"):
                    if args:
                        with self.assertRaisesRegex(ConnectionError, "取消"):
                            pairing.request("127.0.0.1",checks.append)
                    else:
                        device = pairing.request("127.0.0.1",checks.append)
                        self.assertEqual(device["code"],self.device["code"])
                    self.assertEqual(checks,[tls.stdout.readline().strip()])
                self.assertEqual(tls.wait(timeout=5),0)
        store = sld.HOME/"test.p12"
        subprocess.run([java/"keytool.exe","-genkeypair","-alias","test","-keyalg","EC",
                        "-keystore",store,"-storepass","only-for-testing","-dname","CN=localhost"],
                       check=True, capture_output=True)
        with subprocess.Popen([java/"java.exe",f"-Djavax.net.ssl.keyStore={store}",
                               "-Djavax.net.ssl.keyStorePassword=only-for-testing",
                               "-cp",sld.HOME,"app.sld.local.Loopback","tls"],
                              stdout=subprocess.PIPE,text=True) as tls:
            checks = []
            with patch.object(sld, "PORT", int(tls.stdout.readline())-1), patch.object(
                    sld, "local_ip", return_value="127.0.0.1"):
                device = pairing.request("127.0.0.1",checks.append)
                self.assertEqual(device["code"],self.device["code"])
                self.assertEqual(checks,[tls.stdout.readline().strip()])
            self.assertEqual(tls.wait(timeout=5),0)
        with subprocess.Popen([java/"java.exe", "-cp", sld.HOME, "app.sld.local.Loopback"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
            proc.stdin.write(self.device["code"]+"\n")
            proc.stdin.flush()
            device = self.device | {"host": "127.0.0.1"}
            with patch.object(sld, "PORT", int(proc.stdout.readline())):
                with self.assertRaises(ConnectionError):
                    sld.publish(device | {"code": "f"*32}, 5)
                sld.publish(device, 2, 0)
                for level in sld.LEVELS:
                    sld.publish(device, level, 2 if level == 4 else 1)
                with self.assertRaisesRegex(ConnectionError, "通知权限"):
                    sld.publish(device, 3, 2)
                sld.publish(device, 2, 3, bytes([1,2,3]))
                self.assertEqual(sld.publish(device, 5, 2, project="毕设 / SLD"), 4)
            self.assertEqual(proc.wait(timeout=6), 0)
            self.assertEqual(proc.stdout.read().splitlines(),
                             ["0:2","1:2","1:3","2:4","1:5","2:3","3:2","4:5"])

    def test_install_uninstall(self):
        original = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "foo"}]}],
                              "SessionStart": []}}
        sld.save(sld.HOOKS, original)
        sld.configure(True)
        sld.configure(True)
        self.assertTrue(sld.installed())
        self.assertEqual(len(sld.read_hooks()[1]), 2)
        sld.configure(False)
        self.assertFalse(sld.installed())
        self.assertEqual(json.loads(sld.HOOKS.read_text()), original)

    def test_invalid_config(self):
        sld.HOOKS.write_text("invalid")
        with self.assertRaises(ValueError):
            sld.configure(True)
        self.assertEqual(sld.HOOKS.read_text(), "invalid")

    def test_project_sync(self):
        con = sqlite3.connect(sld.CODEX/"state_5.sqlite")
        con.executescript("""
            CREATE TABLE projects (id TEXT, name TEXT, position INTEGER);
            CREATE TABLE project_roots (project_id TEXT, path TEXT, position INTEGER);
            INSERT INTO projects VALUES ('a','A',1),('c','C',2);
            INSERT INTO project_roots VALUES ('a','C:/new',1),('a','D:/new',2);
        """)
        con.close()
        self.cfg["projects"]["manual:X"] = self.cfg["projects"]["b"]
        self.assertEqual(sld.sync(self.cfg), "Codex")
        projects = sld.settings()["projects"]
        self.assertEqual(list(projects), ["a", "c", "manual:X"])
        self.assertEqual(projects["a"]["roots"], ["C:/new", "D:/new"])
        self.assertTrue(projects["a"]["enabled"])
        self.assertFalse(projects["c"]["enabled"])

    def test_weekly_activity(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE threads(id, project_id, cwd, recency_at_ms, updated_at, source)")
        now = 1800000000
        cutoff = now - sld.WEEK
        db.executemany("INSERT INTO threads VALUES(?,?,?,?,?,?)", [
            ("first", None, "D:/dev/src", cutoff*1000, now, "vscode"),
            ("old", None, "D:/dev/quiet", cutoff*1000-1, now, "vscode"),
            ("agent", None, "D:/dev/quiet", now*1000, now, '{"subagent":{}}'),
            ("nested", "a", "D:/dev/quiet", None, now-10, "cli"),
            ("other", None, "D:/developer", now*1000, now, "cli"),
        ])
        projects = self.cfg["projects"]
        sld.activity(db, projects, now)
        self.assertEqual(list(sld.visible(projects)), ["a"])
        self.assertEqual(projects["a"]["count"], 2)
        sld.activity(db, projects, now+sld.WEEK)
        self.assertFalse(sld.visible(projects))
        self.assertTrue(projects["a"]["enabled"])
        self.assertEqual(sld.priority(self.cfg, "D:/dev"), 0)
        db.execute("INSERT INTO threads VALUES('new',NULL,'D:/dev',NULL,?,'cli')",(now+sld.WEEK,))
        sld.activity(db, projects, now+sld.WEEK)
        self.assertEqual(sld.priority(self.cfg, "D:/dev"), 4)

    def test_auto_and_manual(self):
        project = self.cfg["projects"]["a"]
        for count, level in [(1,3),(2,3),(3,4),(7,4),(8,5),(15,5)]:
            project.update(count=count,level=0)
            self.assertEqual(sld.priority(self.cfg,"D:/dev"), level)
            project["level"] = 2
            self.assertEqual(sld.priority(self.cfg,"D:/dev"), 2)

    def desktop_links(self):
        with sqlite3.connect(sld.CODEX/".codex-global-state.sqlite") as con:
            con.execute("CREATE TABLE settings(scope,key,value)")
            entries = {
                "thread-project-assignments": {
                    t: {"projectKind": "local", "projectId": "legacy-a"}
                    for t in ("moved", "shared", "remote", "agent", "stale")
                },
                "thread-project-membership-host-ids": {"remote": "other-pc", "moved":"local"},
                "projectless-thread-ids": ["loose"],
                "app-server-project-id-by-legacy-project-id-by-host": {
                    "local:D:/other": {"legacy-a": "b"},
                    "local:" + str(sld.CODEX).upper(): {"legacy-a": "a"},
                },
            }
            con.executemany("INSERT INTO settings VALUES('global',?,?)",
                            [(key,json.dumps(value)) for key,value in entries.items()])
        con.close()
        sld.save(sld.CODEX/".codex-global-state.json", {
            "thread-project-assignments": {"moved": {"projectId": "b"}}})

    def test_desktop_membership(self):
        self.desktop_links()
        projects = self.cfg["projects"]
        projects["a"]["roots"].append("D:/shared")
        projects["b"]["roots"].append("D:/shared")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE threads(id,project_id,cwd,updated_at,source,archived)")
        now = 1800000000
        db.executemany("INSERT INTO threads VALUES(?,?,?,?,?,?)", [
            ("moved", None, "D:/old-name", now, "vscode", 1),
            ("shared", None, "D:/shared", now-10, "vscode", 0),
            ("loose", None, "D:/dev", now, "vscode", 0),
            ("remote", None, "D:/dev", now, "vscode", 0),
            ("stale", None, "D:/dev", now-sld.WEEK-1, "cli", 0),
            ("agent", None, "D:/dev", now, "subagent", 0),
            ("by-id", "b", "D:/dev", now, "cli", 0),
            ("by-dir", None, "D:/dev", now, "cli", 0),
        ])
        owners = sld.thread_owners()
        sld.activity(db, projects, now, owners)
        self.assertEqual(projects["a"]["count"], 3)
        self.assertEqual(projects["a"]["assigned"], 2)
        self.assertEqual(projects["a"]["archived"], 1)
        self.assertEqual(projects["b"]["count"], 1)
        self.assertEqual(sld.priority(self.cfg, "D:/dev", thread="by-id", owners=owners), 0)
        self.assertEqual(sld.priority(self.cfg, "D:/dev", thread="loose", owners=owners), 0)

    @patch("sld.publish")
    def test_stop_routed_by_session(self, send):
        self.desktop_links()
        sld.handle(dict(hook_event_name="Stop", session_id="moved", cwd="D:/old-name"))
        send.assert_called_once_with(self.device, 4, 2, project="一")
        send.reset_mock()
        sld.handle(dict(hook_event_name="Stop", session_id="loose", cwd="D:/dev"))
        send.assert_not_called()

    @patch("sld.publish")
    def test_live_window_and_hook_share_one_delivery(self, send):
        self.desktop_links()
        folder = sld.CODEX/"sessions"
        folder.mkdir()
        path = folder/"rollout-demo.jsonl"
        def event(turn, typ="task_complete", before=0):
            return (json.dumps(dict(timestamp=datetime.fromtimestamp(
                time.time()-before, timezone.utc).isoformat(), type="event_msg",
                payload=dict(type=typ,turn_id=turn,last_agent_message="private")))+"\n").encode()
        path.write_bytes(event("previous",before=10))
        con = sqlite3.connect(sld.CODEX/"state_5.sqlite")
        con.execute("CREATE TABLE threads(id,cwd,rollout_path,source,archived)")
        con.execute("INSERT INTO threads VALUES('moved','D:/old',?,'vscode',0)",(str(path),))
        con.commit()
        con.close()
        listener = watch.Watcher()
        self.assertEqual(listener.poll(), [])
        with path.open("ab") as f:
            f.write(event("abort","turn_aborted")+event("now")[:-1])
        self.assertEqual(listener.poll(), [])
        with path.open("ab") as f:
            f.write(b"\n")
        events = listener.poll()
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]["turn_id"],"now")
        self.assertNotIn("private",repr(events))
        self.assertEqual(listener.poll(),[])
        sld.handle(events[0])
        sld.handle(events[0])
        send.assert_called_once_with(self.device, 4, 2, project="一")

    @patch("sld.find_phones", return_value=[])
    @patch("watch.run", return_value=None)
    def test_pair_buttons_never_confuse_saved_and_quick(self, watcher, search):
        import desktop
        gc.collect()
        window = desktop.tk.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        app = desktop.App(window)
        for title, fresh in [("发起快速配对",True),("保留原配对，仅更新地址",False),("使用备用长码",False)]:
            app.pair()
            dialog = next(w for w in window.winfo_children() if isinstance(w, desktop.tk.Toplevel))
            entries = [dialog.address, dialog.code]
            app.results.get(timeout=3)()
            self.assertEqual(entries[0].get(), "")
            entries[0].insert(0, self.device["host"])
            self.assertEqual(entries[1].get(), "")
            entries[1].insert(0, "a"*32)
            with patch("pairing.request",return_value=self.device) as quick, patch("sld.publish") as check:
                next(x for x in dialog.winfo_children() if isinstance(x,desktop.tk.Button)
                     and x.cget("text")==title).invoke()
                app.results.get(timeout=4)()
                self.assertEqual(quick.called, fresh)
                expected = self.device if title!="使用备用长码" else self.device | {"code":"a"*32}
                check.assert_called_once_with(expected,2,0)

    @patch("watch.run", return_value=None)
    def test_ui(self, watcher):
        import desktop
        window = desktop.tk.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        app = desktop.App(window)
        row = app.rows.winfo_children()[0]
        switch, combo = row.winfo_children()[:2]
        switch.invoke()
        combo.current(1)
        combo.event_generate("<<ComboboxSelected>>")
        window.update()
        project = sld.settings()["projects"]["a"]
        self.assertFalse(project["enabled"])
        self.assertEqual(project["level"], 2)
        app.refresh()
        self.assertEqual(len(app.rows.winfo_children()), 4)
        self.assertFalse(any(w.cget("text") == "试听" for row in app.rows.winfo_children()
                             for w in row.winfo_children() if isinstance(w,desktop.tk.Button)))
        with patch("desktop.messagebox.showerror") as popup, patch.object(app.monitor, "check", return_value=(self.device, "offline")):
            app.trial.invoke()
            app.results.get(timeout=3)()
            popup.assert_not_called()
            self.assertIn("开启接收", app.feedback.cget("text"))
            self.assertIsNotNone(app.flash.timer)
            self.assertFalse(app.busy)
        self.assertIn("未响应", app.error(TimeoutError()))


if __name__ == "__main__":
    unittest.main()
