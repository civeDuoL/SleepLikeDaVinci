"""Pairing entries with predictable paste, caret and separator handling."""
import re
import tkinter as tk
from tkinter import ttk
import unicodedata


def _full(part, number):
    # 10 and 172.16–31 are special in the private ranges accepted by SLD.
    return (len(part) == 3 or part == "0" or int(part) > 25
            or (number == 0 and part == "10"))


def format_ip(value, *, trailing=True):
    value = unicodedata.normalize("NFKC", value).replace("。", ".")
    if re.search(r"[^0-9.\s]", value):
        raise ValueError("IPv4 只接受数字、点和空格。")
    parts = [""]
    for ch in value:
        part = parts[-1]
        if ch == "." or ch.isspace():
            if not part:
                continue  # Also tolerate a manually typed dot after an automatic one.
            if len(parts) >= 4:
                raise ValueError("IPv4 只有四段，每段为 0 到 255。")
            parts.append("")
        else:
            if part and (_full(part, len(parts)-1) or int(part + ch) > 255):
                if len(parts) == 4:
                    raise ValueError("IPv4 每段为 0 到 255，请检查分隔点。")
                parts.append("")
            parts[-1] += ch
    if trailing and len(parts) < 4 and parts[-1]:
        part = parts[-1]
        if _full(part, len(parts)-1) or (parts[0] == "172" and len(parts) == 2 and 16 <= int(part) <= 31):
            parts.append("")
    return ".".join(parts)


def format_code(value):
    raw = re.sub(r"[-\s]", "", unicodedata.normalize("NFKC", value))
    if not re.fullmatch("[0-9a-fA-F]*", raw):
        raise ValueError("备用长码只包含数字 0–9 和字母 A–F。")
    if len(raw) > 32:
        raise ValueError("备用长码共 32 位，请检查是否多输入了字符。")
    return " ".join(raw[i:i+4].upper() for i in range(0, len(raw), 4))


class PairEntry(ttk.Entry):
    """Format user edits synchronously. Never replace a draft during discovery."""
    def __init__(self, parent, kind, report, **kwargs):
        super().__init__(parent, **kwargs)
        self.kind, self.report = kind, report
        self.edited = False
        self.bind("<KeyPress>", self._key)
        self.bind("<<Paste>>", self._paste)
        self.bind("<<Cut>>", self._cut)
        self.bind("<Control-a>", self._all)

    def set_hint(self, value):
        if not self.edited:
            super().delete(0, "end")
            super().insert(0, value)
            self.icursor("end")
            self.selection_range(0, "end")

    def _all(self, event):
        self.selection_range(0, "end")
        self.icursor("end")
        return "break"

    def _range(self):
        if self.selection_present():
            return self.index("sel.first"), self.index("sel.last")
        pos = self.index("insert")
        return pos, pos

    def _replace(self, start, end, text):
        if self.instate(["disabled", "readonly"]):
            return "break"
        original = self.get()
        left = original[:start] + text
        right = original[end:]
        try:
            if self.kind == "host":
                updated = format_ip(left + right, trailing=bool(text) and not right)
                cursor = len(format_ip(left, trailing=bool(text) and not right))
            else:
                updated = format_code(left + right)
                cursor = len(format_code(left))
                if right and updated[cursor:cursor+1] == " ":
                    cursor += 1
        except ValueError as exc:
            self.report(str(exc))
            return "break"
        self.edited = True
        super().delete(0, "end")
        super().insert(0, updated)
        self.icursor(min(cursor, len(updated)))
        self.xview_moveto(0)
        self.report("")
        return "break"

    def insert(self, index, string):
        pos = self.index(index)
        self._replace(pos, pos, string)

    def delete(self, first, last=None):
        start = self.index(first)
        self._replace(start, start+1 if last is None else self.index(last), "")

    def _paste(self, event):
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            return "break"
        return self._replace(*self._range(), text)

    def _cut(self, event):
        if self.selection_present():
            self.event_generate("<<Copy>>")
            self._replace(*self._range(), "")
        return "break"

    def _key(self, event):
        # Keep Tk shortcuts, IME controls and arrow-key navigation intact.
        if event.state & 0x0004 or event.state & 0x20000:
            return
        start, end = self._range()
        if event.keysym in ("BackSpace", "Delete", "KP_Delete"):
            if start == end:
                value = self.get()
                if event.keysym == "BackSpace":
                    start = max(0, start - 1)
                    if start and value[start:end] in (".", " "):
                        start -= 1
                else:
                    end = min(end + 1, len(value))
                    if end < len(value) and value[start:end] in (".", " "):
                        end += 1
            return self._replace(start, end, "")
        if event.char and event.char.isprintable():
            return self._replace(start, end, event.char)


class IPv4Entry(tk.Frame):
    """Four independent octets. The dots are labels, never part of an editable value."""
    def __init__(self, parent, report, **kwargs):
        super().__init__(parent, bg="#f5f8ff", highlightthickness=1,
                         highlightbackground="#ced8ea", **kwargs)
        self.report = report
        self.edited = False
        self.index = 0
        self.parts = []
        self.dots = []
        self.skipped = False
        for i in range(4):
            if i:
                dot = tk.Label(self, text=".", font=("Consolas", 16, "bold"),
                               bg=self["bg"], fg="#94a6c4", padx=0)
                dot.grid(row=0, column=i*2-1)
                self.dots.append(dot)
            entry = tk.Entry(self, font=("Consolas", 14), bg=self["bg"], fg="#162542",
                             bd=0, relief="flat", justify="center", width=4, exportselection=False,
                             highlightthickness=2, highlightbackground=self["bg"], highlightcolor="#395ad5")
            self.columnconfigure(i*2, weight=1, uniform="octet")
            entry.grid(row=0, column=i*2, sticky="ew", padx=3, pady=4, ipady=3)
            self.parts.append(entry)
            entry.bind("<FocusIn>", lambda e, n=i: self._focus(n))
            entry.bind("<FocusOut>", lambda e: e.widget.selection_clear())
            entry.bind("<KeyPress>", self._key)
            entry.bind("<<Paste>>", self._paste)
            entry.bind("<<Cut>>", self._cut)
            entry.bind("<Control-a>", lambda e: self._select(self.index))
            entry.bind("<Control-A>", lambda e: self._select(self.index))

    def _focus(self, n):
        if self.index != n:
            self.skipped = False
        self.index = n
        self.parts[n].selection_range(0, "end")

    def _select(self, n, *, tail=False):
        if 0 <= n < 4:
            self.skipped = False
            self.parts[self.index].selection_clear()
            self.parts[n].focus_set()
            self._focus(n)
            if tail:
                self.parts[n].selection_clear()
            self.parts[n].icursor("end")
        return "break"

    def focus_set(self):
        self._select(0)

    def config(self, **kw):
        if "state" in kw:
            state = kw.pop("state")
            for entry in self.parts:
                entry.config(state=state)
        if kw:
            super().config(**kw)

    def get(self):
        values = [p.get() for p in self.parts]
        last = max([self.index] + [i for i, v in enumerate(values) if v])
        return ".".join(values[:last+1]) if any(values) else ""

    def set_hint(self, value):
        if not self.edited:
            self._assign(value)
            self.parts[self.index].selection_range(0, "end")

    def _assign(self, value):
        values = value.split(".")
        for i, part in enumerate(self.parts):
            part.delete(0, "end")
            if i < len(values):
                part.insert(0, values[i])
        self.skipped = False
        self.index = 0

    def delete(self, first, last):
        self._assign("")
        self._select(0)
        self.edited = True

    def insert(self, index, string):
        if self.parts[0]["state"] == "disabled":
            return
        value = unicodedata.normalize("NFKC", string.strip()).replace("。", ".")
        try:
            if "." in value:
                parts = [p.strip() for p in value.split(".")]
                if len(parts) != 4 or not all(re.fullmatch("[0-9]{1,3}", p) and int(p) <= 255 for p in parts):
                    raise ValueError("请粘贴完整的 IPv4 地址，每段为 0 到 255。")
                value = ".".join(str(int(p)) for p in parts)
            else:
                value = format_ip(value)
        except ValueError as exc:
            self.report(str(exc))
            return
        self._assign(value)
        self._select(value.count("."), tail=True)
        self.edited = True
        self.report("")

    def _paste(self, event):
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            return "break"
        if re.fullmatch("[0-9]{1,3}", text):
            self._write(text)
        elif text:
            self.insert(0, text)
        return "break"

    def _cut(self, event):
        if event.widget.selection_present():
            event.widget.event_generate("<<Copy>>")
            self._write("")
        return "break"

    def _write(self, digits, action=None):
        entry = self.parts[self.index]
        if entry["state"] == "disabled":
            return "break"
        start = end = entry.index("insert")
        if entry.selection_present():
            start, end = entry.index("sel.first"), entry.index("sel.last")
        elif action == "BackSpace":
            if start == 0 and self.index:
                self._select(self.index-1, tail=True)
                entry = self.parts[self.index]
                start = end = len(entry.get())
            start = max(0, start-1)
        elif action == "Delete":
            end += 1
        value = entry.get()[:start] + digits + entry.get()[end:]
        if len(value) > 3 or value and int(value) > 255:
            self.report("每段范围为 0 到 255，按 → 可跳到下一段。")
            return "break"
        self.edited = True
        self.skipped = False
        entry.delete(0, "end")
        entry.insert(0, value)
        entry.icursor(start + len(digits))
        self.report("")
        if digits and self.index < 3 and entry.index("insert") == len(value) and (
                _full(value, self.index) or self.index == 1 and self.parts[0].get() == "172"
                and 16 <= int(value) <= 31):
            self._select(self.index+1)
            self.skipped = True
        return "break"

    def _key(self, event):
        if event.state & (0x0004 | 0x20000):
            return
        if event.keysym in ("Left", "KP_Left", "Right", "KP_Right"):
            return self._select(self.index + (-1 if "Left" in event.keysym else 1))
        if event.keysym in ("BackSpace", "Delete", "KP_Delete"):
            return self._write("", "BackSpace" if event.keysym == "BackSpace" else "Delete")
        ch = unicodedata.normalize("NFKC", event.char)
        if ch in (".", "。", " "):
            if self.skipped:
                self.skipped = False
                return "break"
            return self._select(self.index+1) if self.parts[self.index].get() else "break"
        if ch and ch.isprintable():
            if re.fullmatch("[0-9]", ch):
                return self._write(ch)
            self.report("IPv4 只接受数字、点和空格。")
            return "break"
