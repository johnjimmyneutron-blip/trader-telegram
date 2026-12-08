#!/usr/bin/env python3
"""weekly_pdf.py: haftalik raporun ayrintili PDF'ini cizer.

telegram_notify.py bu dosyayi ayri bir surec olarak calistirir; elle de calisir:

    python weekly_pdf.py --input veri.json --out rapor.pdf

veri.json'u telegram_notify.py hazirlar: hafta sinirlari, kayit satirlari ve endeks
kapanislari. Tek bagimlilik matplotlib'dir; yoksa 3 koduyla cikar ve cagiran taraf
onu kurup yeniden dener. Bu dosya aga baglanmaz ve gizli deger okumaz.

Sayfalar: hafta ozeti, baslangictan beri, gun sonunda acik kalan islemler icin dort
yontem, haftanin butun sinyalleri ve notlar.
"""
import argparse
import datetime
import json
import math
import os
import sys

try:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure
    from matplotlib.font_manager import FontProperties
    from matplotlib.lines import Line2D
    from matplotlib.patches import FancyBboxPatch, PathPatch, Rectangle
    from matplotlib.path import Path
    from matplotlib.ticker import FuncFormatter, MaxNLocator
except ImportError as e:            # the caller installs matplotlib and runs this again
    sys.stderr.write("matplotlib yok: %s\n" % e)
    sys.exit(3)

# A4 in inches, and the type and colour roles used on every page
PW, PH = 8.27, 11.69
ML, MR, MT, MB = 0.7, 0.7, 0.85, 0.8
CW = PW - ML - MR
FONT = "DejaVu Sans"                # ships inside matplotlib: Turkish letters render the same everywhere
INK, INK2 = "#191919", "#666666"    # primary and secondary text
GRID, AXIS, PLANE = "#e7e7e7", "#c2c2c2", "#f9f9f9"
BLUE, ORANGE, RED = "#257de0", "#f47230", "#ec4647"   # series 1, series 2; blue/red also mark above/below zero

DAYS = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
          "Ekim", "Kasım", "Aralık"]
OUTCOME = {"hedef": "hedef", "stop": "stop", "kapanış": "gün sonu"}
INDEX_NAMES = {"SPY": "S&P 500", "QQQ": "Nasdaq 100", "DIA": "Dow Jones", "IWM": "Russell 2000"}
DASH = "–"


# ---------- numbers and dates, written the Turkish way ----------

def num(x, nd=2, sign=False):
    x = round(float(x), nd)
    if x == 0:
        x = 0.0                     # never "-0,00"
    s = ("%+.*f" if sign else "%.*f") % (nd, x)
    return s.replace(".", ",").replace("-", "−")


def rr(x, unit=""):
    return DASH if x is None else num(x, 2, True) + unit


def pc(x):
    return DASH if x is None else num(x * 100, 2, True) + "%"


def win(x):
    return DASH if x is None else "%%%d" % x


def price(x):
    return "{:,.2f}".format(float(x)).replace(",", "X").replace(".", ",").replace("X", ".")


def usd(x):
    return "{:+,.0f}".format(x).replace(",", ".").replace("-", "−") + " $"


def val(r, key):
    v = r.get(key)
    return None if v in ("", None) else float(v)


def day(iso):
    return datetime.date.fromisoformat(iso)


def day_label(iso):
    d = day(iso)
    return "%s %02d.%02d" % (DAYS[d.weekday()], d.day, d.month)


def span_label(d0, d1):
    """30 Kasım – 4 Aralık 2026"""
    if (d0.year, d0.month) == (d1.year, d1.month):
        return "%d – %d %s %d" % (d0.day, d1.day, MONTHS[d1.month - 1], d1.year)
    if d0.year == d1.year:
        return "%d %s – %d %s %d" % (d0.day, MONTHS[d0.month - 1], d1.day, MONTHS[d1.month - 1], d1.year)
    return "%d %s %d – %d %s %d" % (d0.day, MONTHS[d0.month - 1], d0.year, d1.day, MONTHS[d1.month - 1], d1.year)


def week_label(monday):
    fri = monday + datetime.timedelta(days=4)
    if monday.month == fri.month:
        return "%02d–%02d.%02d" % (monday.day, fri.day, fri.month)
    return "%02d.%02d–%02d.%02d" % (monday.day, monday.month, fri.day, fri.month)


# ---------- the statistics ----------

def stat(rows, key="r"):
    xs = [float(r[key]) for r in rows if r.get(key) not in ("", None)]
    if not xs:
        return {"n": 0, "sum": None, "avg": None, "win": None}
    return {"n": len(xs), "sum": sum(xs), "avg": sum(xs) / len(xs),
            "win": sum(1 for x in xs if x > 0) * 100 // len(xs)}


def first_n(rows, n=3):
    """The first n signals of each day (by signal time, then symbol)."""
    by = {}
    for r in rows:
        by.setdefault(r["date"], []).append(r)
    out = []
    for d in by:
        out += sorted(by[d], key=lambda r: (r.get("signal_min", 0), r["symbol"]))[:n]
    return out


def index_return(index, sym, d0, d1):
    """Close on the last trading day in [d0, d1] against the last close before d0."""
    s = index.get(sym) or {}
    before = [d for d in s if d < d0]
    upto = [d for d in s if d0 <= d <= d1]
    if not before or not upto:
        return None
    return s[max(upto)] / s[max(before)] - 1


# ---------- page layout: a cursor that moves down an A4 page ----------

def esc(s):
    return str(s).replace("$", r"\$")       # a pair of bare dollars would start matplotlib's math mode


class Doc:
    def __init__(self, running_head):
        self.pages = []
        self.running_head = running_head
        self._meas = FigureCanvasAgg(Figure(dpi=72)).get_renderer()   # at 72 dpi a pixel is a point
        self._props = {}
        self.new_page()

    def new_page(self):
        fig = Figure(figsize=(PW, PH))
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(0, PW)
        ax.set_ylim(0, PH)
        ax.set_axis_off()
        ax.set_autoscale_on(False)
        self.fig, self.ax = fig, ax
        self.pages.append(fig)
        self.y = PH - MT

    def need(self, h):
        """Start a new page unless h inches still fit."""
        if self.y - h < MB:
            self.new_page()
            return True
        return False

    def gap(self, h):
        self.y -= h

    def text(self, x, y, s, size=9.0, color=INK, bold=False, ha="left", va="baseline"):
        self.ax.text(x, y, esc(s), fontsize=size, color=color, fontweight="bold" if bold else "normal",
                     ha=ha, va=va, fontfamily=FONT)

    def rule(self, x0, x1, y, color=GRID, lw=0.5):
        self.ax.add_line(Line2D([x0, x1], [y, y], color=color, linewidth=lw, solid_capstyle="butt"))

    def width(self, s, size, bold=False):
        key = (size, bold)
        if key not in self._props:
            self._props[key] = FontProperties(family=FONT, size=size, weight="bold" if bold else "normal")
        w, _, _ = self._meas.get_text_width_height_descent(str(s), self._props[key], ismath=False)
        return w / 72.0

    def fit(self, s, size, width, bold=False):
        s = str(s)
        if self.width(s, size, bold) <= width:
            return s
        while len(s) > 1 and self.width(s + "…", size, bold) > width:
            s = s[:-1]
        return s + "…"

    def wrap(self, s, size, width, bold=False):
        lines, cur = [], ""
        for word in str(s).split():
            trial = (cur + " " + word).strip()
            if cur and self.width(trial, size, bold) > width:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        if cur:
            lines.append(cur)
        return lines

    def para(self, s, size=8.5, color=INK2, width=None, bullet=None, after=0.08):
        width = width or CW
        indent = 0.14 if bullet else 0.0
        lines = self.wrap(s, size, width - indent)
        lh = size * 1.42 / 72.0
        self.need(lh * len(lines))
        for i, ln in enumerate(lines):
            base = self.y - size * 0.95 / 72.0
            if bullet and i == 0:
                self.text(ML, base, bullet, size, color)
            self.text(ML + indent, base, ln, size, color)
            self.y -= lh
        self.y -= after

    def title(self, s, sub, right):
        self.text(ML, self.y - 0.3, s, 21, INK, True)
        self.text(PW - MR, self.y - 0.1, right, 7.5, INK2, ha="right")
        self.y -= 0.56
        self.text(ML, self.y, sub, 10.5, INK2)
        self.y -= 0.14
        self.rule(ML, PW - MR, self.y, AXIS, 0.75)
        self.y -= 0.2

    def h2(self, s, sub=None, keep=1.0):
        """A section heading; `keep` inches must fit under it or the section starts a new page."""
        self.need(keep + 0.45)
        self.y -= 0.24
        self.text(ML, self.y, s, 12.5, INK, True)
        self.y -= 0.1
        if sub:
            self.para(sub, 8.5, INK2, after=0.0)
        self.y -= 0.08

    def h3(self, s, sub=None):
        self.y -= 0.17
        self.text(ML, self.y, s, 9.5, INK, True)
        if sub:
            self.text(ML + self.width(s, 9.5, True) + 0.1, self.y, sub, 8, INK2)
        self.y -= 0.1

    def tiles(self, items):
        """A row of stat tiles: (label, value, small line under the value)."""
        n, gap, h = len(items), 0.14, 0.98
        w = (CW - gap * (n - 1)) / n
        self.need(h + 0.1)
        y0 = self.y - h
        for i, (label, value, sub) in enumerate(items):
            x0 = ML + i * (w + gap)
            self.ax.add_patch(FancyBboxPatch((x0, y0), w, h, boxstyle="round,pad=0,rounding_size=0.07",
                                             facecolor="white", edgecolor=GRID, linewidth=0.8))
            self.text(x0 + 0.14, y0 + h - 0.25, label, 8, INK2)
            self.text(x0 + 0.14, y0 + h - 0.6, value, 17, INK, True)
            if sub:
                self.text(x0 + 0.14, y0 + 0.14, self.fit(sub, 7.5, w - 0.24), 7.5, INK2)
        self.y = y0 - 0.12

    def table(self, cols, rows, size=8.0, row_h=0.215, groups=None, cont=None):
        """cols: [(title, width in inches, "l" | "r" | "c")].
        rows: [(kind, cells)]: "row", "total" (bold, ruled above) or "group" (one cell across the table).
        groups: [(title, first column, last column)] printed above the column titles.
        cont: a line repeated on top of every continuation page."""
        xs = [ML]
        for _, w, _ in cols:
            xs.append(xs[-1] + w)
        x_end, pad = xs[-1], 0.05

        def base(y_bot, fs):
            return y_bot + (row_h - 0.72 * fs / 72.0) / 2.0

        def cell(i, s, y_bot, bold=False, color=INK, fs=size):
            _, w, align = cols[i]
            if align == "l":
                s = self.fit(s, fs, w - 2 * pad, bold)          # a long name is cut with an ellipsis
            else:                                               # a number is never cut: it is set smaller
                while fs > size - 2.5 and self.width(s, fs, bold) > w - pad:
                    fs -= 0.5
            if align == "r":
                self.text(xs[i + 1] - pad, base(y_bot, fs), s, fs, color, bold, "right")
            elif align == "c":
                self.text((xs[i] + xs[i + 1]) / 2.0, base(y_bot, fs), s, fs, color, bold, "center")
            else:
                self.text(xs[i] + pad, base(y_bot, fs), s, fs, color, bold)

        def header():
            if groups:
                self.y -= row_h
                for gtitle, a, b in groups:
                    self.text((xs[a] + xs[b + 1]) / 2.0 + 0.1, base(self.y, size - 0.5), gtitle, size - 0.5, INK2,
                              ha="center")
                    self.rule(xs[a] + 0.2, xs[b + 1], self.y, AXIS, 0.5)
            self.y -= row_h
            for i, (ctitle, _, _) in enumerate(cols):
                cell(i, ctitle, self.y, color=INK2, fs=size - 0.5)
            self.rule(ML, x_end, self.y, AXIS, 0.75)

        self.need(row_h * ((2 if groups else 1) + min(len(rows), 2)) + 0.05)
        header()
        for k, (kind, cells) in enumerate(rows):
            lines_needed = 2 if kind == "group" else 1      # a day heading never ends a page
            if self.y - row_h * lines_needed < MB:
                self.new_page()
                if cont:
                    self.text(ML, self.y - 0.12, cont, 8.5, INK2)
                    self.y -= 0.26
                header()
            self.y -= row_h
            if kind == "group":
                self.ax.add_patch(Rectangle((ML, self.y), x_end - ML, row_h, facecolor=PLANE, edgecolor="none"))
                self.text(ML + pad, base(self.y, size), cells[0], size, INK, True)
                self.rule(ML, x_end, self.y, GRID, 0.5)
            else:
                bold = kind == "total"
                if bold:
                    self.rule(ML, x_end, self.y + row_h, AXIS, 0.75)
                for i, s in enumerate(cells):
                    cell(i, s, self.y, bold)
                if not bold:
                    self.rule(ML, x_end, self.y, GRID, 0.5)
        self.y -= 0.14

    def chart(self, h, left=0.0, right=0.0, band=0.0):
        """Reserve h inches for a plot and return its axes. `band` inches at the bottom of that
        space stay free for the x-axis labels, so they never run into what follows."""
        self.need(h)
        y0 = self.y - h
        ax = self.fig.add_axes([(ML + left) / PW, (y0 + band) / PH, (CW - left - right) / PW, (h - band) / PH])
        ax.set_facecolor("none")
        self.y = y0 - 0.12
        return ax

    def save(self, out, meta, footer):
        n = len(self.pages)
        for i, fig in enumerate(self.pages, 1):
            ax = fig.axes[0]
            ax.add_line(Line2D([ML, PW - MR], [MB - 0.22, MB - 0.22], color=GRID, linewidth=0.5))
            ax.text(ML, MB - 0.4, esc(footer), fontsize=7, color=INK2, fontfamily=FONT)
            ax.text(PW - MR, MB - 0.4, "%d / %d" % (i, n), fontsize=7, color=INK2, ha="right", fontfamily=FONT)
            if i > 1:
                ax.text(ML, PH - MT + 0.3, esc(self.running_head), fontsize=7, color=INK2, fontfamily=FONT)
        with PdfPages(out, metadata=meta) as pdf:
            for fig in self.pages:
                pdf.savefig(fig)
        return n


# ---------- the three plots ----------

def axes_points(ax):
    pos = ax.get_position()
    fw, fh = ax.figure.get_size_inches()
    return pos.width * fw * 72.0, pos.height * fh * 72.0


def bar_path(a0, a1, b0, b1, ra, rb, horizontal=False):
    """A bar that grows from the baseline b0 to its data end b1, square at the baseline and
    rounded at the data end. a0..a1 is its thickness; ra and rb are the corner radii along each axis."""
    sgn = 1.0 if b1 >= b0 else -1.0
    rb = min(rb, abs(b1 - b0))
    ra = min(ra, (a1 - a0) / 2.0)
    pts = [(a0, b0), (a0, b1 - sgn * rb), (a0, b1), (a0 + ra, b1), (a1 - ra, b1), (a1, b1),
           (a1, b1 - sgn * rb), (a1, b0), (a0, b0)]
    if horizontal:
        pts = [(b, a) for a, b in pts]
    codes = [Path.MOVETO, Path.LINETO, Path.CURVE3, Path.CURVE3, Path.LINETO, Path.CURVE3, Path.CURVE3,
             Path.LINETO, Path.CLOSEPOLY]
    return Path(pts, codes)


def bare(ax):
    for s in ax.spines.values():
        s.set_visible(False)


def chart_days(ax, labels, values):
    """One column per trading day, growing from zero; every column carries its value, so no y axis."""
    n = len(values)
    w_pt, h_pt = axes_points(ax)
    lo, hi = min(0.0, min(values)), max(0.0, max(values))
    span = (hi - lo) or 1.0
    room = span * 17.0 / max(h_pt - 34.0, 1.0)             # 17pt above and below for the value labels
    ax.set_xlim(-0.5, n - 0.5)
    ax.set_ylim(lo - room, hi + room)
    slot = w_pt / n
    bw = min(18.0, slot * 0.6) / slot                      # never thicker than 18pt (24px)
    y0, y1 = ax.get_ylim()
    xpt, ypt = n / w_pt, (y1 - y0) / h_pt
    for i, v in enumerate(values):
        if v:
            ax.add_patch(PathPatch(bar_path(i - bw / 2, i + bw / 2, 0.0, v, 3 * xpt, 3 * ypt),
                                   facecolor=BLUE if v > 0 else RED, edgecolor="none", zorder=2))
        ax.annotate(esc(rr(v, "R")), (i, v), xytext=(0, 4 if v >= 0 else -4), textcoords="offset points",
                    ha="center", va="bottom" if v >= 0 else "top", fontsize=8, color=INK, fontfamily=FONT)
    ax.axhline(0, color=AXIS, linewidth=0.75, zorder=3)
    ax.set_xticks(range(n))
    ax.set_xticklabels(labels, fontfamily=FONT)
    ax.set_yticks([])
    ax.tick_params(axis="x", length=0, labelsize=8, colors=INK2, pad=5)
    bare(ax)


def chart_lines(ax, labels, series):
    """Cumulative R, one point per trading day. series: [(name, values, colour)], named at the line ends."""
    n = len(labels)
    w_pt, h_pt = axes_points(ax)
    allv = [v for _, vals, _ in series for v in vals] + [0.0]
    lo, hi = min(allv), max(allv)
    span = (hi - lo) or 1.0
    ax.set_xlim(-0.35, max(n - 1, 1) + 0.35)
    ax.set_ylim(lo - 0.08 * span, hi + 0.1 * span)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 2.5, 5, 10]))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: "0" if abs(v) < 1e-9 else num(v, 0, True)))
    ax.grid(axis="y", color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.axhline(0, color=AXIS, linewidth=0.75, zorder=1)
    for _, vals, color in series:
        if n > 1:
            ax.plot(range(n), vals, color=color, linewidth=1.7, solid_joinstyle="round",
                    solid_capstyle="round", zorder=3)
        ax.plot([n - 1], [vals[-1]], marker="o", markersize=7, markerfacecolor=color, markeredgecolor="white",
                markeredgewidth=1.5, linestyle="none", zorder=4, clip_on=False)
    # names at the line ends; ends that would collide are pushed apart and tied back with a leader line
    y0, y1 = ax.get_ylim()
    x0, x1 = ax.get_xlim()
    ypt, xpt = (y1 - y0) / h_pt, (x1 - x0) / w_pt
    ends = sorted((vals[-1], name) for name, vals, _ in series)
    spots = [v for v, _ in ends]
    for i in range(1, len(spots)):
        spots[i] = max(spots[i], spots[i - 1] + 11.5 * ypt)
    for (v, name), y in zip(ends, spots):
        if abs(y - v) > 0.5 * ypt:
            ax.add_line(Line2D([n - 1 + 6 * xpt, n - 1 + 13 * xpt], [v, y], color=AXIS, linewidth=0.6,
                               clip_on=False))
        ax.annotate(esc("%s  %s" % (name, rr(v, "R"))), (n - 1, y), xytext=(16, 0), textcoords="offset points",
                    ha="left", va="center", fontsize=8, color=INK, fontfamily=FONT, annotation_clip=False)
    step = max(1, int(math.ceil(n / 8.0)))
    ticks = list(range(n - 1, -1, -step))[::-1]
    ax.set_xticks(ticks)
    ax.set_xticklabels([labels[i] for i in ticks], fontfamily=FONT)
    ax.tick_params(axis="both", length=0, labelsize=7.5, colors=INK2, pad=4)
    for lab in ax.get_yticklabels():
        lab.set_fontfamily(FONT)
    bare(ax)


def chart_rows(ax, names, values):
    """One horizontal bar per name, growing from zero, the value at its tip."""
    n = len(values)
    w_pt, h_pt = axes_points(ax)
    lo, hi = min(0.0, min(values)), max(0.0, max(values))
    span = (hi - lo) or 1.0
    room = span * 48.0 / max(w_pt - 96.0, 1.0)             # 48pt beside each tip for its value
    ax.set_xlim(lo - (room if lo < 0 else 0.0), hi + (room if hi > 0 else room * 0.2))
    ax.set_ylim(-0.5, n - 0.5)
    slot = h_pt / n
    bh = min(14.0, slot * 0.6) / slot
    x0, x1 = ax.get_xlim()
    xpt, ypt = (x1 - x0) / w_pt, n / h_pt
    for i, v in enumerate(values):
        y = n - 1 - i
        if v:
            ax.add_patch(PathPatch(bar_path(y - bh / 2, y + bh / 2, 0.0, v, 3 * ypt, 3 * xpt, horizontal=True),
                                   facecolor=BLUE if v > 0 else RED, edgecolor="none", zorder=2))
        ax.annotate(esc(rr(v, "R")), (v, y), xytext=(5 if v >= 0 else -5, 0), textcoords="offset points",
                    ha="left" if v >= 0 else "right", va="center", fontsize=8, color=INK, fontfamily=FONT)
    ax.axvline(0, color=AXIS, linewidth=0.75, zorder=3)
    ax.set_yticks([n - 1 - i for i in range(n)])
    ax.set_yticklabels(names, fontfamily=FONT)
    ax.set_xticks([])
    ax.tick_params(axis="y", length=0, labelsize=8.5, colors=INK, pad=8)
    bare(ax)


# ---------- the report ----------

def selection_rows(rows, usd_per_r, with_usd=True):
    def line(label, subset):
        s = stat(subset)
        cells = [label, str(s["n"]), rr(s["avg"]), win(s["win"]), rr(s["sum"])]
        if with_usd:
            cells.append(DASH if s["sum"] is None else usd(s["sum"] * usd_per_r))
        return ("row", cells)
    return [line("Tüm sinyaller", rows),
            line("Günün ilk 3 sinyali", first_n(rows)),
            line("Filtreyi geçenler (✓)", [r for r in rows if r.get("filter") == "1"]),
            line("Filtreyi geçmeyenler", [r for r in rows if r.get("filter") != "1"])]


def build(data, out):
    ws, we = day(data["week_start"]), day(data["week_end"])
    usd_per_r = float(data.get("r_dollars", 50))
    index = data.get("index") or {}
    syms = list(index)[:2]
    rows = sorted((r for r in data["rows"] if r.get("r") not in ("", None) and r["date"] <= data["week_end"]),
                  key=lambda r: (r["date"], r.get("signal_min", 0), r["symbol"]))
    wk = [r for r in rows if data["week_start"] <= r["date"]]
    prev0 = (ws - datetime.timedelta(days=7)).isoformat()
    prev = [r for r in rows if prev0 <= r["date"] < data["week_start"]]
    span = span_label(ws, we - datetime.timedelta(days=2))
    head = "Haftalık rapor · %s" % span
    doc = Doc(head)

    # ----- page 1: the week -----
    doc.title("Haftalık rapor", "%s · %d. hafta" % (span, ws.isocalendar()[1]),
              "Hazırlanma: %s" % " ".join(x for x in (data.get("generated"), data.get("time_label")) if x))
    doc.para("Açılış aralığı kırılımı sinyallerinin sanal kaydı. Her sinyal, sinyal fiyatından alınmış ve aynı gün "
             "kapatılmış sayılır: önce stop −1R, önce hedef +2R, ikisi de gelmezse gün sonu kapanışı. "
             "R, işlem başına riskin katıdır.", after=0.12)
    if not wk:
        doc.para("Bu hafta sonuçlanmış sinyal yok.", 10, INK)
    else:
        s, p = stat(wk), stat(prev)

        def before(text):
            return "önceki hafta %s" % text if p["n"] else None
        doc.tiles([("Sinyal", str(s["n"]), before(str(p["n"]))),
                   ("Ortalama", rr(s["avg"], "R"), before(rr(p["avg"], "R"))),
                   ("Kazanan", win(s["win"]), before(win(p["win"]))),
                   ("Toplam", rr(s["sum"], "R"), "≈ %s (1R = %s $)" % (usd(s["sum"] * usd_per_r), num(usd_per_r, 0)))])

        doc.h2("Seçime göre sonuç")
        doc.table([("Seçim", 2.6, "l"), ("İşlem", 0.75, "r"), ("Ort. R", 0.9, "r"), ("Kazanan", 0.9, "r"),
                   ("Toplam R", 0.95, "r"), ("≈ $", 0.77, "r")], selection_rows(wk, usd_per_r))

        days = sorted(set(r["date"] for r in wk))
        doc.h2("Gün gün", keep=4.0 if len(days) > 1 else 1.2)
        if len(days) > 1:               # one day is one number: the table below already shows it
            doc.h3("Günün toplam R'si", "tüm sinyaller")
            chart_days(doc.chart(2.0, band=0.3), [day_label(d) for d in days],
                       [stat([r for r in wk if r["date"] == d])["sum"] for d in days])
        cols = [("Gün", 1.25, "l"), ("Sinyal", 0.55, "r"), ("Hedef", 0.55, "r"), ("Stop", 0.5, "r"),
                ("Gün sonu", 0.7, "r"), ("Toplam R", 0.75, "r"), ("Ort. R", 0.65, "r"), ("İlk 3", 0.62, "r")]
        cols += [(sym, 0.65, "r") for sym in syms] + [("", 0.65, "r")] * (2 - len(syms))

        def day_row(kind, label, subset, d0, d1):
            st = stat(subset)
            c = {"hedef": 0, "stop": 0, "kapanış": 0}
            for r in subset:
                c[r.get("outcome")] = c.get(r.get("outcome"), 0) + 1
            cells = [label, str(st["n"]), str(c["hedef"]), str(c["stop"]), str(c["kapanış"]), rr(st["sum"]),
                     rr(st["avg"]), rr(stat(first_n(subset))["sum"])]
            cells += [pc(index_return(index, sym, d0, d1)) for sym in syms] + [""] * (2 - len(syms))
            return (kind, cells)
        trows = [day_row("row", day_label(d), [r for r in wk if r["date"] == d], d, d) for d in days]
        trows.append(day_row("total", "Hafta", wk, data["week_start"], data["week_end"]))
        doc.table(cols, trows)
        note = "İlk 3: o günün ilk üç sinyalinin toplam R'si."
        if syms:
            note += " %s: bu fonların aynı dönemdeki değişimi." % " ve ".join(
                "%s (%s)" % (sym, INDEX_NAMES[sym]) if sym in INDEX_NAMES else sym for sym in syms)
        else:
            note += " Endeks verisi alınamadığı için karşılaştırma sütunları boş."
        doc.para(note, 7.5)

    if not rows:
        return doc.save(out, {"Title": head, "Creator": "trader-telegram"}, FOOTER)

    # ----- page 2: since the first record -----
    doc.new_page()
    all_days = sorted(set(r["date"] for r in rows))
    first = day(all_days[0])
    doc.h2("Başlangıçtan beri", "İlk kayıt %d %s %d; bu haftanın sonuna kadar %d işlem günü." % (
        first.day, MONTHS[first.month - 1], first.year, len(all_days)), keep=3.5)
    s = stat(rows)
    doc.tiles([("Sinyal", str(s["n"]), "%d işlem günü" % len(all_days)),
               ("Ortalama", rr(s["avg"], "R"), "işlem başına"),
               ("Kazanan", win(s["win"]), "artıda biten işlemler"),
               ("Toplam", rr(s["sum"], "R"), "≈ %s" % usd(s["sum"] * usd_per_r))])
    f3 = first_n(rows)
    cum_all, cum_f3, a, b = [], [], 0.0, 0.0
    for d in all_days:
        a += sum(float(r["r"]) for r in rows if r["date"] == d)
        b += sum(float(r["r"]) for r in f3 if r["date"] == d)
        cum_all.append(a)
        cum_f3.append(b)
    doc.h3("Kümülatif R", "gün gün birikimli toplam")
    doc.gap(0.05)
    chart_lines(doc.chart(2.6, left=0.3, right=1.75, band=0.28), ["%02d.%02d" % (day(d).day, day(d).month) for d in all_days],
                [("Tüm sinyaller", cum_all, BLUE), ("Günün ilk 3'ü", cum_f3, ORANGE)])
    doc.gap(0.1)

    doc.h2("Hafta hafta", keep=1.2)
    weeks = {}
    for r in rows:
        d = day(r["date"])
        weeks.setdefault(d - datetime.timedelta(days=d.weekday()), []).append(r)
    cols = [("Hafta", 1.1, "l"), ("Gün", 0.4, "r"), ("Sinyal", 0.55, "r"), ("Toplam R", 0.72, "r"),
            ("Ort. R", 0.6, "r"), ("Kazanan", 0.65, "r"), ("İlk 3", 0.7, "r"), ("Kümülatif", 0.76, "r")]
    cols += [(sym, 0.7, "r") for sym in syms[:1]] + [(sym, 0.69, "r") for sym in syms[1:]]
    cols += [("", 0.7, "r"), ("", 0.69, "r")][len(syms):]

    def week_row(kind, label, subset, cum, d0, d1):
        st = stat(subset)
        cells = [label, str(len(set(r["date"] for r in subset))), str(st["n"]), rr(st["sum"]), rr(st["avg"]),
                 win(st["win"]), rr(stat(first_n(subset))["sum"]), rr(cum)]
        cells += [pc(index_return(index, sym, d0, d1)) for sym in syms] + [""] * (2 - len(syms))
        return (kind, cells)
    mondays = sorted(weeks)
    trows, cum, shown = [], 0.0, mondays
    if len(mondays) > 16:                                   # a long history: fold the oldest weeks into one row
        old, shown = mondays[:-15], mondays[-15:]
        folded = [r for m in old for r in weeks[m]]
        cum = stat(folded)["sum"]
        trows.append(week_row("row", "Önceki %d hafta" % len(old), folded, cum, old[0].isoformat(),
                              (old[-1] + datetime.timedelta(days=6)).isoformat()))
    for m in shown:
        cum += stat(weeks[m])["sum"]
        trows.append(week_row("row", week_label(m), weeks[m], cum, m.isoformat(),
                              (m + datetime.timedelta(days=6)).isoformat()))
    trows.append(week_row("total", "Toplam", rows, cum, all_days[0], data["week_end"]))
    doc.table(cols, trows)

    doc.h2("Seçime ve piyasa gününe göre", keep=1.6)
    trows = selection_rows(rows, usd_per_r)
    if syms:
        up, down = [], []
        for d in all_days:
            v = index_return(index, syms[0], d, d)
            if v is not None:
                (up if v > 0 else down).extend(r for r in rows if r["date"] == d)
        for label, subset in (("%s'nin yükseldiği günler" % syms[0], up), ("%s'nin düştüğü günler" % syms[0], down)):
            st = stat(subset)
            trows.append(("row", [label, str(st["n"]), rr(st["avg"]), win(st["win"]), rr(st["sum"]),
                                  DASH if st["sum"] is None else usd(st["sum"] * usd_per_r)]))
    doc.table([("Seçim", 2.6, "l"), ("İşlem", 0.75, "r"), ("Ort. R", 0.9, "r"), ("Kazanan", 0.9, "r"),
               ("Toplam R", 0.95, "r"), ("≈ $", 0.77, "r")], trows)

    # ----- page 3: four ways out for trades still open at the bell -----
    held = [r for r in rows if r.get("outcome") == "kapanış"]
    if held:
        if doc.y - MB < 5.0:            # the section runs on only where most of it still fits
            doc.new_page()
        doc.h2("Gün sonunda açık kalan işlemler: dört çıkış yöntemi",
               "Gün içinde stop'a da hedefe de ulaşmayan işlemler için dört yöntem yan yana izleniyor. "
               "Hepsinde giriş ve ilk stop aynıdır.", keep=2.5)
        held_wk = [r for r in held if data["week_start"] <= r["date"]]
        methods = [("Gün içi kapanış", "r", None),
                   ("2R hedefle bekleme", "swing_r", "swing_outcome"),
                   ("Sabit stop, hedefsiz", "hold_r", "hold_status"),
                   ("Takip eden stop", "trail_r", "trail_status")]
        trows = []
        for label, key, status in methods:
            a, b = stat(held_wk, key), stat(held, key)
            if status == "swing_outcome":
                still = sum(1 for r in held if r.get("swing_r") in ("", None))
            elif status:
                still = sum(1 for r in held if r.get(status) == "açık")
            else:
                still = None
            trows.append(("row", [label, str(a["n"]), rr(a["sum"]), rr(a["avg"]), str(b["n"]), rr(b["sum"]),
                                  rr(b["avg"]), DASH if still is None else str(still)]))
        doc.table([("Yöntem", 2.0, "l"), ("İşlem", 0.6, "r"), ("Toplam R", 0.8, "r"), ("Ort. R", 0.7, "r"),
                   ("İşlem", 0.6, "r"), ("Toplam R", 0.8, "r"), ("Ort. R", 0.7, "r"), ("Açık", 0.67, "r")],
                  trows, groups=[("Bu haftanın sinyalleri", 1, 3), ("Başlangıçtan beri", 4, 7)])
        for bullet in (
                "2R hedefle bekleme: aynı stop ve 2R hedefle en çok 5 seans daha. Açık sütunu henüz sonuçlanmayanları "
                "sayar; bunlar toplama girmez.",
                "Sabit stop, hedefsiz: ilk stop'a değene kadar tutulur.",
                "Takip eden stop: fiyat +1R'ye ulaşınca stop girişe çekilir, sonra ulaşılan en yüksek fiyatın 2R "
                "altını izler.",
                "Açık işlemler son kapanış fiyatıyla değerlenir. Fiyat stop'un altında açılırsa çıkış açılış "
                "fiyatındandır; bu yüzden kayıp −1R'den büyük olabilir."):
            doc.para(bullet, 8, INK2, bullet="•", after=0.02)
        common = [r for r in held if all(r.get(k) not in ("", None) for _, k, _ in methods)]
        if common:
            doc.gap(0.1)
            doc.h3("Aynı işlemlerde toplam R",
                   "dört yöntemin de sonucu olan %d işlem, başlangıçtan beri" % len(common))
            doc.gap(0.04)
            chart_rows(doc.chart(1.45, left=1.55, right=0.4), [m[0] for m in methods],
                       [stat(common, m[1])["sum"] for m in methods])
        opened = [r for r in held if r.get("trail_status") == "açık"]
        if opened:
            doc.h2("Takip eden stop'ta hâlâ açık olanlar", keep=0.9)
            doc.table([("Sinyal günü", 1.05, "l"), ("Hisse", 0.8, "l"), ("Giriş", 0.95, "r"), ("İlk stop", 0.95, "r"),
                       ("Takip stop", 0.95, "r"), ("En yüksek R", 1.0, "r"), ("Şimdiki R", 1.17, "r")],
                      [("row", [day_label(r["date"]), r["symbol"], price(r["entry"]), price(r["stop"]),
                                DASH if val(r, "trail_stop") is None else price(r["trail_stop"]),
                                rr(val(r, "trail_max_r")), rr(val(r, "trail_r"))]) for r in opened],
                      cont="Takip eden stop'ta hâlâ açık olanlar (devam)")

    # ----- the week's signals, one row each -----
    if wk:
        doc.new_page()
        doc.h2("Haftanın sinyalleri",
               "Saat sütunu %s. ✓: filtreyi geçti. Son dört sütun yalnızca gün sonunda açık kalan işlemler "
               "için yazılır ve R cinsindendir: \"açık\" pozisyon hâlâ açık, \"sürüyor\" 5 seans henüz dolmadı "
               "demektir." % ("Türkiye saatidir" if data.get("time_label") == "Türkiye saati" else "yerel saattir"),
               keep=1.0)
        cols = [("Saat", 0.42, "l"), ("Hisse", 0.5, "l"), ("Giriş", 0.6, "r"), ("Stop", 0.6, "r"),
                ("Hedef", 0.6, "r"), ("Sonuç", 0.62, "l"), ("R", 0.43, "r"), ("✓", 0.22, "c"),
                ("2R hedefle", 0.8, "r"), ("Sabit stop", 0.8, "r"), ("Takip stop", 0.8, "r"), ("En yük.", 0.48, "r")]

        def waiting(r, key, status_key):
            v = val(r, key)
            if v is None:
                return ""
            return rr(v) + (" açık" if r.get(status_key) == "açık" else "")
        trows = []
        for d in sorted(set(r["date"] for r in wk)):
            sub = [r for r in wk if r["date"] == d]
            st = stat(sub)
            trows.append(("group", ["%s · %d sinyal · toplam %s" % (day_label(d), st["n"], rr(st["sum"], "R"))]))
            for r in sub:
                is_held = r.get("outcome") == "kapanış"
                if not is_held:
                    swing = ""
                elif val(r, "swing_r") is None:
                    swing = "sürüyor"
                else:
                    how = r.get("swing_outcome") or ""
                    swing = "%s %s" % ("5 seans" if how == "açık" else how, rr(val(r, "swing_r")))
                trows.append(("row", [
                    r.get("local_time") or r.get("signal_time", ""), r["symbol"], price(r["entry"]),
                    price(r["stop"]), price(r["target"]), OUTCOME.get(r.get("outcome"), r.get("outcome", "")),
                    rr(val(r, "r")), "✓" if r.get("filter") == "1" else "", swing.strip(),
                    waiting(r, "hold_r", "hold_status") if is_held else "",
                    waiting(r, "trail_r", "trail_status") if is_held else "",
                    rr(val(r, "trail_max_r")) if is_held and val(r, "trail_max_r") is not None else ""]))
        doc.table(cols, trows, size=7.0, row_h=0.172, cont="Haftanın sinyalleri (devam)")

    # ----- notes -----
    doc.h2("Notlar", keep=1.9)
    for bullet in (
            "Bu bir sanal kayıttır; hiçbir emir verilmemiştir. Giriş, sinyal mumu kapandıktan sonra sinyal "
            "fiyatından sayılır.",
            "Gün içi sonuç: stop ve hedef aynı 5 dakikalık mumdaysa stop sayılır; ikisi de gelmezse New York "
            "saatiyle 15:55 kapanışı kullanılır.",
            "1R, işlem başına risktir (giriş − stop). Dolar karşılıkları 1R = %s $ varsayımıyla verilmiştir."
            % num(usd_per_r, 0),
            "Filtre (✓): sinyal anındaki simülasyon ortalaması ile son 59 günün geçmiş ortalaması birlikte artıdaysa.",
            "Bekleme yöntemlerinin sonuçları, raporun hazırlandığı andaki son kapanışa göredir.",
            "Komisyon ve kayma dahil değildir. Fiyat verisi ücretsiz kaynaktan (Yahoo) gelir ve gecikmeli olabilir. "
            "Yatırım tavsiyesi değildir."):
        doc.para(bullet, 8, INK2, bullet="•", after=0.02)
    return doc.save(out, {"Title": head, "Creator": "trader-telegram"}, FOOTER)


FOOTER = "Sanal kayıt; komisyon ve kayma dahil değildir. Yatırım tavsiyesi değildir."


def main():
    ap = argparse.ArgumentParser(description="haftalık rapor PDF'i")
    ap.add_argument("--input", required=True, help="telegram_notify.py'nin hazırladığı JSON")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    matplotlib.rcParams.update({"pdf.fonttype": 42, "font.family": FONT, "axes.unicode_minus": True})
    with open(a.input, encoding="utf-8") as fh:
        data = json.load(fh)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    pages = build(data, a.out)
    print(json.dumps({"pages": pages, "bytes": os.path.getsize(a.out)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
