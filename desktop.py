"""Windows settings window. The installed hook runs independently of this UI."""
import ctypes
import queue
import sys
import ssl
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import sld
import pairing
import watch
from entry_fields import PairEntry


INK, MUTED, BLUE, BG = "#19253c", "#59677e", "#3055ce", "#f0f3f9"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=10, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"],
                    font=(FONT, size, "bold" if bold else "normal"), **kw)


def button(parent, text, action, primary=False):
    return tk.Button(parent, text=text, command=action, font=(FONT, 10),
                     bg=BLUE if primary else "#e9eefb", fg="white" if primary else BLUE,
                     activebackground="#cdd9fb", activeforeground=INK, cursor="hand2",
                     relief="flat", bd=0, padx=12, pady=5)


class App:
    def __init__(self, root):
        self.root = root
        root.title("Sleep Like DaVinci   /   " + sld.VERSION)
        icon = sld.Path(__file__).parent / "sld.ico"
        if icon.is_file():
            root.iconbitmap(str(icon))
        root.configure(bg=BG)
        root.option_add("*Font", (FONT, 10))
        root.report_callback_exception = lambda typ, exc, tb: messagebox.showerror(
            "SLD", str(exc))
        self.cfg = sld.settings()
        self.results = queue.Queue()
        self.busy = False
        head = tk.Frame(root, bg="#162542", padx=24, pady=15)
        head.pack(fill="x")
        self.connect = button(head, "", self.toggle)
        self.connect.pack(side="right")
        label(head, "Sleep Like DaVinci", 17, "white", True).pack(anchor="w")
        self.status = label(head, "", 9, "#ccdafc")
        self.status.pack(anchor="w")
        self.listener = "正在连接 Codex…"
        self.connection_status()

        phone = tk.Frame(root, bg="white", padx=16, pady=12)
        phone.pack(fill="x", padx=20, pady=(16, 0))
        self.trial = button(phone, "紧急试听", lambda: self.test(5), True)
        self.trial.pack(side="right")
        self.upgrade = button(phone, "更新手机端", self.update_phone)
        self.upgrade.pack(side="right", padx=(10,0))
        button(phone, "配对手机", self.pair).pack(side="right", padx=10)
        label(phone, "Android  ·  局域网直连", 9, MUTED).pack(anchor="w")
        self.device = label(phone, "", 11, BLUE, True)
        self.device.pack(anchor="w")
        self.device_status()

        self.feedback = label(root, "", 10, BLUE, True, wraplength=690)
        self.feedback.pack(pady=(5,0))
        self.all_projects = False
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=20, pady=10)
        self.count = label(bar, "", 11, INK, True)
        self.count.pack(side="left")
        button(bar, "刷新清单", self.refresh).pack(side="right")
        button(bar, "添加目录", self.add).pack(side="right", padx=8)
        self.view = button(bar, "显示全部", self.change_view)
        self.view.pack(side="right")
        self.scroll = tk.Canvas(root, bg="white", bd=0, highlightthickness=0)
        wrap = tk.Frame(root, bg=BG)
        wrap.pack(side="bottom", fill="x", padx=20, pady=12)
        label(wrap, "自动档按近 7 天活跃对话数调整    1–2 普通   /   3–7 高   /   8 及以上紧急，最长响铃 30 秒", 9, MUTED).pack(anchor="w")
        self.info = label(wrap, "", 9, BLUE)
        self.info.pack(anchor="w")
        sb = ttk.Scrollbar(root, command=self.scroll.yview)
        sb.pack(side="right", fill="y", padx=(0, 20))
        self.scroll.configure(yscrollcommand=sb.set)
        self.scroll.pack(fill="both", expand=True, padx=(20, 0))
        self.rows = tk.Frame(self.scroll, bg="white")
        win = self.scroll.create_window(0, 0, window=self.rows, anchor="nw")
        self.rows.bind("<Configure>", lambda e: self.scroll.configure(scrollregion=self.scroll.bbox("all")))
        self.scroll.bind("<Configure>", lambda e: self.scroll.itemconfigure(win, width=e.width))
        root.bind("<MouseWheel>", lambda e: self.scroll.yview_scroll(-int(e.delta/120), "units"))
        self.refresh()
        root.update_idletasks()
        width = max(780, head.winfo_reqwidth(), phone.winfo_reqwidth() + 60,
                    self.rows.winfo_reqwidth() + 70, wrap.winfo_reqwidth() + 60)
        root.geometry(f"{min(width,root.winfo_screenwidth()-40)}x{min(900,root.winfo_screenheight()-110)}")
        self.periodic_timer = root.after(60000, self.periodic)
        self.stop = threading.Event()
        root.bind("<Destroy>", self.close, add="+")
        threading.Thread(target=watch.run, args=(self.stop, self.on_watch), daemon=True).start()
        self.poll()

    def close(self, event):
        if event.widget is self.root:
            self.stop.set()
            self.root.after_cancel(self.poll_timer)
            self.root.after_cancel(self.periodic_timer)

    def on_watch(self, state, text):
        def show():
            if state in ("notice", "device"):
                self.device_status()
            if state == "device":
                return
            if state == "notice":
                self.info.config(text="自动通知  " + text, fg="#b13728" if "失败" in text else BLUE)
            else:
                self.listener = "正在监听 · 可最小化" if state == "active" else text
                self.connection_status()
        self.results.put(show)

    def connection_status(self):
        active = sld.installed()
        if active and sld.needs_update():
            self.connect.config(text="更新后台钩子")
            self.status.config(text=self.listener + "  ·  旧钩子可能重复提醒，请更新")
            return
        self.connect.config(text="移除后台钩子" if active else "启用后台钩子")
        self.status.config(text=self.listener + ("  ·  已安装钩子，请在 /hooks 确认信任" if active
                           else "  ·  关闭窗口后停止监听"))

    def toggle(self):
        enable = not sld.installed() or sld.needs_update()
        sld.configure(enable)
        self.connection_status()
        messagebox.showinfo("SLD", "请在 Codex CLI 输入 /hooks，核对并信任 .sld 下的命令，再重启桌面端。"
                            if enable else "已移除后台钩子，请重启 Codex。窗口打开时仍监听已开启的项目。")

    def device_status(self):
        device = sld.phone()
        self.device.config(text="上次验证   " + device["host"] if device else "请在手机上开启接收，然后配对")

    def pair(self):
        win = tk.Toplevel(self.root, bg="white", padx=24, pady=18)
        win.title("配对 Android 手机")
        win.transient(self.root)
        win.grab_set()
        device = sld.phone()
        label(win, "连接同一局域网的手机", 13, INK, True).pack(anchor="w")
        label(win, "手机先开启接收。首次连接时，再点手机「快速配对」。", 10, MUTED).pack(anchor="w")
        address = tk.Frame(win, bg="white")
        address.pack(fill="x", pady=(14, 4))
        label(address, "手机 IPv4 地址", 10, INK, True).pack(side="left")
        search = button(address, "自动查找", lambda: locate())
        search.pack(side="right")
        def report(text):
            note.config(text=text or hint, fg="#b13728" if text else MUTED, font=(FONT, 10))

        host = PairEntry(win, "host", report, width=43, font=("Consolas", 13))
        host.pack(fill="x")
        label(win, "自动补点，较短的地址段可按空格或 . 分隔。", 9, MUTED).pack(anchor="w")
        code_row = tk.Frame(win, bg="white")
        code_row.pack(fill="x", pady=(12, 4))
        label(code_row, "备用长码 · 仅手动配对时填写", 10, INK, True).pack(side="left")
        code = PairEntry(win, "code", report, width=43, font=("Consolas", 13))
        def visibility():
            hidden = bool(code.cget("show"))
            code.config(show="" if hidden else "*")
            hide.config(text="隐藏" if hidden else "显示")
        hide = button(code_row, "隐藏", visibility)
        hide.pack(side="right")
        code.pack(fill="x")
        label(win, "32 位，自动大写并每四位分组。可粘贴手机复制的长码。", 9, MUTED).pack(anchor="w")
        hint = "只换了 IP？填新地址后点「保留原配对，仅更新地址」。" if device else "核对两端校验码，一致才在手机上确认。"
        note = label(win, hint, 10, MUTED, wraplength=max(400,host.winfo_reqwidth()), justify="left", anchor="w", height=2)
        note.pack(anchor="w", fill="x", pady=10)
        checking = False
        generation = 0

        def locate():
            nonlocal generation
            generation += 1
            ticket = generation
            draft = host.get() if host.edited else ""
            host.edited = False
            search.config(state="disabled")
            note.config(text="正在查找手机…  也可以直接输入手机上显示的 IP。", fg=MUTED)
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
                note.config(text=message, fg=MUTED)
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
            note.config(text=f"正在连接 {ip}…", fg=MUTED, font=(FONT, 10))
            def show_check(value):
                if win.winfo_exists():
                    note.config(text=f"核对  {value[:4]}  {value[4:]}    一致才在手机上确认",
                                font=(FONT, 12, "bold"), fg=BLUE)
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
            self.info.config(text="配对成功，点击试听检查手机铃声。", fg=BLUE)
            win.destroy()

        actions = [button(win, "发起快速配对", confirm, True)]
        if device:
            actions.append(button(win, "保留原配对，仅更新地址", lambda: confirm("saved")))
        actions.append(button(win, "使用备用长码", lambda: confirm("manual")))
        controls = [*actions, host, code, hide, search]
        for action in actions:
            action.pack(fill="x", pady=3)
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
            self.source = sld.sync(self.cfg)
            if before != self.cfg["projects"]:
                self.render()
        finally:
            self.periodic_timer = self.root.after(60000, self.periodic)

    def change_view(self):
        self.all_projects = not self.all_projects
        self.view.config(text="仅近 7 天" if self.all_projects else "显示全部")
        self.render()

    def items(self):
        projects = self.cfg["projects"]
        return projects if self.all_projects else sld.visible(projects)

    def refresh(self):
        self.source = sld.sync(self.cfg)
        self.render()
        last = sld.HOME / "last.txt"
        self.info.config(text="上次自动通知  " + last.read_text(encoding="utf-8")
                         if last.exists() else "设置自动保存，关闭窗口后仍生效。点击项目名称可查看对话统计和目录。")

    def add(self):
        path = filedialog.askdirectory()
        if not path:
            return
        path = sld.ntpath.normpath(path)
        if any(sld.normalize(path) == sld.normalize(r)
               for p in self.cfg["projects"].values() for r in p["roots"]):
            self.info.config(text="该目录已经在清单中。")
            return
        self.cfg["projects"]["manual:" + path] = {
            "name": sld.ntpath.basename(path) or path, "roots": [path], "level": 5, "enabled": False}
        self.changed()
        self.render()
        self.root.update_idletasks()
        self.scroll.yview_moveto(1)

    def changed(self):
        sld.save(sld.SETTINGS, self.cfg)
        self.summary()
        self.info.config(text="已保存。关闭窗口后仍生效。")

    def summary(self):
        projects = self.items()
        n = sum(p["enabled"] for p in projects.values())
        scope = "全部项目" if self.all_projects else "近 7 天"
        self.count.config(text=f"{scope}    {n} / {len(projects)} 已开启")

    def render(self):
        self.summary()
        for child in self.rows.winfo_children():
            child.destroy()
        if not self.items():
            label(self.rows, "近 7 天没有活跃项目，可点击「显示全部」", 11, MUTED).pack(pady=32)
        for key, project in self.items().items():
            self.row(key, project)

    def row(self, key, project):
        line = tk.Frame(self.rows, bg="white", padx=12, pady=8)
        line.pack(fill="x")
        tk.Frame(self.rows, bg=BG, height=1).pack(fill="x")
        def toggle():
            project["enabled"] = not project["enabled"]
            paint()
            self.changed()
        def paint():
            on = project["enabled"]
            switch.config(text="已开启" if on else "已关闭", bg=BLUE if on else BG,
                          fg="white" if on else MUTED, state="normal" if project["roots"] or project.get("assigned") else "disabled")
        switch = button(line, "", toggle)
        switch.pack(side="left", padx=(0, 12))
        paint()
        options = [f"自动 · {sld.LEVELS[sld.effective(dict(project, level=0))]}"] + list(sld.LEVELS.values())
        combo = ttk.Combobox(line, state="readonly", width=11, values=options)
        combo.current([0, *sld.LEVELS].index(project["level"]))
        combo.pack(side="right", padx=12)
        combo.bind("<MouseWheel>", lambda e: "break")
        def choose(event):
            project["level"] = [0, *sld.LEVELS][combo.current()]
            self.changed()
        combo.bind("<<ComboboxSelected>>", choose)
        def details(event):
            paths = "\n".join(project["roots"]) or "没有可匹配的本地目录"
            if key.startswith("manual:"):
                if messagebox.askyesno("移除手动添加的目录？", paths + "\n仅移除提醒规则，保留本地文件。"):
                    del self.cfg["projects"][key]
                    self.changed()
                    self.render()
            else:
                stats = "活跃度暂不可用"
                if "assigned" in project:
                    total = project["count"]
                    direct = project["assigned"]
                    stats = (f"近 7 天共 {total} 个主对话，其中 {project['archived']} 个已归档\n"
                             f"Codex 直接归属 {direct} 个，目录匹配 {total - direct} 个")
                    if project["recent"]:
                        latest = sld.datetime.fromtimestamp(project["recent"] / 1000)
                        stats += f"\n最近活动   {latest:%Y-%m-%d %H:%M}"
                messagebox.showinfo(project["name"], stats + "\n\n项目目录\n" + paths)
        name = label(line, project["name"], 10, INK, True, cursor="hand2")
        name.pack(side="left")
        name.bind("<Button-1>", details)
        count = f'  {project["count"]} 个对话' if "count" in project else "  活跃度未知"
        label(line, count if not key.startswith("manual:") else "  手动", 9, MUTED).pack(side="left")

    def update_phone(self):
        path = pairing.latest_apk()
        if messagebox.askyesno("更新手机端", f"发送 {path.name} 到手机？请保持接收开启。\n0.2 版需先手动升级一次。"):
            self.test(2, path)

    def test(self, level, apk=None):
        if self.busy:
            return
        self.busy = True
        self.trial.config(state="disabled")
        self.upgrade.config(state="disabled")
        self.feedback.config(text="正在传送更新…" if apk else "正在等待手机确认…", fg=BLUE)
        def send():
            failed = False
            try:
                if apk:
                    sld.publish(sld.phone(), 2, 3, apk.read_bytes())
                    result = "已发送。如有新版本，请点手机右上角更新图标并确认安装。"
                else:
                    sld.publish(sld.phone(), level)
                    result = "手机已收到紧急试听，请确认声音和振动。"
            except Exception as exc:
                failed = True
                result = self.error(exc)
                if apk:
                    result += "  0.2 版不支持应用内更新。"
            self.results.put(lambda: self.test_done(result, failed))
        threading.Thread(target=send, daemon=True).start()

    def test_done(self, result, failed):
        self.device_status()
        self.busy = False
        self.trial.config(state="normal")
        self.upgrade.config(state="normal")
        self.feedback.config(text=result, fg="#b13728" if failed else "#187052")
        if failed:
            messagebox.showerror("SLD · 未收到手机确认", result, parent=self.root)

    def poll(self):
        self.poll_timer = self.root.after(150, self.poll)
        if not self.results.empty():
            self.results.get()()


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
