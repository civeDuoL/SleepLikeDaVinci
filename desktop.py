"""SLD desktop. Pairing, local listener, project rules and optional one-time shutdown."""
import ctypes
import queue
import sys
import struct
import ssl
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import pairing
import power
import safety
import sld
import tray
import watch
from entry_fields import IPv4Entry, PairEntry

INK, MUTED, BLUE, BG = "#192849", "#566780", "#3255c8", "#eff3f9"
SOFT, OK, WARN = "#eaf0ff", "#116747", "#ad362b"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"],
                    font=(FONT, size, "bold" if bold else "normal"), **kw)


def button(parent, text, action, primary=False):
    return tk.Button(parent, text=text, command=action, font=(FONT, 10),
                     bg=BLUE if primary else SOFT, fg="white" if primary else BLUE,
                     activebackground="#cedbff", activeforeground=INK, cursor="hand2",
                     relief="flat", bd=0, padx=12, pady=5)


def icon_frame(root, path, size):
    """Pick a native PNG frame from the same ICO used by Explorer and the tray."""
    data = path.read_bytes()
    count = int.from_bytes(data[4:6], "little")
    frames = [struct.unpack_from("<B7xII", data, 6+i*16) for i in range(count)]
    _, n, offset = min(frames, key=lambda f: abs((f[0] or 256)-size))
    return tk.PhotoImage(master=root, data=data[offset:offset+n], format="png")


class LevelHelp:
    def __init__(self, parent):
        self.root = parent.winfo_toplevel()
        self.anchor = button(parent, "?", self.toggle, True)
        self.anchor.config(font=("Segoe UI",10,"bold"), width=2, padx=1, pady=0, takefocus=True)
        self.anchor.pack(side="left", padx=(6,0))
        self.popup = None
        self.pinned = False
        self.anchor.bind("<Enter>", self.show)
        self.anchor.bind("<Leave>", self.leave)
        self.anchor.bind("<Return>", lambda e: self.toggle())
        self.root.bind("<Escape>", self.hide, add="+")
        self.root.bind("<Unmap>", lambda e: self.hide() if e.widget is self.root else None, add="+")
        self.root.bind("<ButtonPress-1>", self.outside, add="+")

    def outside(self, event):
        if event.widget is not self.anchor:
            self.hide()

    def leave(self, event):
        if not self.pinned:
            self.hide()

    def toggle(self):
        if self.pinned:
            self.hide()
        else:
            self.pinned = True
            self.show()

    def show(self, event=None):
        if self.popup:
            return
        # Place inside the main window so Windows cannot hide a tooltip behind it.
        win = self.popup = tk.Frame(self.root, bg=INK, padx=14, pady=10)
        for i, (name, detail) in enumerate((
                ("自动", "近 7 天对话数决定强度"),
                ("", "0–2 普通，3–7 高，8 起紧急"),
                ("静默", "仅在通知栏显示"),
                ("普通", "系统通知音和提示"),
                ("高", "高优先级通知并振动"),
                ("紧急", "振动并播放闹钟铃声，最长 30 秒"))):
            label(win,name,9,"#bbd9ff",True).grid(row=i,column=0,sticky="w",padx=(0,9))
            label(win,detail,9,"white").grid(row=i,column=1,sticky="w",pady=1)
        win.update_idletasks()
        x = self.anchor.winfo_rootx()-self.root.winfo_rootx()
        y = self.anchor.winfo_rooty()-self.root.winfo_rooty()+self.anchor.winfo_height()+4
        x = max(0,min(x-win.winfo_reqwidth()//2,self.root.winfo_width()-win.winfo_reqwidth()-8))
        y = max(0,min(y,self.root.winfo_height()-win.winfo_reqheight()-8))
        win.place(x=x,y=y)
        win.lift()

    def hide(self, event=None):
        self.pinned = False
        if self.popup:
            self.popup.destroy()
            self.popup = None


class Message:
    """One replaceable message, with one timer owned by its displaying widget."""
    def __init__(self, widget, *, overlay=False):
        self.widget, self.overlay, self.timer = widget, overlay, None
        widget.bind("<Destroy>", self.cancel, add="+")

    def cancel(self, event=None):
        if self.timer is not None:
            self.widget.after_cancel(self.timer)
            self.timer = None

    def show(self, text="", color=OK, delay=4000, size=10, bold=False):
        self.cancel()
        self.widget.config(text=text, fg=color, font=(FONT, size, "bold" if bold else "normal"))
        if self.overlay:
            if text:
                self.widget.place(relx=.5, rely=1, y=-22, anchor="s")
                self.widget.lift()
            else:
                self.widget.place_forget()
        if text and delay:
            self.timer = self.widget.after(delay, self.show)


class App:
    def __init__(self, root):
        self.root = root
        root.title("Sleep Like DaVinci   /   " + sld.VERSION)
        self.icon = sld.Path(__file__).parent / "sld.ico"
        if self.icon.is_file():
            root.iconbitmap(str(self.icon))
        root.configure(bg=BG)
        root.option_add("*Font", (FONT, 10))
        root.report_callback_exception = lambda typ, exc, tb: messagebox.showerror(
            "SLD", str(exc), parent=root)
        self.cfg = sld.settings()
        self.results = queue.SimpleQueue()
        self.busy = self.expanded = self.hidden = False
        self.tray = self.power = self.close_box = None
        self.listener = "连接 Codex 中"
        self.stop = threading.Event()
        self.monitor = watch.PhoneMonitor()

        head = tk.Frame(root, bg=INK, padx=20, pady=13)
        head.pack(fill="x")
        settings = button(head, "设置", self.options)
        settings.configure(bg="#2b4067", fg="white")
        settings.pack(side="right")
        self.status = label(head, self.listener, 11, "#d1dcf6", True, padx=10, pady=5)
        self.status.config(bg="#293d61")
        self.status.pack(side="right", padx=14)
        if self.icon.is_file():
            self.brand = icon_frame(root, self.icon, round(36*root.winfo_fpixels("1i")/96))
            tk.Label(head, image=self.brand, bg=INK, bd=0).pack(side="left",padx=(0,10))
        label(head, "Sleep Like DaVinci", 16, "white", True).pack(side="left")

        self.power_bar = tk.Frame(root, bg="#fff0d9", padx=18, pady=6)
        self.power_status = label(self.power_bar, "", 10, "#894208", True)
        self.power_status.config(width=1, anchor="w")
        self.cancel_button = button(self.power_bar, "撤销授权", self.revoke)
        self.cancel_button.pack(side="right")
        self.check_button = button(self.power_bar, "检查窗口", self.check_windows)
        self.check_button.pack(side="right", padx=6)
        self.power_status.pack(side="left", fill="x", expand=True)
        self.phone = tk.Frame(root, bg="white", padx=16, pady=12)
        self.phone.pack(fill="x", padx=18, pady=(16, 0))
        self.trial = button(self.phone, "测试连接", lambda: self.test(0), True)
        self.trial.pack(side="right")
        self.upgrade = button(self.phone, "更新手机端", self.update_phone)
        self.upgrade.pack(side="right", padx=8)
        self.pair_button = button(self.phone, "配对手机", self.pair)
        self.pair_button.pack(side="right")
        indicators = tk.Frame(self.phone,bg="white")
        indicators.pack(anchor="w",pady=(0,4))
        self.phone_title = label(indicators, "", 11, MUTED, True, padx=8, pady=3)
        self.phone_title.pack(side="left")
        self.network = label(indicators,"",10,MUTED,True,padx=6,pady=3,cursor="hand2")
        self.network.pack(side="left",padx=(6,0))
        self.network.bind("<Button-1>",lambda e: self.network_details())
        self.device = label(self.phone, "", 13, INK, True, padx=0)
        self.device.pack(anchor="w")
        self.local_address = label(self.phone, "", 10, MUTED, padx=0)
        self.local_address.pack(anchor="w")
        self.device_status()

        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=18, pady=(16, 10))
        label(bar, "项目提醒", 12, INK, True).pack(side="left", padx=(0, 16))
        self.count = label(bar, "", 9, MUTED)
        self.count.pack(side="left")
        tk.Frame(bar, bg="#c9d3e2", width=1, height=16).pack(side="left", padx=10)
        self.enabled = label(bar, "", 9, BLUE, True)
        self.enabled.pack(side="left")
        button(bar, "刷新", lambda: self.refresh(True)).pack(side="right")
        button(bar, "补充项目…", self.more_projects).pack(side="right", padx=8)

        table = tk.Frame(root, bg="white")
        table.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        self.scroll = tk.Canvas(table, bg="white", bd=0, highlightthickness=0, yscrollincrement=24)
        sb = ttk.Scrollbar(table, command=self.scroll.yview)
        sb.pack(side="right", fill="y")
        self.scroll.configure(yscrollcommand=sb.set)
        self.heading = tk.Frame(table, bg="#e1e8f5", padx=14, pady=6)
        self.heading.pack(fill="x")
        self.columns(self.heading)
        for i, title in enumerate(("项目名称", "近 7 天对话")):
            label(self.heading, title, 9, MUTED).grid(row=0, column=i, sticky="w" if not i else "")
        strength = tk.Frame(self.heading,bg=self.heading["bg"])
        strength.grid(row=0,column=2)
        label(strength,"提醒强度",9,MUTED).pack(side="left")
        self.level_help = LevelHelp(strength)
        bulk = tk.Frame(self.heading,bg=self.heading["bg"])
        bulk.grid(row=0,column=3)
        label(bulk,"通知",9,MUTED).pack(side="left")
        self.bulk = button(bulk,"全部开启",self.toggle_all)
        self.bulk.config(font=(FONT,9),padx=5,pady=2,bg="white")
        self.bulk.pack(side="left",padx=(5,0))
        self.scroll.pack(fill="both", expand=True)
        self.rows = tk.Frame(self.scroll, bg="white")
        win = self.scroll.create_window(0, 0, window=self.rows, anchor="nw")
        self.rows.bind("<Configure>", lambda e: self.scroll.configure(scrollregion=self.scroll.bbox("all")))
        self.scroll.bind("<Configure>", lambda e: self.scroll.itemconfigure(win, width=e.width))
        root.bind("<MouseWheel>", lambda e: self.scroll.yview_scroll(-int(e.delta/120)*3, "units"))
        self.feedback = label(root, "", wraplength=545, padx=16, pady=9,
                              relief="solid", bd=1, cursor="hand2")
        self.feedback.configure(bg="white")
        self.flash = Message(self.feedback, overlay=True)
        self.feedback.bind("<Button-1>", lambda e: self.flash.show())
        self.refresh()
        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        scale = root.winfo_fpixels("1i") / 96
        minwidth = max(int(560*scale), head.winfo_reqwidth()+20, bar.winfo_reqwidth()+52,
                       self.phone.winfo_reqwidth()+66)
        root.minsize(min(minwidth, sw-24), min(int(396*scale), sh-90))
        root.geometry(f"{min(max(int(688*scale),minwidth),sw-32)}x{min(int(730*scale),sh-100)}")
        root.protocol("WM_DELETE_WINDOW", self.confirm_close)
        root.bind("<Destroy>", self.close, add="+")
        self.periodic_timer = root.after(60000, self.periodic)
        threading.Thread(target=watch.run, args=(self.stop, self.on_watch, self.monitor), daemon=True).start()
        self.poll()

    def columns(self, frame):
        scale = self.root.winfo_fpixels("1i") / 96
        frame.columnconfigure(0, weight=1)
        for i, width in enumerate((100, 132, 120), start=1):
            frame.columnconfigure(i, minsize=round(width*scale))

    def close(self, event):
        if event.widget is self.root:
            self.stop.set()
            self.monitor.refresh.set()
            if self.power:
                self.power.cancel()
            if self.tray:
                self.tray.close()
            self.root.after_cancel(self.poll_timer)
            self.root.after_cancel(self.periodic_timer)

    def minimize(self):
        """Hide in the tray only after an explicit choice in the close dialog."""
        try:
            if self.tray is None:
                self.tray = tray.Tray(self.results.put, self.icon, self.restore, self.confirm_close)
            if not self.tray.show():
                raise OSError()
            self.hidden = self.monitor.hidden = True
            self.root.withdraw()
        except OSError:
            self.restore()
            self.flash.show("托盘不可用，已保留主窗口。", WARN, 6500)

    def restore(self):
        self.hidden = self.monitor.hidden = False
        self.device_status()
        self.monitor.refresh.set()
        self.root.deiconify()
        self.root.lift()
        if self.tray:
            self.tray.hide()
        self.root.focus_force()

    def dialog(self, title):
        win = tk.Toplevel(self.root, bg="white", padx=22, pady=18)
        win.title(title)
        win.transient(self.root)
        if self.icon.is_file():
            win.iconbitmap(str(self.icon))
        win.grab_set()
        win.focus_set()
        win.bind("<Escape>", lambda e: win.destroy())
        return win

    def center(self, win):
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width()-win.winfo_reqwidth())//2
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height()-win.winfo_reqheight())//2)
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def confirm_close(self):
        if self.hidden or self.root.state() == "iconic":
            self.restore()
        if self.root.grab_current() and self.root.grab_current() is not self.close_box:
            self.root.grab_current().winfo_toplevel().lift()
            return
        if self.close_box and self.close_box.winfo_exists():
            self.close_box.lift()
            return
        win = self.close_box = self.dialog("关闭 Sleep Like DaVinci")
        label(win, "是否继续接收任务提醒？", 13, INK, True).pack(anchor="w")
        try:
            independent = sld.installed()
        except (ValueError, OSError, AttributeError):
            independent = False
        text = ("退出后仅已获 Codex 信任的独立提醒可用。" if independent
                else "放入托盘可继续监听，退出程序将停止监听。")
        if self.power:
            text += "\n退出程序会撤销本次关机授权。"
        label(win, text, 10, MUTED, justify="left").pack(anchor="w", pady=(8, 16))
        actions = tk.Frame(win, bg="white")
        actions.pack(fill="x")
        def hide():
            win.destroy()
            self.minimize()
        button(actions, "取消", win.destroy).pack(side="left")
        button(actions, "最小化到托盘", hide, True).pack(side="right")
        button(actions, "退出程序", self.root.destroy).pack(side="right", padx=8)
        self.center(win)

    def options(self):
        win = self.dialog("设置")
        def section(title, detail):
            row = tk.Frame(win,bg="white")
            row.pack(fill="x")
            label(row,title,12,INK,True,padx=0).pack(anchor="w")
            label(row,detail,10,MUTED,padx=0,justify="left").pack(anchor="w",pady=(4,11))
            controls = tk.Frame(row,bg="white")
            controls.pack(fill="x")
            return controls

        def separate():
            tk.Frame(win,bg="#dfe6f0",height=1).pack(fill="x",pady=16)

        modes = section("手机请求关机",
                        "单次授权最长 8 小时。收到提醒后，需在手机上确认。\n只检查本机 Codex 任务。请自行保存文档并核对其他工作。")
        if self.power:
            button(modes,"撤销本次授权",lambda: (win.destroy(),self.revoke())).pack(side="left")
        else:
            button(modes,"授权一次…",lambda: (win.destroy(),self.authorize()),True).pack(side="left")
        button(modes,"检查窗口",lambda: self.check_windows(win)).pack(side="left",padx=8)
        separate()
        hook = section("退出程序后仍提醒",
                       "最小化到任务栏或托盘时，提醒会继续工作。\n只有在完全退出后仍要接收提醒，才需要配置 Codex。")
        try:
            active = sld.installed()
            update = active and sld.needs_update()
            seen = active and not update and sld.hook_seen()
            state = ("未启用" if not active else "需更新" if update else
                     "已收到调用" if seen else "已写入 · 待验证")
            label(hook, state, 9, OK if seen else WARN if active else MUTED).pack(side="left")
            if active:
                button(hook, "查看步骤", lambda: (win.destroy(), self.hook_help())).pack(side="left", padx=6)
            def toggle(enable):
                sld.configure(enable)
                win.destroy()
                if enable:
                    self.hook_help()
                else:
                    self.flash.show("已停用退出后提醒，请重启 Codex。")
            button(hook, "停用" if active else "启用", lambda: toggle(not active)).pack(side="right")
            if update:
                button(hook, "更新配置", lambda: toggle(True)).pack(side="right", padx=6)
        except (OSError, ValueError, AttributeError):
            label(hook, "Codex 配置暂不可读", 10, WARN).pack(anchor="w")
        separate()
        bottom = section("测试手机铃声","使用手机闹钟音量，最多响 30 秒。可在手机上停止。")
        button(bottom,"测试响铃",lambda: (win.destroy(),self.test(5))).pack(side="left")
        def last_delivery():
            try:
                detail = (sld.HOME/"last.txt").read_text(encoding="utf8")
            except (OSError, UnicodeError):
                detail = "尚无发送记录。"
            messagebox.showinfo("最近一次任务提醒", detail, parent=win)
        button(bottom,"上次投递",last_delivery).pack(side="left",padx=8)
        button(bottom,"完成",win.destroy,True).pack(side="right")
        self.center(win)

    def hook_help(self):
        win = self.dialog("完全退出后的提醒")
        width = round(456*self.root.winfo_fpixels("1i")/96)
        label(win, "确认 Codex 可以调用 SLD", 13, INK, True).pack(anchor="w")
        label(win, "只需托盘监听？直接关闭此窗口即可。", 10, BLUE).pack(anchor="w", pady=(3,10))
        def step(number, title, body):
            row = tk.Frame(win,bg="white")
            row.pack(fill="x", pady=(3,9))
            marker = label(row, str(number),10,BLUE,True,width=2)
            marker.config(bg=SOFT)
            marker.grid(row=0,column=0,sticky="nw",padx=(0,9))
            label(row,title,10,INK,True).grid(row=0,column=1,sticky="w")
            # A separate number column keeps wrapped lines aligned at all DPI settings.
            label(row,body,9,MUTED,justify="left",wraplength=width).grid(row=1,column=1,sticky="w")
        step(1,"启动 Codex","在开始菜单打开 PowerShell，输入 codex 并回车。\n若找不到命令，可以继续使用托盘模式。")
        step(2,"查找 SLD","在 Codex 输入框内输入 /hooks，按回车。\n展开 Stop，找到用户配置中的 SLD 命令。")
        step(3,"核对本机命令","路径由当前 Windows 用户目录生成。\n仅在整条命令一致时选择信任（Trust）。")
        command = label(win,sld.hook_command() or "没有找到对应配置。",10,INK,
                        wraplength=width,justify="left",anchor="w",padx=10,pady=8)
        command.config(bg=BG,font=("Consolas",10))
        command.pack(fill="x",pady=(0,10))
        step(4,"重启并验证","重启 Codex，在已开启提醒的项目发一条请求。\n完成后重新打开设置，查看是否显示「已收到调用」。")
        actions = tk.Frame(win, bg="white")
        actions.pack(fill="x")
        def copy():
            win.clipboard_clear()
            win.clipboard_append("/hooks")
            copy_button.config(text="已复制 /hooks")
        copy_button = button(actions, "复制 /hooks", copy)
        copy_button.pack(side="left")
        button(actions, "关闭", win.destroy, True).pack(side="right")
        self.center(win)

    def check_windows(self, parent=None):
        try:
            safety.check_desktop()
        except safety.Blocked as exc:
            if self.power:
                self.check_button.config(text="有阻碍 · 查看",fg=WARN)
            reason = safety.REASONS[exc.reason]
            if exc.detail:
                names = exc.detail.split("、")
                reason += "\n\n" + "\n".join("  •  " + name for name in names)
                reason += "\n\n保存并正常关闭这些窗口后可再次检查。"
            messagebox.showwarning("当前会阻止关机", reason, parent=parent or self.root)
        else:
            self.check_button.config(text="检查窗口",fg=BLUE)
            messagebox.showinfo("窗口检查", "未发现阻碍关机的窗口。请自行确认所有工作已保存。", parent=parent or self.root)

    def authorize(self):
        device = sld.phone()
        if not device or self.busy:
            self.flash.show("请先完成手机配对。", WARN)
            return
        if self.power:
            return
        win = self.dialog("本次允许手机请求关机")
        label(win, "离开电脑前请先保存工作", 13, INK, True).pack(anchor="w")
        detail = ("收到新提醒且本机 Codex 任务结束后，可在手机请求关机。\n"
                  "确认后电脑会倒计时 60 秒，期间两端都能取消。\n\n"
                  "SLD 无法检查其他 AI 的进度，也不会替你保存文件。\n"
                  "请先确认没有其他任务在运行，再保存并关闭所有文档。")
        label(win,detail,10,MUTED,justify="left").pack(anchor="w",pady=(10,14))
        checked = tk.BooleanVar(win)
        def enable():
            action.config(state="normal" if checked.get() else "disabled")
        confirm = tk.Checkbutton(win, text="我已保存并关闭文档，确认没有其他工作要保留", variable=checked,
                                 bg="white", fg=INK, anchor="w", activebackground="white", command=enable)
        confirm.pack(anchor="w")
        actions = tk.Frame(win, bg="white")
        actions.pack(fill="x", pady=(16, 0))

        def grant():
            if not checked.get() or self.power or device != sld.phone():
                return
            win.destroy()
            self.power = power.Session(device, self.on_power)
            self.power_bar.pack(fill="x", before=self.phone)
            self.power_status.config(text="正在检查关机条件…")
            self.check_button.config(text="检查窗口", fg=BLUE)
            self.cancel_button.config(text="撤销授权")
            self.power.start()
        button(actions, "取消", win.destroy).pack(side="left")
        action = button(actions, "本次允许 · 8 小时内", grant, True)
        action.config(state="disabled")
        action.pack(side="right")
        self.center(win)

    def revoke(self):
        if self.power:
            if not self.power.cancel():
                self.flash.show("关机请求已提交给系统。", WARN)
                return
            self.power = None
            self.power_bar.pack_forget()
            self.flash.show("已撤销关机授权。")

    def on_power(self, session, state, text):
        def show():
            if self.power is not session:
                return
            if state == "end":
                self.power = None
                self.power_bar.pack_forget()
                self.flash.show(text, WARN, 8000)
            else:
                if state == "armed" and session.warning:
                    self.check_button.config(text="有阻碍 · 查看", fg=WARN)
                    self.flash.show("已授权。请在任务结束前点击「有阻碍 · 查看」，保存并关闭列出的窗口。", WARN, 9000)
                if state == "countdown":
                    self.check_button.config(text="检查窗口", fg=BLUE)
                    if self.hidden or self.root.state() == "iconic":
                        self.restore()
                    self.cancel_button.config(text="取消关机")
                self.power_status.config(text=text)
        self.results.put(show)

    def on_watch(self, state, text):
        if state == "phone":
            self.results.put(lambda: self.phone_sample(*text))
            return
        if state == "completion":
            session = self.power
            if session is not None:
                session.completed(text)
            return

        def show():
            if state == "device":
                self.device_status()
            elif state == "notice":
                self.monitor.refresh.set()
                bad = "失败" in text
                self.flash.show(text, WARN if bad else OK, 7000 if bad else 4000)
            else:
                self.listener = "Codex 监听中" if state == "active" else "Codex 监听异常"
                self.status.config(text="●  "+self.listener, fg="#98eacf" if state == "active" else "#ffd1a4")
                if state != "active":
                    self.flash.show(text, WARN, 7000)
                    if self.power:
                        self.revoke()
        self.results.put(show)

    def phone_sample(self, device, state):
        if self.busy or device != sld.phone() or self.monitor.refresh.is_set():
            return
        self.device_status(state)

    def device_status(self, state="checking"):
        device = sld.phone()
        text, color = {
            "checking": ("正在检查手机", MUTED),
            "online": ("●  手机接收正常", OK),
            "legacy": ("●  手机接收已开启", OK),
            "blocked": ("！ 手机通知权限关闭", WARN),
            "offline": ("！ 接收关闭或离线", WARN),
        }[state]
        linked = bool(device and state in ("online", "legacy", "blocked"))
        self.phone_title.config(text=text if device else "Android 手机未配对",
                                fg=color if device else MUTED,
                                bg=("#e0f6ed" if color==OK else "#ffebe7" if color==WARN else BG) if device else BG)
        caption = "手机 IP" if linked else "上次配对 IP"
        self.device.config(text=f"{caption}   {device['host']}" if device else "等待配对",
                           fg=INK if linked else MUTED)
        local = watch.local_address(device["host"]) if device else ""
        self.local_address.config(text=f"电脑 IP   {local}" if local else "电脑 IP   —")
        same = watch.subnet(device["host"],local) if device else None
        caption = {True:"同网段",False:"跨网段",None:"网段未知"}[same]
        if not linked:
            caption = "上次 IP · "+caption if device and same is not None else "网段待验证"
        self.network.config(text=caption,fg={True:OK,False:"#924908",None:MUTED}[same],
                            bg={True:"#e0f6ed",False:"#fff0d9",None:BG}[same])
        self.network_info = (device["host"] if device else "", local, linked)

    def network_details(self):
        host, local, linked = self.network_info
        mask = watch.interface_mask(local)
        message = (f"电脑 IP    {local or '—'}\n子网掩码    {mask or '—'}\n"
                   f"{'手机' if linked else '上次配对'} IP    {host or '—'}\n\n"
                   "按电脑连接手机所用网卡的掩码判断。\n"
                   "跨网段时自动查找可能失效，可以手填手机 IP。\n"
                   "请点「测试连接」确认实际能否送达手机。")
        messagebox.showinfo("网段检查", message, parent=self.root)

    def pair(self):
        if self.busy:
            return
        self.flash.show()
        win = self.dialog("配对 Android 手机")
        device = sld.phone()
        label(win, "连接同一局域网的手机", 13, INK, True).pack(anchor="w")
        label(win, "手机先开启接收。首次连接时，再点手机「快速配对」。", 10, MUTED).pack(anchor="w")
        address = tk.Frame(win, bg="white")
        address.pack(fill="x", pady=(14, 4))
        label(address, "手机 IPv4 地址", 10, INK, True).pack(side="left")
        search = button(address, "自动查找", lambda: locate())
        search.pack(side="right")
        def report(text):
            note_message.show(text, WARN, 7000)

        host = win.address = IPv4Entry(win, report)
        host.pack(fill="x")
        label(win, "←  →  切换地址段，也可粘贴完整地址。", 9, MUTED).pack(anchor="w")
        hint = win.subnet_hint = label(win, "", 9, MUTED)
        hint.pack(anchor="w")
        def check_subnet(*args):
            try:
                ip = sld.local_ip(".".join(var.get() for var in host.variables))
            except ValueError:
                hint.config(text="填完手机 IP 后会自动检查网段。",fg=MUTED)
                return
            same = watch.subnet(ip,watch.local_address(ip))
            hint.config(text={True:"同网段 · 可继续配对",False:"跨网段 · 自动查找可能不可用，仍可直接配对",
                              None:"网段未知 · 请核对手机 IP"}[same],
                        fg={True:OK,False:"#924908",None:MUTED}[same])
        host.variables = [tk.StringVar(win) for _ in host.parts]
        for part,var in zip(host.parts,host.variables):
            part.config(textvariable=var)
            var.trace_add("write",check_subnet)
        check_subnet()
        code_row = tk.Frame(win, bg="white")
        code_row.pack(fill="x", pady=(12, 4))
        label(code_row, "备用长码 · 仅手动配对时填写", 10, INK, True).pack(side="left")
        code = win.code = PairEntry(win, "code", report, width=43, font=("Consolas", 13))
        def visibility():
            hidden = bool(code.cget("show"))
            code.config(show="" if hidden else "*")
            hide.config(text="隐藏" if hidden else "显示")
        hide = button(code_row, "隐藏", visibility)
        hide.pack(side="right")
        code.pack(fill="x")
        label(win, "32 位，自动大写并每四位分组。可粘贴手机复制的长码。", 9, MUTED).pack(anchor="w")
        note = label(win, "", 10, MUTED, wraplength=max(400,code.winfo_reqwidth()), justify="left", anchor="w", height=2)
        note.pack(anchor="w", fill="x", pady=10)
        note_message = Message(note)
        checking = False
        generation = 0

        def locate():
            nonlocal generation
            generation += 1
            ticket = generation
            draft = host.get() if host.edited else ""
            host.edited = False
            search.config(state="disabled")
            note_message.show("正在查找手机…", MUTED, 0)
            def found(public, known):
                if not win.winfo_exists() or ticket != generation:
                    return
                search.config(state="normal")
                if checking or host.edited:
                    return
                matches = public or known
                if len(matches) == 1:
                    host.set_hint(matches[0])
                    message = ("已找到正在配对的手机，请核对 IP 后发起快速配对。" if public
                               else "已找到原手机。只换地址时点「保留原配对，仅更新地址」。")
                elif matches:
                    host.set_hint(draft)
                    host.edited = bool(draft)
                    message = "有多部手机正在等待，请手动输入目标手机的 IP。"
                else:
                    host.set_hint(draft)
                    host.edited = bool(draft)
                    message = "未找到手机。可手填当前 IP，或在手机点「快速配对」后重新查找。"
                note_message.show(message, MUTED, 6500)
            def work():
                public, known = [], []
                try:
                    public = sld.find_phones()
                    if not public and device:
                        known = sld.find_phones(device["code"])
                except OSError:
                    pass
                self.results.put(lambda: found(public, known))
            threading.Thread(target=work, daemon=True).start()

        def confirm(mode="quick"):
            nonlocal checking, generation
            if checking:
                return
            try:
                ip = sld.local_ip(host.get())
                saved = None if mode == "quick" else sld.pairing(ip, device["code"] if mode == "saved" else code.get())
            except ValueError as exc:
                report(str(exc))
                return
            generation += 1
            checking = True
            note_message.show(f"正在连接 {ip}…", MUTED, 0)
            def show_check(value):
                if win.winfo_exists():
                    note_message.show(f"核对  {value[:4]}  {value[4:]}    一致才在手机上确认",
                                      BLUE, 0, 12, True)
            for control in controls:
                control.config(state="disabled")
            def verify():
                new = saved
                try:
                    if new is None:
                        new = pairing.request(ip, lambda value: self.results.put(lambda: show_check(value)))
                    sld.publish(new, 2, 0)
                    result = ""
                except Exception as exc:
                    result = self.error(exc)
                    if new is None:
                        if isinstance(exc, ssl.SSLError):
                            result = "安全握手失败。请确认两端已升级、系统时间正确，或使用备用长码。"
                        elif isinstance(exc, TimeoutError):
                            result = "已连接，握手未完成。请保持手机停留在配对页面并重试。"
                    elif isinstance(exc, ConnectionError) and "中断" in str(exc):
                        result = "配对信息不匹配，请核对备用长码或重新快速配对。"
                self.results.put(lambda: finish(result, new))
            threading.Thread(target=verify, daemon=True).start()

        def finish(result, new):
            nonlocal checking
            if not win.winfo_exists():
                return
            checking = False
            for control in controls:
                control.config(state="normal")
            if result:
                report(result)
                return
            try:
                sld.save(sld.HOME / "phone.json", new)
            except OSError:
                report("手机验证成功，但无法保存配置。请检查 .sld 目录写入权限。")
                return
            self.device_status()
            self.monitor.refresh.set()
            self.revoke()
            self.flash.show("配对成功，手机已验证。")
            win.destroy()

        actions = [button(win, "发起快速配对", confirm, True)]
        if device:
            actions.append(button(win, "保留原配对，仅更新地址", lambda: confirm("saved")))
        actions.append(button(win, "使用备用长码", lambda: confirm("manual")))
        controls = [*actions, host, code, hide, search]
        for action in actions:
            action.pack(fill="x", pady=3)
        self.center(win)
        host.focus_set()
        win.bind("<Escape>", lambda event: win.destroy())
        locate()

    @staticmethod
    def error(exc):
        if type(exc) in (ConnectionError, ValueError):
            return str(exc)
        if isinstance(exc, ConnectionRefusedError):
            return "手机拒绝连接。请打开 SLD，点击「开启接收」后重试。"
        if isinstance(exc, TimeoutError):
            return "手机未响应。请检查接收开关、Wi-Fi、手机 IP 和后台运行权限。"
        return "连接失败，请检查手机接收开关、IP 地址和 Wi-Fi。"

    def periodic(self):
        try:
            before = self.cfg["projects"]
            was_active = set(self.active)
            self.source = sld.sync(self.cfg)
            if before != self.cfg["projects"] or was_active != set(sld.project_groups(self.cfg["projects"])[0]):
                self.render()
        finally:
            self.periodic_timer = self.root.after(60000, self.periodic)

    def refresh(self, feedback=False):
        self.source = sld.sync(self.cfg)
        self.render()
        if feedback:
            self.monitor.refresh.set()
            self.flash.show("项目清单已刷新。" if self.source == "Codex" else self.source,
                            OK if self.source == "Codex" else WARN)

    def more_projects(self):
        win = self.dialog("补充项目")
        label(win,"Codex 项目会自动显示",13,INK,True).pack(anchor="w")
        label(win,"找不到项目时，先返回清单点「刷新」。",10,MUTED).pack(anchor="w",pady=(3,14))
        def choice(title, detail, action):
            tk.Frame(win,bg=BG,height=1).pack(fill="x",pady=(0,12))
            label(win,title,11,INK,True).pack(anchor="w")
            label(win,detail,10,MUTED,justify="left").pack(anchor="w",pady=(4,9))
            button(win,action[0],lambda: (win.destroy(),action[1]())).pack(anchor="w",pady=(0,14))
        choice("为未归类的 Codex 对话设置提醒",
               "如果你在终端里直接运行 Codex，可以选择工作文件夹。\n匹配该目录的对话可单独设置提醒，原有项目归属优先。",
               ("选择工作文件夹…",self.add))
        choice("附加 ChatGPT 项目备忘",
               "想把其他项目名称也列在这里？可读取自备的 JSON 清单。\n仅展示名称和更新时间，不同步对话，不发送提醒。",
               ("导入备忘清单…",self.import_list))
        button(win,"返回",win.destroy).pack(anchor="e")
        self.center(win)

    def import_list(self):
        path = filedialog.askopenfilename(title="选择 ChatGPT 本地项目清单", filetypes=[("项目清单", "*.json")])
        if not path:
            return
        try:
            items = sld.import_projects(sld.Path(path))
        except (OSError, ValueError, RecursionError) as exc:
            self.flash.show("导入失败，请检查清单格式。" if type(exc) != ValueError else str(exc), WARN, 7500)
            return
        self.cfg["projects"].update(items)
        self.changed()
        self.render()
        self.flash.show(f"已导入 {len(items)} 个本地项目。")

    def add(self):
        path = filedialog.askdirectory(title="选择运行 Codex 的工作文件夹", mustexist=True)
        if not path:
            return
        path = sld.ntpath.normpath(path)
        if any(sld.normalize(path) == sld.normalize(r)
               for p in self.cfg["projects"].values() for r in p["roots"]):
            self.flash.show("该目录已在清单中。", MUTED)
            return
        key = "manual:" + path
        self.cfg["projects"][key] = {
            "name": sld.ntpath.basename(path) or path, "roots": [path], "level": 0, "enabled": False}
        self.changed()
        self.refresh()
        if key in self.inactive:
            self.expanded = True
            self.render()
        self.root.update_idletasks()
        line = self.lines.get(key)
        if line:
            self.scroll.yview_moveto(line.winfo_y()/max(1, self.rows.winfo_height()))
        self.flash.show("已添加文件夹。请在对应项目右侧开启通知。")

    def changed(self):
        sld.save(sld.SETTINGS, self.cfg)
        self.summary()

    @staticmethod
    def can_notify(key, project):
        return not key.startswith("chatgpt:") and bool(project["roots"] or project.get("assigned"))

    def toggle_all(self):
        self.set_all(not self.all_enabled)

    def set_all(self, enabled):
        updates = {key: dict(p, enabled=enabled) if not enabled or self.can_notify(key, p) else p
                   for key, p in self.cfg["projects"].items()}
        sld.save(sld.SETTINGS, dict(self.cfg, projects=updates))
        self.cfg["projects"] = updates
        self.render()
        self.flash.show("所有可提醒项目已开启，含折叠项目。" if enabled else "所有项目已关闭提醒。")

    def summary(self):
        projects = self.cfg["projects"]
        eligible = [p for key,p in projects.items() if self.can_notify(key,p)]
        self.all_enabled = bool(eligible) and all(p["enabled"] for p in eligible)
        self.bulk.config(text="全部关闭" if self.all_enabled else "全部开启",
                         state="normal" if eligible or any(p["enabled"] for p in projects.values()) else "disabled")
        n = sum(p["enabled"] for p in projects.values())
        self.count.config(text=f"近 7 天活跃  {len(self.active)}")
        self.enabled.config(text=f"已开启  {n}")
        if self.fold:
            count = sum(item["enabled"] for item in self.inactive.values())
            suffix = f"    ·    {count} 项已开启" if count else ""
            self.fold.config(text=("▾  收起" if self.expanded else "▸  展开")
                             + f"近 7 天无更新的项目（{len(self.inactive)}）" + suffix)

    def change_view(self):
        self.expanded = not self.expanded
        self.render()
        self.root.update_idletasks()
        if self.expanded:
            self.scroll.yview_moveto(self.fold.winfo_y()/max(1, self.rows.winfo_height()))
        else:
            self.scroll.yview_moveto(1)

    def render(self):
        self.active, self.inactive, unknown = sld.project_groups(self.cfg["projects"])
        for child in self.rows.winfo_children():
            child.destroy()
        self.lines = {}
        self.fold = None
        if not self.active and not unknown:
            label(self.rows, "近 7 天暂无活跃项目" if self.inactive else "尚未读取到项目",
                  10, MUTED).pack(pady=22)
        for group in (self.active, unknown):
            for key, project in group.items():
                self.row(key, project)
        if self.inactive:
            self.fold = button(self.rows, "", self.change_view)
            self.fold.configure(anchor="w", pady=10)
            self.fold.pack(fill="x")
            if self.expanded:
                for key, project in self.inactive.items():
                    self.row(key, project)
        else:
            self.expanded = False
        self.summary()

    def row(self, key, project):
        line = self.lines[key] = tk.Frame(self.rows, bg="white", padx=14, pady=7)
        line.pack(fill="x")
        self.columns(line)
        tk.Frame(self.rows, bg=BG, height=1).pack(fill="x")
        imported = key.startswith("chatgpt:")
        manual = key.startswith("manual:")
        if not imported:
            def current():
                # Background refresh can replace dicts without changing their values.
                return self.cfg["projects"][key]

            def toggle():
                p = current()
                p["enabled"] = not p["enabled"]
                paint()
                self.changed()

            def paint():
                p = current()
                on = p["enabled"]
                switch.config(text="已开启" if on else "已关闭", bg=BLUE if on else BG,
                              fg="white" if on else MUTED, state="normal" if on or self.can_notify(key,p) else "disabled")
            switch = button(line, "", toggle)
            switch.config(padx=9, pady=4)
            switch.grid(row=0, column=3)
            paint()
            options = [f"自动 · {sld.LEVELS[sld.effective(dict(project, level=0))]}"] + list(sld.LEVELS.values())
            combo = ttk.Combobox(line, state="readonly", width=10, values=options)
            combo.current([0, *sld.LEVELS].index(project["level"]))
            combo.grid(row=0, column=2)
            combo.bind("<MouseWheel>", lambda e: self.scroll.yview_scroll(-int(e.delta/120)*3, "units") or "break")

            def choose(event):
                current()["level"] = [0, *sld.LEVELS][combo.current()]
                self.changed()
            combo.bind("<<ComboboxSelected>>", choose)
        else:
            label(line, "仅展示", 9, MUTED).grid(row=0, column=2)
            label(line, "—", 10, MUTED).grid(row=0, column=3)

        def details(event):
            paths = "\n".join(project["roots"]) or "没有可匹配的本地目录"
            if manual or imported:
                text = ("ChatGPT 本地清单，仅展示项目。" if imported else paths)
                if project.get("recent"):
                    latest = sld.datetime.fromtimestamp(project["recent"]/1000)
                    text += f"\n最近活动  {latest:%Y-%m-%d %H:%M}"
                if messagebox.askyesno(project["name"], text+"\n\n从 SLD 移除此项？本地文件会保留。", parent=self.root):
                    del self.cfg["projects"][key]
                    self.changed()
                    self.render()
                return
            stats = "活跃度暂不可用"
            if "assigned" in project:
                total, direct = project["count"], project["assigned"]
                stats = (f"近 7 天共 {total} 个主对话，其中 {project['archived']} 个已归档\n"
                         f"Codex 直接归属 {direct} 个，目录匹配 {total-direct} 个")
                if project["recent"]:
                    latest = sld.datetime.fromtimestamp(project["recent"]/1000)
                    stats += f"\n最近活动   {latest:%Y-%m-%d %H:%M}"
            messagebox.showinfo(project["name"], stats + "\n\n项目目录\n" + paths, parent=self.root)
        prefix = "ChatGPT · " if imported else "手动 · " if manual else ""
        name = label(line, prefix+project["name"], 10, INK, True, cursor="hand2", width=1, anchor="w")
        name.grid(row=0, column=0, sticky="ew")
        name.bind("<Button-1>", details)
        count = str(project["count"]) if "count" in project else "—"
        label(line, count, 10, MUTED).grid(row=0, column=1)

    def update_phone(self):
        path = pairing.latest_apk()
        if not path.is_file():
            self.flash.show("未找到同版本 APK。", WARN)
            return
        if messagebox.askyesno("更新手机端", f"发送 {path.name} 到手机？\n请保持接收开启，在手机上确认安装。", parent=self.root):
            self.test(2, path)

    def test(self, level, apk=None):
        if self.busy:
            return
        self.busy = self.monitor.paused = True
        for control in (self.trial, self.upgrade, self.pair_button):
            control.config(state="disabled")
        self.flash.show("正在传送更新…" if apk else "正在等待手机确认…", BLUE, 0)

        def send():
            failed = False
            try:
                if apk:
                    sld.publish(sld.phone(), 2, 3, apk.read_bytes())
                    result = "手机已接收。如有新版，请点手机右上角更新图标确认安装。"
                elif level == 0:
                    device = sld.phone()
                    if not device:
                        raise ValueError("请先配对 Android 手机。")
                    device, state = self.monitor.check(device)
                    if state == "offline":
                        raise ConnectionError("未连接。请在手机开启接收并检查 Wi-Fi。")
                    if state == "blocked":
                        raise ConnectionError("已连接，请在系统设置中允许手机通知。")
                    result = "连接正常，已收到手机回执。"
                else:
                    sld.publish(sld.phone(), level)
                    result = "手机已收到响铃测试。"
            except Exception as exc:
                failed = True
                result = self.error(exc)
            self.results.put(lambda: self.test_done(result, failed))
        threading.Thread(target=send, daemon=True).start()

    def test_done(self, result, failed):
        self.device_status()
        self.busy = self.monitor.paused = False
        self.monitor.refresh.set()
        for control in (self.trial, self.upgrade, self.pair_button):
            control.config(state="normal")
        self.flash.show(result, WARN if failed else OK, 7500 if failed else 4000)
        if failed:
            self.root.bell()

    def poll(self):
        if self.power:
            self.power.heartbeat = time.monotonic()
        self.poll_timer = self.root.after(150, self.poll)
        for _ in range(25):
            try:
                work = self.results.get_nowait()
            except queue.Empty:
                break
            work()


def main():
    if sys.argv[1:] == ["hook"]:
        sld.run_hook()
        return
    ctypes.windll.user32.SetProcessDPIAware()
    window = tk.Tk()
    try:
        App(window)
    except Exception as exc:
        messagebox.showerror("SLD 启动失败", str(exc))
        raise
    window.mainloop()


if __name__ == "__main__":
    main()
