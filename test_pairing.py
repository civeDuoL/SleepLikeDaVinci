"""No LAN traffic or real settings. Exercise the actual Tk widgets and recovery paths."""
import gc
import hmac
import socket
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

import desktop
import pairing
import sld
from entry_fields import format_ip, format_code


class Isolated(unittest.TestCase):
    def setUp(self):
        # Finalize any prior Tk interpreter on its owning thread, before
        # starting mock workers that can otherwise trigger cyclic collection.
        gc.collect()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        paths = patch.multiple(sld, HOME=home, CODEX=home, SCRIPT=home/"sld.py",
                               SETTINGS=home/"settings.json", HOOKS=home/"hooks.json")
        paths.start()
        self.addCleanup(paths.stop)
        self.old = sld.pairing("192.168.1.2", "1234abcd"*4)
        self.new = dict(self.old, host="192.168.1.31")
        sld.save(home/"phone.json", self.old)


class RecoveryTest(Isolated):
    @patch("sld.publish")
    @patch("sld.find_phones")
    def test_new_address_requires_original_code_and_tcp_ack(self, find, send):
        for choices in ([], ["192.168.1.5", "192.168.1.6"]):
            find.return_value = choices
            self.assertIsNone(sld.rediscover(self.old))
            self.assertEqual(sld.phone(), self.old)
        send.assert_not_called()
        find.return_value = [self.new["host"]]
        send.side_effect = ConnectionError("No authentication")
        self.assertIsNone(sld.rediscover(self.old))
        self.assertEqual(sld.phone(), self.old)
        send.side_effect = None
        self.assertEqual(sld.rediscover(self.old), self.new)
        find.assert_called_with(self.old["code"])
        send.assert_called_with(self.new, 2, 0)
        self.assertEqual(sld.phone(), self.new)

    @patch("sld.publish")
    @patch("sld.find_phones")
    def test_do_not_overwrite_another_pairing(self, find, send):
        find.return_value = [self.new["host"]]
        different = dict(self.old, code="f"*32)
        send.side_effect = lambda *_: sld.save(sld.HOME/"phone.json", different)
        self.assertIsNone(sld.rediscover(self.old))
        self.assertEqual(sld.phone(), different)

    @patch("sld.rediscover")
    @patch("sld.socket.create_connection")
    def test_address_recovery_only_before_delivery(self, connect, recover):
        recover.return_value = self.new
        conn = MagicMock()
        connect.side_effect = [TimeoutError(), conn]
        self.assertIs(sld.connect_phone(self.old, recover=True), conn)
        self.assertEqual([call.args[0][0] for call in connect.call_args_list],
                         [self.old["host"], self.new["host"]])
        recover.reset_mock()
        connect.side_effect = [TimeoutError()]
        with self.assertRaises(TimeoutError):
            sld.publish(self.new, 2, 0)
        recover.assert_not_called()
        connect.side_effect = [conn]
        conn.__enter__.return_value.recv.side_effect = [b"SLD2SLD4"+bytes(12), b""]
        with self.assertRaises(ConnectionError):
            sld.publish(self.old, 5, 1)
        conn.__enter__.return_value.sendall.assert_called_once()
        recover.assert_not_called()

    @patch("sld.socket.socket")
    @patch("sld.secrets.token_bytes", return_value=bytes(16))
    def test_udp_needs_matching_key_nonce_and_source(self, random, sock):
        udp = sock.return_value.__enter__.return_value
        peer = self.new["host"]
        port = sld.DISCOVERY_PORT
        data = b"SLD6R" + bytes(16) + socket.inet_aton(peer)
        tag = hmac.digest(bytes.fromhex(self.old["code"]), data, "sha256")
        fresh = data + tag
        udp.recvfrom.side_effect = [(data, (peer, port)), (data+bytes(32), (peer, port)),
                                    (fresh, ("192.168.1.1",port)), (fresh,(peer,port+1)),
                                    (b"SLD6P"+data[5:],(peer,port)),
                                    (data[:5]+b"1"+fresh[6:], (peer,port)),
                                    TimeoutError(), TimeoutError()]
        self.assertEqual(sld.find_phones(self.old["code"]), [])
        udp.recvfrom.side_effect = [(fresh, (peer, port)), TimeoutError()]
        self.assertEqual(sld.find_phones(self.old["code"]), [peer])
        self.assertNotIn(bytes.fromhex(self.old["code"]), udp.sendto.call_args.args[0])

    @patch("pairing.time.sleep")
    @patch("pairing.socket.create_connection")
    def test_port_errors_are_distinct(self, connect, delay):
        connect.side_effect = TimeoutError()
        with self.assertRaisesRegex(ConnectionError, "连不上"):
            pairing.request(self.old["host"], self.fail)
        connect.side_effect = ConnectionRefusedError()
        with self.assertRaisesRegex(ConnectionError, "未开启"):
            pairing.request(self.old["host"], self.fail)
        self.assertEqual(delay.call_count, 3)


class FormatTest(unittest.TestCase):
    def test_numeric_and_explicit_ipv4(self):
        for raw, expected in [
                ("192", "192."), ("192168", "192.168."), ("10", "10."),
                ("1921680101", "192.168.0.101"), ("10 0 0 1", "10.0.0.1"),
                ("1921681 21", "192.168.1.21"), ("17216", "172.16."),
                ("192.168.100.20", "192.168.100.20"), ("192。168．1.5", "192.168.1.5"),
                ("172.31.255.254", "172.31.255.254"), ("10.11.12.13", "10.11.12.13")]:
            with self.subTest(raw=raw):
                self.assertEqual(format_ip(raw), expected)
        for raw in ["localhost", "192.168.1.256", "10.1.2.3.4", "192.168.0.3:47861"]:
            with self.assertRaises(ValueError):
                format_ip(raw)

    def test_code(self):
        self.assertEqual(format_code("abcd-EF 01\nＦＡ"), "ABCD EF01 FA")
        self.assertEqual(format_code("aa55"*8), " ".join(["AA55"]*8))
        for raw in ["a"*33, "c4g1", "*abc*", "ß"]:
            with self.assertRaises(ValueError):
                format_code(raw)


class DialogTest(Isolated):
    def setUp(self):
        super().setUp()
        watcher = patch("watch.run",return_value=None)
        watcher.start()
        self.addCleanup(watcher.stop)
        finder = patch("sld.find_phones", return_value=[])
        self.search = finder.start()
        self.addCleanup(finder.stop)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = desktop.App(self.root)

    def open(self):
        self.app.pair()
        self.dialog = next(x for x in self.root.winfo_children() if isinstance(x, tk.Toplevel))
        self.address, self.code = self.dialog.address, self.dialog.code
        self.buttons = {w.cget("text"): w for w in self.dialog.winfo_children() if isinstance(w, tk.Button)}
        return self.app.results.get(timeout=3)

    def type(self, entry, text):
        for ch in text:
            entry._key(SimpleNamespace(keysym=ch, char=ch, state=0))

    def backspace(self, entry):
        entry._key(SimpleNamespace(keysym="BackSpace", char="", state=0))

    def test_edit_and_paste(self):
        self.open()()
        self.type(self.address, "192.168.1.31")
        self.assertEqual(self.address.get(), self.new["host"])
        self.address.delete(0, "end")
        self.type(self.address, "1921680")
        self.assertEqual(self.address.get(), "192.168.0.")
        self.backspace(self.address)
        self.assertEqual(self.address.get(), "192.168.")
        self.type(self.address, "1 31")
        self.assertEqual(self.address.get(), self.new["host"])
        self.type(self.code, "1234abcd")
        self.assertEqual(self.code.get(), "1234 ABCD")
        self.code.icursor(5)
        self.backspace(self.code)
        self.assertEqual(self.code.get(), "123A BCD")
        self.type(self.code, "4")
        self.assertEqual(self.code.get(), "1234 ABCD")
        self.code.selection_range(0, "end")
        with patch.object(self.code, "clipboard_get", return_value="1234-abcd\n"*4):
            self.code._paste(None)
        self.assertEqual(self.code.get(), " ".join(["1234 ABCD"]*4))
        self.type(self.code, "f")
        self.assertEqual(sld.pairing(self.address.get(), self.code.get()), self.new)

    def test_search_never_substitutes_old_host_or_draft(self):
        self.open()()
        self.assertEqual(self.address.get(), "")
        self.dialog.destroy()
        self.search.return_value = [self.new["host"]]
        apply = self.open()
        self.type(self.address, "10.0.0.9")
        apply()
        self.assertEqual(self.address.get(), "10.0.0.9")
        self.dialog.destroy()
        self.open()()
        self.assertEqual(self.address.get(), self.new["host"])
        self.assertEqual(sld.phone(), self.old)
        self.dialog.destroy()
        self.search.return_value = [self.new["host"], "192.168.1.19"]
        self.open()()
        self.assertEqual(self.address.get(), "")

    @patch("sld.publish")
    def test_failed_new_address_keeps_previous_config(self, send):
        self.open()()
        self.type(self.address, self.new["host"])
        send.side_effect = ConnectionRefusedError()
        self.buttons["保留原配对，仅更新地址"].invoke()
        self.app.results.get(timeout=3)()
        self.assertEqual(sld.phone(), self.old)
        self.assertTrue(self.dialog.winfo_exists())
        send.side_effect = None
        self.buttons["保留原配对，仅更新地址"].invoke()
        self.app.results.get(timeout=3)()
        self.assertFalse(self.dialog.winfo_exists())
        self.assertEqual(sld.phone(), self.new)
        self.assertIn(self.new["host"], self.app.device.cget("text"))

    @patch("sld.publish")
    @patch("pairing.request")
    def test_fresh_pair_shows_code_before_saving(self, request, send):
        (sld.HOME/"phone.json").unlink()
        self.search.return_value = [self.new["host"]]
        self.open()()
        def pairing_flow(host, show):
            self.assertEqual(host, self.new["host"])
            show("1234ABCD")
            return self.new
        request.side_effect = pairing_flow
        self.buttons["发起快速配对"].invoke()
        self.app.results.get(timeout=3)()
        self.assertTrue(any("1234  ABCD" in w.cget("text") for w in self.dialog.winfo_children()
                            if isinstance(w, tk.Label)))
        self.assertIsNone(sld.phone())
        self.app.results.get(timeout=3)()
        self.assertEqual(sld.phone(), self.new)
        send.assert_called_once_with(self.new, 2, 0)
