#!/usr/bin/python3
"""GNOME AppIndicator topbar HUD for SubAgent Hub. Reads local atomically published state."""
import ctypes as ct
import signal
import sys
import time
from pathlib import Path

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk, Pango

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from state_store import STATE_PATH, current_wave, format_elapsed, is_job_process_alive, read_state

lib = ct.CDLL("libayatana-appindicator3.so.1")
ptr, txt = ct.c_void_p, ct.c_char_p


def api(name, result, *args):
    f = getattr(lib, "app_indicator_" + name)
    f.restype = result
    f.argtypes = args
    return f


new = api("new", ptr, txt, txt, ct.c_int)
set_status = api("set_status", None, ptr, ct.c_int)
set_icon = api("set_icon_full", None, ptr, txt, txt)
set_menu = api("set_menu", None, ptr, ptr)
set_title = api("set_title", None, ptr, txt)


def badge(run, done, total, bad):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    path = STATE_PATH.parent / f"badge-{run}-{done}-{total}-{int(bool(bad))}.svg"
    width = 56 if total < 10 else 68
    ink = "#ffac83" if bad else "#a5f3d8" if not run else "#9cdcff"
    path.write_text(
        f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="18">
    <rect width="{width}" height="18" rx="9" fill="#182634"/>
    <circle cx="9" cy="9" r="8" fill="{ink}"/>
    <g text-anchor="middle" font-family="DejaVu Sans" font-size="12" font-weight="bold">
    <text x="9" y="13.2" fill="#162639">{run}</text>
    <text x="{width/2+7}" y="12.5" fill="#ffffff">{done}/{total}</text></g>
    <rect x="21" y="14.5" width="{width-28}" height="1.8" rx=".9" fill="#435160"/>
    <rect x="21" y="14.5" width="{(width-28)*done/max(1,total):.2f}" height="1.8" rx=".9" fill="{ink}"/>
    </svg>"""
    )
    return str(path).encode()


names = {"running": "运行中", "done": "已完成", "failed": "失败", "canceled": "已取消"}
marks = {"running": "●", "done": "✓", "failed": "!", "canceled": "−"}


def status(j):
    if j.get("status") == "running" and not is_job_process_alive(j):
        return "failed"
    return j.get("status", "failed")


def brief(text, size):
    s = " ".join(str(text or "").split())
    return s if len(s) <= size else s[: size - 1] + "…"


def fmt_usage(j):
    tot = int(j.get("total_tokens") or 0)
    est = int(j.get("est_tokens") or 0)
    cred = float(j.get("credits") or 0.0)
    parts = []
    if tot > 0:
        parts.append(f"{tot/1000:.1f}k tok" if tot >= 1000 else f"{tot} tok")
    elif est > 0:
        parts.append(f"~{est/1000:.1f}k tok" if est >= 1000 else f"~{est} tok")
    if cred > 0:
        parts.append(f"{cred:.2f} cr")
    return " · ".join(parts)


class Monitor:
    def __init__(self):
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.ind = new(b"agy-subagent-hub-monitor", b"view-list-symbolic", 0)
        self.menu = Gtk.Menu()
        self.items = []
        self.key = None
        self.stamp = None
        self.jobs = []
        self.title = self.item("")
        self.title.set_sensitive(False)
        self.menu.append(Gtk.SeparatorMenuItem())
        self.item("查看任务详情", self.open)
        self.menu.show_all()
        set_menu(self.ind, hash(self.menu))
        set_title(self.ind, "SubAgent Hub".encode())
        self.window = None
        self.focus = None
        self.sample()
        self.monitor = Gio.File.new_for_path(str(STATE_PATH.parent)).monitor_directory(
            Gio.FileMonitorFlags.NONE, None
        )
        self.monitor.connect("changed", lambda *_: self.sample())
        GLib.timeout_add_seconds(2, self.tick)

    def item(self, text, cb=None):
        i = Gtk.MenuItem.new_with_label(text)
        if cb:
            i.connect("activate", cb)
        self.menu.append(i)
        return i

    def sample(self):
        try:
            stamp = STATE_PATH.stat().st_mtime_ns
        except OSError:
            stamp = 0
        if stamp != self.stamp:
            self.stamp = stamp
            self.jobs = current_wave(read_state())
            self.render()

    def tick(self):
        self.sample()
        if self.jobs:
            self.render()
        return True

    def render(self):
        jobs = self.jobs
        states = [status(j) for j in jobs]
        run = states.count("running")
        done = states.count("done")
        bad = len(jobs) - run - done
        recent = any(time.time() - (j.get("ended_at") or j.get("started_at") or 0) < 60 for j in jobs)
        label = f"{run}·{done}/{len(jobs)}" + ("!" if bad else "")
        key = (label, bool(run or recent), tuple((j["job_id"], s) for j, s in zip(jobs, states)))
        if key != self.key:
            self.key = key
            self.title.set_label(f"SubAgent Hub    {run} 运行中    {done}/{len(jobs)} 已完成")
            for i in self.items:
                self.menu.remove(i)
            self.items = []
            for n, (j, s) in enumerate(zip(jobs, states)):
                prov = j.get("provider_name") or j.get("backend") or ""
                mdl = j.get("model_display") or j.get("channel") or "subagent"
                head = f"{prov} · {mdl}" if prov else mdl
                i = Gtk.MenuItem.new_with_label(
                    f"{marks.get(s, '•')}  {head}   ·   {names.get(s, s)}\n    {brief(j.get('task_summary'), 34)}"
                )
                i.connect("activate", self.open, j["job_id"])
                self.menu.insert(i, n + 2)
                self.items.append(i)
            if self.items:
                sep = Gtk.SeparatorMenuItem()
                self.menu.insert(sep, 2 + len(self.items))
                self.items.append(sep)
            self.menu.show_all()
            set_icon(self.ind, badge(run, done, len(jobs), bad), label.encode())
            set_status(self.ind, int(bool(run or recent)))
        if self.window:
            self.details()

    def open(self, _item, focus=None):
        self.focus = focus
        if self.window is None:
            self.window = Gtk.Window(title="SubAgent Hub")
            self.window.set_default_size(530, 400)
            self.window.set_border_width(20)
            self.window.connect("destroy", self.closed)
            self.window.connect("key-press-event", lambda w, e: w.close() if e.keyval == 65307 else False)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            self.box.set_margin_end(12)
            scroll.add(self.box)
            self.window.add(scroll)
            self.rows = {}
        self.details()
        self.window.show_all()
        self.window.present()

    def closed(self, *_):
        self.window = None

    def details(self):
        jobs = sorted(self.jobs, key=lambda j: j["job_id"] != self.focus)
        if list(self.rows) != [j["job_id"] for j in jobs]:
            for c in self.box.get_children():
                c.destroy()
            self.rows = {}
            for j in jobs:
                labels = []
                for _ in range(3):
                    l = Gtk.Label(xalign=0)
                    l.set_max_width_chars(54)
                    l.set_line_wrap(True)
                    l.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                    l.set_selectable(True)
                    self.box.pack_start(l, False, False, 0)
                    labels.append(l)
                self.box.pack_start(Gtk.Separator(), False, False, 0)
                self.rows[j["job_id"]] = labels
            self.box.show_all()
        for j in jobs:
            a, b, c = self.rows[j["job_id"]]
            s = status(j)
            duration = format_elapsed(j.get("started_at"), j.get("ended_at"))[1]
            prov = j.get("provider_name") or j.get("backend") or ""
            mdl = j.get("model_display") or j.get("channel") or ""
            title = f"{prov} · {mdl}" if prov else mdl
            u_str = fmt_usage(j)
            u_part = f"  ·  {u_str}" if u_str else ""
            a.set_markup(
                f"<b>{GLib.markup_escape_text(title)}</b>    {names.get(s, s)}  ·  {duration}  ·  "
                + ("只读" if j.get("mode") == "read" else "写入")
                + GLib.markup_escape_text(u_part)
            )
            b.set_text(j.get("task_full") or j.get("task_summary") or "")
            c.set_text(j.get("error") or j.get("result_preview") or j.get("last_line") or "")


if __name__ == "__main__":
    monitor = Monitor()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)
    Gtk.main()
