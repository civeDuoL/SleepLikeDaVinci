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
