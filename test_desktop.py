"""Tk interaction tests with isolated settings, no LAN, no real shutdown requests."""
import json
import io
import watch
import os
import sys
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch
import unittest

import desktop
from entry_fields import IPv4Entry
import sld
import tray
from test_pairing import Isolated


class ProjectListTest(Isolated):
    def test_import_selects_only_public_metadata_and_age(self):
        now = int(time.time())
        path = sld.HOME / "projects.json"
        data = {"projects": [
            {"id":"x","name":"Alpha","update_time":now, "messages":["example not for storage"]},
            {"id":"y","name":"Beta","updated_at":"2020-07-01T03:12:10Z","roots":["C:/work"]},
            {"id":"z","name":"Beta alias"}]}
        sld.save(path, data)
        projects = sld.import_projects(path)
        self.assertNotIn("example not for storage", json.dumps(projects))
        self.assertEqual(len(projects),3)
        self.assertFalse(sld.matching(projects,"C:/work"))
        self.assertFalse(any(p["enabled"] for p in projects.values()))
        active, old, unknown = sld.project_groups(projects,now)
        self.assertEqual([p["name"] for p in active.values()],["Alpha"])
        self.assertEqual([p["name"] for p in old.values()],["Beta"])
        self.assertEqual([p["name"] for p in unknown.values()],["Beta alias"])
        self.assertFalse(sld.project_groups(projects,now+sld.WEEK+1)[0])
        cfg = dict(projects=projects)
        with patch("sld.discover",return_value=({"a":dict(name="A",roots=["C:/work"])}, "Codex")):
            sld.sync(cfg)
        self.assertEqual(len(cfg["projects"]),4)
        self.assertEqual(sld.matching(cfg["projects"],"C:/work"),{"a"})

    def test_import_rejects_unrecognized_values(self):
        path = sld.HOME / "projects.json"
        for data in ([], "plain", ["A"], [{"id":"b"}], [{"name":"F","updated_at":-1}],
                     [{"name":"F","updated_at":"invalid"}], [{"name":"z"},{"name":"z"}]):
            sld.save(path, data)
            with self.assertRaises(ValueError):
                sld.import_projects(path)

    def test_manual_and_codex_unambiguous_routes(self):
        old = dict(name="Old",roots=["C:/work"],level=4,enabled=True,count=0)
        projects = {"a":old}
        self.assertIn("a",sld.project_groups(projects)[1])
        # A new Stop can precede the recency index.
        self.assertEqual(sld.route({"projects":projects},"C:/work",thread="new"),(4,"Old"))
        self.assertEqual(sld.route({"projects":projects},"C:/work",thread="new",owners={"new":None})[0],0)


class DesktopTest(Isolated):
    def setUp(self):
        super().setUp()
        for key, result in [("watch.run",None), ("sld.find_phones",[])]:
            item = patch(key,return_value=result)
            item.start()
            self.addCleanup(item.stop)
        self.rows = {
            "a":dict(name="Active",roots=["D:/A"],level=0,enabled=True,count=2),
            "b":dict(name="Older",roots=["D:/B"],level=5,enabled=True,count=0)}
        sld.save(sld.SETTINGS,{"projects":self.rows})
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = desktop.App(self.root)

    def test_phone_status_independent_and_stale_result_ignored(self):
        app = self.app
        app.on_watch("active", "")
        app.results.get(timeout=1)()
        for state, word in (("online", "正常"), ("offline","关闭或离线"),
                            ("blocked","通知权限关闭"), ("online","正常")):
            app.on_watch("phone", (self.old,state))
            app.results.get(timeout=1)()
            self.assertIn(word, app.phone_title["text"])
            self.assertIn("Codex 监听中",app.status["text"])
        app.phone_sample(self.new, "offline")
        self.assertIn("正常", app.phone_title["text"])
        app.monitor.refresh.set()
        app.phone_sample(self.old, "offline")
        self.assertIn("正常", app.phone_title["text"])

    def test_health_check_recovery_is_silent(self):
        monitor = watch.PhoneMonitor()
        with patch("sld.publish") as publish, patch("sld.rediscover",return_value=self.new) as recover, \
                patch("sld.reception",side_effect=["offline","online","offline","blocked"]):
            self.assertEqual(monitor.check(self.old),(self.new,"online"))
            self.assertEqual(monitor.check(self.new),(self.new,"offline"))
            self.assertEqual(monitor.check(self.new),(self.new,"blocked"))
            recover.assert_called_once_with(self.old)
            publish.assert_not_called()

    def test_invalid_health_ack_is_never_online(self):
        with patch("sld.socket.create_connection") as conn:
            client = conn.return_value.__enter__.return_value
            client.recv.side_effect = [b"SLD2SLD4"+bytes(12), bytes(33)]
            self.assertEqual(sld.reception(self.old),"offline")
            client.recv.side_effect = [b"SLD2SLD4"+bytes(12), b""]
            with patch("sld.find_phones", return_value=[self.old["host"]]):
                self.assertEqual(sld.reception(self.old),"legacy")

    def test_hook_guide_and_verified_state(self):
        sld.configure(True)
        self.assertFalse(sld.hook_seen())
        self.app.hook_help()
        win = next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
        def texts(widget):
            if isinstance(widget,tk.Label):
                yield widget["text"]
            for child in widget.winfo_children():
                yield from texts(child)
        words = " ".join(texts(win))
        self.assertIn("PowerShell", words)
        self.assertIn(sld.hook_command(), words)
        self.assertIn("/hooks", words)
        from types import SimpleNamespace
        with patch.object(sys,"stdin",SimpleNamespace(buffer=io.BytesIO(b'{"hook_event_name":"Stop"}'))), \
                patch.object(sys,"stdout",io.StringIO()),patch("sld.handle"):
            sld.run_hook()
        self.assertTrue(sld.hook_seen())

    def test_summary_fold_and_preservation(self):
        self.root.update_idletasks()
        app = self.app
        self.assertEqual(set(app.lines),{"a"})
        self.assertEqual(app.rows.winfo_children()[-1],app.fold)
        self.assertIn("活跃  1",app.count["text"])
        self.assertIn("开启  2",app.enabled["text"])
        app.fold.invoke()
        self.assertTrue(app.expanded)
        self.assertEqual(set(app.lines),{"a","b"})
        self.assertIn("1 项已开启",app.fold["text"])
        app.lines["b"].winfo_children()[0].invoke()
        app.fold.invoke()
        app.refresh()
        self.assertFalse(app.expanded)
        self.assertFalse(sld.settings()["projects"]["b"]["enabled"])
        self.assertIn("开启  1",app.enabled["text"])

    def test_bulk_level_help_and_silent_connection(self):
        app = self.app
        app.cfg["projects"]["chatgpt:x"] = dict(name="List",roots=[],level=0,count=0,enabled=False)
        self.assertEqual(app.bulk["text"],"全部关闭")
        app.bulk.invoke()
        self.assertFalse(any(p["enabled"] for p in sld.settings()["projects"].values()))
        self.assertEqual(app.bulk["text"],"全部开启")
        app.bulk.invoke()
        saved = sld.settings()["projects"]
        self.assertTrue(saved["a"]["enabled"] and saved["b"]["enabled"])
        self.assertFalse(saved["chatgpt:x"]["enabled"])
        self.assertEqual(saved["b"]["level"],5)
        app.level_help.show()
        self.assertIn("30 秒"," ".join(w["text"] for w in app.level_help.popup.winfo_children()))
        app.level_help.hide()
        self.assertIsNone(app.level_help.popup)
        self.assertEqual(app.trial["text"],"测试连接")
        with patch.object(app.monitor, "check", return_value=(self.old,"online")), patch("sld.publish") as publish:
            app.trial.invoke()
            app.results.get(timeout=3)()
            publish.assert_not_called()
            self.assertIn("连接正常",app.feedback["text"])

    def test_help_events_and_click_pin(self):
        self.root.deiconify()
        self.root.update()
        help = self.app.level_help
        help.anchor.event_generate("<Enter>")
        self.root.update_idletasks()
        self.assertTrue(help.popup.winfo_ismapped())
        self.assertGreater(help.popup.winfo_width(),100)
        help.anchor.event_generate("<Leave>")
        self.assertIsNone(help.popup)
        help.anchor.event_generate("<Enter>")
        help.anchor.event_generate("<ButtonPress-1>", x=3, y=3)
        help.anchor.event_generate("<ButtonRelease-1>", x=3, y=3)
        help.anchor.event_generate("<Leave>")
        self.assertTrue(help.pinned)
        self.assertIsNotNone(help.popup)
        help.anchor.invoke()
        self.assertIsNone(help.popup)

    def test_settings_and_project_choices(self):
        def contents(widget):
            if isinstance(widget,(tk.Label,tk.Button)):
                yield widget["text"]
            for child in widget.winfo_children():
                yield from contents(child)
        self.app.options()
        dialog = next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
        words = " ".join(contents(dialog))
        self.assertNotIn("自动关机",words)
        self.assertNotIn("ChatGPT",words)
        self.assertIn("授权一次",words)
        dialog.destroy()
        self.app.more_projects()
        dialog = next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
        words = " ".join(contents(dialog))
        self.assertIn("工作文件夹",words)
        self.assertIn("不发送提醒",words)

    def test_addresses_reflect_connected_or_last_known(self):
        with patch("watch.local_address",return_value="192.168.1.123"):
            self.app.device_status("online")
            self.assertIn(self.old["host"],self.app.device["text"])
            self.assertIn("192.168.1.123",self.app.local_address["text"])
            self.app.device_status("offline")
            self.assertIn("上次",self.app.device["text"])
            self.assertIn("192.168.1.123",self.app.local_address["text"])

    def test_segment_and_reachability_are_independent(self):
        with patch("watch.local_address",return_value="192.168.1.123"), \
                patch("watch.interface_mask",return_value="255.255.255.0"):
            with patch("sld.phone",return_value=self.old | {"host":"192.168.1.65"}):
                self.app.device_status("offline")
                self.assertIn("同网段",self.app.network["text"])
                self.assertIn("离线",self.app.phone_title["text"])
            with patch("sld.phone",return_value=self.old | {"host":"192.168.2.65"}):
                self.app.device_status("online")
                self.assertIn("跨网段",self.app.network["text"])
                self.assertIn("正常",self.app.phone_title["text"])
            self.app.pair()
            self.app.results.get(timeout=3)()
            win = next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
            win.address.insert(0,"192.168.2.65")
            self.assertIn("跨网段",win.subnet_hint["text"])
            win.address.insert(0,"192.168.1.65")
            self.assertIn("同网段",win.subnet_hint["text"])

    def test_network_uses_mask_not_three_octets(self):
        with patch("watch.interface_mask",return_value="255.255.254.0"):
            self.assertTrue(watch.subnet("192.168.1.3","192.168.0.9"))
        with patch("watch.interface_mask",return_value="255.255.255.128"):
            self.assertFalse(watch.subnet("192.168.1.150","192.168.1.9"))
        with patch("watch.interface_mask",return_value=None):
            self.assertIsNone(watch.subnet("192.168.1.150","192.168.1.9"))

    def test_timeout_and_replacement(self):
        msg = self.app.flash
        msg.show("stale failed connection",desktop.WARN,5)
        old_timer = msg.timer
        msg.show("verified",desktop.OK,100)
        self.assertNotIn(old_timer,self.root.tk.call("after","info"))
        self.root.after(15, self.root.quit)
        self.root.mainloop()
        self.assertEqual(self.app.feedback["text"],"verified")
        self.root.after(155, self.root.quit)
        self.root.mainloop()
        self.assertEqual(self.app.feedback["text"],"")
        self.assertFalse(self.app.feedback.winfo_manager())
        self.assertIsNone(msg.timer)

    def test_error_cleared_on_repair_and_no_stale_legacy_warning(self):
        app = self.app
        with patch.object(self.root,"bell"),patch("sld.publish",side_effect=ConnectionRefusedError):
            app.test(2, sld.SETTINGS)
            app.results.get(timeout=3)()
        self.assertIn("开启接收",app.feedback["text"])
        self.assertNotIn("0.2",app.feedback["text"])
        app.pair()
        app.results.get(timeout=3)()
        self.assertEqual(app.feedback["text"],"")
        win = next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
        win.address.insert(0, self.new["host"])
        with patch("sld.publish"):
            next(w for w in win.winfo_children() if isinstance(w,tk.Button) and "更新地址" in w["text"]).invoke()
            app.results.get(timeout=3)()
        self.assertIn("配对成功",app.feedback["text"])
        self.assertIn(self.new["host"],app.device["text"])

    def test_octets_arrows_paste_and_selection(self):
        notes = []
        entry = IPv4Entry(self.root, notes.append)
        self.assertEqual(len(entry.parts),4)
        self.assertEqual([w["text"] for w in entry.dots],["."]*3)
        entry.set_hint("192.168.1.31")
        def key(value):
            entry._key(SimpleNamespace(state=0, keysym=value, char=value if len(value)==1 else ""))
        key("Right")
        key("Right")
        self.assertEqual(entry.index,2)
        self.assertTrue(entry.parts[2].selection_present())
        key("5")
        key("Right")
        key("2")
        key("5")
        key("6")
        self.assertIn("255", notes[-1])
        self.assertEqual(entry.get(),"192.168.5.25")
        key("Left")
        self.assertEqual(entry.index,2)
        key("0")
        self.assertEqual(entry.get(),"192.168.0.25")
        entry.set_hint("10.1.2.3")
        self.assertEqual(entry.get(),"192.168.0.25")
        with patch.object(entry,"clipboard_get",return_value=" １０。０。０。８\n"):
            entry._paste(None)
        self.assertEqual(entry.get(),"10.0.0.8")
        entry.insert(0,"10.256.1.4")
        self.assertEqual(entry.get(),"10.0.0.8")
        self.assertIn("255",notes[-1])

    def test_tray_failure_keeps_window_reachable(self):
        with patch("tray.Tray", side_effect=OSError()):
            self.app.minimize()
        self.assertFalse(self.app.hidden)
        self.assertNotEqual(self.root.state(),"withdrawn")
        self.assertIn("托盘不可用", self.app.feedback["text"])

    def test_close_confirm_and_stop_are_distinct(self):
        app = self.app
        app.confirm_close()
        win = app.close_box
        buttons={w["text"]:w for frame in win.winfo_children() for w in frame.winfo_children()
                 if isinstance(w,tk.Button)}
        self.assertEqual(set(buttons),{"取消","退出程序","最小化到托盘"})
        with patch.object(app, "minimize") as minimized:
            buttons["最小化到托盘"].invoke()
            minimized.assert_called_once_with()
        self.assertFalse(app.stop.is_set())

    def test_no_grant_without_checkbox_or_by_default(self):
        self.assertIsNone(self.app.power)
        with patch("power.Session") as session:
            self.app.authorize()
            win = next(w for w in self.root.winfo_children() if isinstance(w,tk.Toplevel))
            go = next(w for frame in win.winfo_children() for w in frame.winfo_children()
                      if isinstance(w,tk.Button) and "本次允许" in w["text"])
            self.assertEqual(go["state"],"disabled")
            go.invoke()
            session.assert_not_called()
            next(w for w in win.winfo_children() if isinstance(w, tk.Checkbutton)).invoke()
            go.invoke()
            self.assertTrue(session.return_value.start.called)
            self.app.revoke()
            self.assertTrue(session.return_value.cancel.called)
            self.assertIsNone(self.app.power)
            self.assertNotIn("power",sld.settings())

    @unittest.skipUnless(sys.platform=="win32" and os.getenv("SLD_TRAY_TEST")=="1",
                         "Set SLD_TRAY_TEST=1 to exercise a real disposable Windows tray icon")
    def test_native_tray_minimize_restore_and_restart(self):
        app = self.app
        self.root.deiconify()
        self.root.update()
        self.root.iconify()
        self.root.update()
        self.assertEqual(self.root.state(),"iconic")
        self.assertFalse(app.hidden)
        self.assertIsNone(app.tray)
        self.root.deiconify()
        self.root.update()
        app.confirm_close()
        next(w for frame in app.close_box.winfo_children() for w in frame.winfo_children()
             if isinstance(w,tk.Button) and w["text"]=="最小化到托盘").invoke()
        self.root.update()
        self.assertTrue(app.hidden)
        self.assertTrue(app.tray.visible)
        self.assertEqual(self.root.state(),"withdrawn")
        icon = app.tray
        tray.notify(2,tray.c.byref(icon.data))
        self.assertTrue(tray.post(icon.data.wnd, tray.taskbar, 0, 0))
        self.root.update()
        self.assertTrue(icon.visible)
        # Exercise the native callback inside mainloop, not a Python call to _message.
        def click():
            self.assertTrue(tray.post(icon.data.wnd,icon.CALLBACK,1,0x202))
        self.root.after(20, click)
        self.root.after(500, self.root.quit)
        self.root.mainloop()
        self.assertFalse(app.hidden)
        self.assertFalse(icon.visible)
        self.assertEqual(self.root.state(),"normal")
        self.assertFalse(app.stop.is_set())
        for _ in range(3):
            app.minimize()
            self.assertTrue(icon.visible)
            self.root.after(10, click)
            self.root.after(300, self.root.quit)
            self.root.mainloop()
            self.assertTrue(self.root.winfo_viewable())
            self.assertFalse(icon.visible)
