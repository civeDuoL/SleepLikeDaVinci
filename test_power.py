"""Power safety regression tests. No process is shut down or signalled by this suite."""
import hmac
import os
import socket
import json
from pathlib import Path
import sqlite3
import subprocess
import time
import unittest
from unittest.mock import MagicMock, patch

import power
import safety
import watch
import sld
from test_pairing import Isolated


class TaskTest(Isolated):
    def setUp(self):
        super().setUp()
        self.folder = sld.CODEX/"sessions"
        self.folder.mkdir()
        self.path = self.folder/"rollout-1.jsonl"
        self.db = sld.CODEX/"state_5.sqlite"
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE threads (id, rollout_path, updated_at, archived, source)")
            db.execute("INSERT INTO threads VALUES(?,?,?,0,'cli')", ("a", str(self.path), time.time()))
        db.close()
        self.add("task_complete")
        self.checker = safety.TaskCheck()

    def add(self, typ, path=None):
        with (path or self.path).open("ab") as file:
            file.write(json.dumps({"type": "event_msg", "payload": {"type": typ}}).encode()+b"\n")

    def test_in_progress_recheck_and_cancel(self):
        baseline = self.checker.check()
        self.assertTrue(baseline)
        self.add("task_started")
        with self.assertRaises(safety.Blocked) as error:
            self.checker.check()
        self.assertEqual(error.exception.reason, 3)
        self.add("turn_aborted")
        self.assertNotEqual(baseline, self.checker.check())

    def test_tail_partial_or_unreadable(self):
        self.checker.check()
        for data in (b'{"type":"event_msg"', b"junk\n", b"{}\n", b"", b'{"type":"event_msg"}\n'):
            self.path.write_bytes(data)
            with self.assertRaises(safety.Blocked):
                self.checker.check()
        self.path.unlink()
        with self.assertRaises(safety.Blocked):
            self.checker.check()

    def test_unstarted_subagent_and_changed_subagent(self):
        path = self.folder/"rollout-child.jsonl"
        self.add("thread_settings_applied", path)
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO threads VALUES(?,?,?,0,'subagent')", ("b",str(path),time.time()))
        db.close()
        self.assertEqual(len(self.checker.check()), 2)
        self.add("task_started", path)
        with self.assertRaises(safety.Blocked):
            self.checker.check()

    def test_recent_missing_index_and_historical_cleanup(self):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO threads VALUES(?,?,?,0,'cli')",
                       ("old",str(self.folder/"rollout-old.jsonl"),time.time()-2*sld.WEEK))
        db.close()
        self.assertEqual(len(self.checker.check()), 1)
        self.db.unlink()
        with self.assertRaises(safety.Blocked):
            self.checker.check()

    def test_live_choice_and_metadata(self):
        with patch("watch.sessions",return_value=[("a","D:/Demo",str(self.path))]), \
                patch("sld.thread_owners",return_value={}):
            choices = lambda: watch.active_turns({"projects":{}})
            self.assertFalse(choices())
            with self.path.open("ab") as file:
                file.write(b'{"type":"event_msg","payload":{"type":"task_started","turn_id":"round1"}}\n')
                file.write(b'{"type":"turn_context"}\n{"type":"event_msg","payload":{"type":"user_message"}}\n')
                file.write(b'{"type":"token_usage_record"}\n{"type":"world_state"}\n')
            self.assertEqual(choices()[0][1],("a","round1",str(self.path)))
            with self.assertRaises(safety.Blocked):
                self.checker.check()
            self.add("turn_aborted")
            self.assertFalse(choices())

    def test_overlay_is_narrowly_scoped(self):
        args = ("C:/Tools/SpeedBall.exe","HwndWrapper[SpeedBall.exe;;123]","")
        self.assertTrue(safety.window_allowed(*args,0x96000000,0x80088))
        for style, ext in ((0x96000000,0),(0x96C00000,0x80088),(0xB6000000,0x80088)):
            self.assertFalse(safety.window_allowed(*args,style,ext))
        self.assertFalse(safety.window_allowed("other.exe",args[1],"",0x96000000,0x80088))
        self.assertFalse(safety.window_allowed(args[0],"Document","",0x96000000,0x80088))

    def test_path_escape(self):
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE threads SET rollout_path=?", (str(self.folder/".."/"rollout-other.jsonl"),))
        db.close()
        self.add("task_complete", sld.CODEX/"rollout-other.jsonl")
        with self.assertRaises(safety.Blocked):
            self.checker.check()

    def test_receipts_require_a_real_ack(self):
        sld.save(sld.SETTINGS, {"projects":{"manual:demo":dict(
            roots=["D:/demo"], name="Demo", enabled=True, level=3)}})
        event = dict(hook_event_name="Stop", cwd="D:/demo", turn_id="A")
        with patch("sld.publish", side_effect=ConnectionRefusedError):
            sld.handle(event)
        self.assertFalse(sld.delivery_receipt("A"))
        with patch("sld.publish", return_value=4):
            sld.handle(event | dict(turn_id="B"))
        self.assertTrue(sld.delivery_receipt("B"))
        self.assertFalse(sld.delivery_receipt("C"))


class SafetyTest(unittest.TestCase):
    def test_wps_without_document_windows(self):
        self.assertFalse(safety.WPS_APPS & safety.EDITORS)
        for kind in ("IME","QEventDispatcherWin32_Internal_Widget123",
                     "__#_ACCOUNTSDK WINIPC CHANNEL NAME_#__","KAccountWnd_Kso_classname_qingSdk"):
            self.assertTrue(safety.wps_helper(kind,False))
            self.assertFalse(safety.wps_helper(kind,True))
        for kind in ("KMainWindow", "OpusApp", "Qt6QWindowIcon", "", "unrecognized"):
            self.assertFalse(safety.wps_helper(kind,True))
            self.assertFalse(safety.wps_helper(kind,False))


    def test_editor_or_unknown_window_blocks(self):
        self.assertFalse(safety.window_allowed(r"C:\Apps\editor.exe", "Chrome_WidgetWin_1", "draft"))
        self.assertFalse(safety.window_allowed(r"C:\Temp\explorer.exe", "Shell_TrayWnd", ""))
        self.assertFalse(safety.window_allowed(r"C:\Windows\explorer.exe", "CabinetWClass", "Documents"))
        self.assertTrue(safety.window_allowed(r"C:\Windows\explorer.exe", "Shell_TrayWnd", ""))
        code = r"C:\Program Files\WindowsApps\OpenAI.Codex_1.0_x64\app\Codex.exe"
        self.assertFalse(safety.window_allowed(code, "Chrome_WidgetWin_1", "*unwritten"))
        self.assertTrue(safety.window_allowed(code, "Chrome_WidgetWin_1", "Codex"))

    @patch("power.subprocess.run")
    def test_native_command_is_fixed_without_force_or_delay(self, run):
        # Mocked before entering the only adapter with access to shutdown.exe.
        power.shutdown()
        cmd = run.call_args.args[0]
        self.assertEqual(Path(cmd[0]).name.lower(), "shutdown.exe")
        self.assertTrue(Path(cmd[0]).is_absolute())
        self.assertEqual(cmd[1:], ["/s","/t","0"])
        self.assertFalse(run.call_args.kwargs.get("shell",False))
        run.side_effect = subprocess.CalledProcessError(5, "mock")
        with self.assertRaises(safety.Blocked):
            power.shutdown()


class SessionTest(Isolated):
    def setUp(self):
        super().setUp()
        self.clock = 500.
        # Even if the implementation is refactored, no OS process may be started here.
        for name, args in [
                ("power.subprocess.run", {"side_effect": AssertionError("unexpected process execution")}),
                ("power.shutdown", {}), ("safety.check_desktop", {}),
                ("power.exchange", {"return_value": power.REQUEST}),
                ("power.time.monotonic", {"side_effect": lambda:self.clock})]:
            mock = patch(name, **args)
            setattr(self, name.split(".")[-1]+"_mock", mock.start())
            self.addCleanup(mock.stop)
        self.report = MagicMock()
        self.session = power.Session(self.old, self.report)
        self.session.checker.check = MagicMock(return_value={"a": ("unchanged",)})
        self.session.stopped.wait = MagicMock(side_effect=self.tick)
        self.session.armed -= 1
        self.session.completed(time.time())

    def tick(self, seconds):
        self.clock += seconds
        self.session.heartbeat = self.clock
        return self.session.stopped.is_set()

    def assert_blocked(self, reason=None):
        self.session._run()
        self.shutdown_mock.assert_not_called()
        self.assertTrue(self.session.stopped.is_set())
        if reason is not None:
            self.report.assert_called_with(self.session, "end", safety.REASONS[reason])

    def test_valid_path_has_60s_second_review_and_single_dispatch(self):
        self.session._run()
        self.shutdown_mock.assert_called_once_with()
        self.assertEqual(self.clock, 560.)
        frames = self.exchange_mock.call_args_list
        self.assertEqual([c.args[3] for c in frames if c.args[2] == power.COUNTDOWN], list(range(60,0,-1)))
        self.assertEqual(frames[-2].args[2], power.FINAL)
        self.assertEqual(frames[-1].args[2], power.CLOSED)
        self.assertGreaterEqual(self.session.checker.check.call_count, 3)
        self.assertFalse(self.session.cancel())

    def test_no_approved_task_never_contacts_phone(self):
        self.session.until = 0
        self.session.completed(self.session.armed-50)
        self.session.completed(time.time()+30)
        self.session.expires = self.clock+2
        self.assert_blocked(1)
        self.exchange_mock.assert_not_called()

    def test_desktop_guard_before_network(self):
        self.check_desktop_mock.side_effect = safety.Blocked(9)
        self.assert_blocked(9)
        self.exchange_mock.assert_not_called()

    def test_pending_window_can_close_before_task_finishes(self):
        self.check_desktop_mock.side_effect = [safety.Blocked(2,"App A、App B")] + [None]*30
        self.session._run()
        self.assertIn("App A、App B",self.session.warning)
        self.shutdown_mock.assert_called_once_with()

    def test_auto_only_exact_event_and_no_phone(self):
        self.session.target = ("a","round1","unchanged")
        self.session.until = 0
        for args in [(),("a","another"),("b","round1")]:
            self.session.completed(time.time(),*args)
            self.assertFalse(self.session.until)
        self.session.completed(time.time(),"a","round1")
        with patch("safety.last_event",return_value=("task_complete","round1")):
            self.session._run()
        self.shutdown_mock.assert_called_once_with()
        self.exchange_mock.assert_not_called()
        self.assertEqual(self.clock,560.)

    def test_auto_replaced_after_completion(self):
        self.session.target = ("a","round1","unchanged")
        with patch("safety.last_event",return_value=("task_complete","another")):
            self.assert_blocked(7)
        self.exchange_mock.assert_not_called()

    def test_auto_abort_while_waiting(self):
        self.session.target = ("a","round1","unchanged")
        self.session.until = 0
        with patch("safety.last_event",return_value=("turn_aborted","round1")):
            self.assert_blocked(1)

    def test_auto_blocked_on_final_check(self):
        self.session.target = ("a","round1","unchanged")
        def late_window():
            if self.clock >= 560.:
                raise safety.Blocked(9)
        self.check_desktop_mock.side_effect = late_window
        with patch("safety.last_event",return_value=("task_complete","round1")):
            self.assert_blocked(9)

    def test_task_in_progress(self):
        self.session.checker.check.side_effect = safety.Blocked(3)
        self.assert_blocked(3)

    def test_new_task_during_countdown(self):
        self.session.checker.check.side_effect = [{"a":1}, {"a":2}]
        self.assert_blocked(7)

    def test_cancel_on_phone_at_last_poll(self):
        self.exchange_mock.side_effect = lambda d,g,state,*args,**kw: power.CANCEL if state == power.FINAL else power.REQUEST
        self.assert_blocked(1)

    def test_no_confirmation(self):
        self.exchange_mock.side_effect = [power.REQUEST, power.IDLE, power.IDLE]
        self.assert_blocked(6)

    def test_cancel_on_pc(self):
        self.report.side_effect = lambda session,state,text: session.cancel() if state=="countdown" else None
        self.assert_blocked(1)

    def test_phone_disable_disconnect_or_key_change(self):
        self.exchange_mock.side_effect = [power.REQUEST, TimeoutError(), OSError()]
        self.assert_blocked(6)

    def test_pairing_change_invalidates_request(self):
        sld.save(sld.HOME/"phone.json", self.old | dict(code="0"*32))
        self.assert_blocked(6)

    def test_windows_sleep_aborts(self):
        self.session.stopped.wait.side_effect = lambda seconds:self.tick(80)
        self.assert_blocked(10)

    def test_ui_heartbeat_required(self):
        self.session.heartbeat = 0
        self.assert_blocked(10)

    def test_final_window_check_failed(self):
        def check():
            if self.exchange_mock.call_args and self.exchange_mock.call_args.args[2] == power.FINAL:
                raise safety.Blocked(2)
        self.check_desktop_mock.side_effect = check
        self.assert_blocked(2)


class BindingTest(Isolated):
    @patch("sld.connect_phone")
    def test_replayed_or_forged_control_reply_rejected(self, connect):
        socket = connect.return_value.__enter__.return_value
        challenge = b"SLD2SLD4"+b"N"*12
        key = bytes.fromhex(self.old["code"])
        session = b"X"*16
        tag = hmac.digest(key,challenge+b"\x05\x02","sha256")
        body = session+b"A"*16+b"\x00\x00\x00"
        proof = hmac.digest(key,b"power1"+tag+body,"sha256")
        good = b"\x01"+hmac.digest(key,b"power2"+proof+b"\x01","sha256")
        socket.recv.side_effect = [challenge,good, challenge,good, challenge,b"\x02"+good[1:]]
        with patch("power.secrets.token_bytes", side_effect=[b"A"*16,b"B"*16,b"A"*16]):
            self.assertEqual(power.exchange(self.old,session,power.READY),power.REQUEST)
            for _ in range(2):
                with self.assertRaises(safety.Blocked):
                    power.exchange(self.old,session,power.READY)

    def test_android_update_parser_and_power_exchange(self):
        java = Path(os.environ.get("JAVA_HOME") or
                    r"D:\Download\Tool\UnityHub\Editor\6000.3.27f2\Editor\Data\PlaybackEngines\AndroidPlayer\OpenJDK")/"bin"
        if not (java/"javac.exe").is_file():
            self.skipTest("Set JAVA_HOME for the Java integration suite")
        subprocess.run([java/"javac.exe","-encoding","UTF-8","-d",sld.HOME,"android/src/Protocol.java",
                        "android/src/PowerLink.java","android/src/Release.java","android/src/Reception.java",
                        "android/src/RecentHistory.java", "android/test/CompanionChecks.java"],check=True)
        with subprocess.Popen([java/"java.exe","-cp",sld.HOME,"app.sld.local.CompanionChecks"],
                              stdout=subprocess.PIPE, text=True) as phone:
            port = int(phone.stdout.readline())
            device = self.old | {"host":"127.0.0.1"}
            key = bytes.fromhex(device["code"])
            with socket.create_connection((device["host"],port),timeout=3) as sock:
                challenge = sld.read_exact(sock,20)
                command = b"\x05\x02"
                # A valid standard command tag cannot authorize a corrupted power frame.
                sock.sendall(command+hmac.digest(key,challenge+command,"sha256")+bytes(67))
                self.assertEqual(sock.recv(1), b"")
            with patch.object(sld, "PORT", port):
                grant = b"G"*16
                self.assertEqual(power.exchange(device,grant,power.READY),power.IDLE)
                self.assertEqual(power.exchange(device,grant,power.READY),power.REQUEST)
                self.assertEqual(power.exchange(device,grant,power.COUNTDOWN,60),power.REQUEST)
                self.assertEqual(power.exchange(device,grant,power.FINAL),power.CANCEL)
                self.assertEqual(power.exchange(device,grant,power.CLOSED,reason=1),power.IDLE)
                for state in ("online","blocked","online"):
                    self.assertEqual(sld.reception(device),state)
            self.assertEqual(phone.communicate(timeout=5)[0].strip(),"verified")
            self.assertEqual(phone.returncode,0)
