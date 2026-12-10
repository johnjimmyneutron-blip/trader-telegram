#!/usr/bin/env python3
"""Geriye dönük test (backtest): canlı modelin seçim yöntemini geçmiş günlerde aynen tekrar eder.

Her işlem günü için:
  1. Açılış öncesi günlük tarama: evrendeki her hisse, YALNIZCA o sabaha kadarki günlük kapanışlarla
     (son 3 ay, trader-scanner/scan.py'nin find_setups kuralları) taranır; fiyat 5$ ve dünkü hacim
     1 milyon altı elenir, kurala uyanlar işlem tutarına göre sıralanır, ilk 40 izleme listesi olur.
  2. Seans içi: bu 40 hissenin 5 dakikalık barlarında açılış aralığı (9:30-9:45) tepesinin üstünde
     kapanan ilk bar (9:50-15:30 arası) sinyaldir; eksik bar gelen grafik o andan sonra kullanılmaz.
  3. Plan trader-exit ile aynı (stop = aralık ortası, aşağı yuvarlanır; hedef 2R; çok dar stop reddedilir).
  4. Sonuç telegram_notify.py'nin kendi fonksiyonlarıyla: gün içi (score), 2R hedefle 5 seans bekleme
     (swing), sabit stop ve takip eden stop (hold_trail).
Bir turda en fazla 12 sinyal deftere girer (canlı sistemdeki sim_max); "deftere girer" sütunu bunu gösterir.

Veri: Alpaca Market Data API (ücretsiz hesap, SIP verisi, 15 dakikadan eski). Anahtarlar ortam
değişkenlerinden: ALPACA_KEY_ID, ALPACA_SECRET_KEY (GitHub Secrets). Anahtar hiçbir yere yazılmaz.

Kullanım:
  python3 backtest.py                                   # son 60 gün
  python3 backtest.py --start 2024-01-01 --end 2026-12-09
  python3 backtest.py --dry-run                         # Telegram ve e-posta yok, sonuç ekrana
"""
import argparse
import bisect
import csv
import datetime as dt
import importlib.util
import json
import os
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import telegram_notify as tn  # noqa: E402  (aynı klasör; sonuç fonksiyonları canlı sistemle ortak)


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


scan = _load("bt_scan", os.path.join("trader-scanner", "scan.py"))
ex = _load("bt_exit", os.path.join("trader-exit", "exit.py"))

DATA_URL = "https://data.alpaca.markets"
TRADE_URLS = ("https://paper-api.alpaca.markets", "https://api.alpaca.markets")
OUT_ROOT = "bt-out"                      # workflow bunu 'backtest' dalına taşır
UNIVERSE = os.path.join("trader", "universe.txt")
INDEX = ("SPY", "QQQ")
PAUSE = 0.32                             # ücretsiz plan: dakikada 200 istek
DAILY_CHUNK = 100                        # bir istekte kaç hisse (günlük barlar)
N_RANGE = 3                              # 15 dakikalık açılış aralığı = 3 bar
ENTRY_FROM = dt.time(9, 50)
NO_ENTRIES_AFTER = dt.time(15, 30)
MIN_PRICE = 5.0
MIN_VOLUME = 1_000_000
MIN_DAILY_BARS = 30

# Fed karar günleri (toplantının ikinci günü; karar 14:00 New York). Kaynak: federalreserve.gov
FOMC = """2021-01-27 2021-03-17 2021-04-28 2021-06-16 2021-07-28 2021-09-22 2021-11-03 2021-12-15
2022-01-26 2022-03-16 2022-05-04 2022-06-15 2022-07-27 2022-09-21 2022-11-02 2022-12-14
2023-02-01 2023-03-22 2023-05-03 2023-06-14 2023-07-26 2023-09-20 2023-11-01 2023-12-13
2024-01-31 2024-03-20 2024-05-01 2024-06-12 2024-07-31 2024-09-18 2024-11-07 2024-12-18
2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10
2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09""".split()
# TÜFE (CPI) açıklama günleri (08:30 New York, açılıştan önce). Kaynak: ALFRED / BLS
CPI = """2021-01-13 2021-02-10 2021-03-10 2021-04-13 2021-05-12 2021-06-10 2021-07-13 2021-08-11
2021-09-14 2021-10-13 2021-11-10 2021-12-10 2022-01-12 2022-02-10 2022-03-10 2022-04-12 2022-05-11
2022-06-10 2022-07-13 2022-08-10 2022-09-13 2022-10-13 2022-11-10 2022-12-13 2023-01-12 2023-02-14
2023-03-14 2023-04-12 2023-05-10 2023-06-13 2023-07-12 2023-08-10 2023-09-13 2023-10-12 2023-11-14
2023-12-12 2024-01-11 2024-02-13 2024-03-12 2024-04-10 2024-05-15 2024-06-12 2024-07-11 2024-08-14
2024-09-11 2024-10-10 2024-11-13 2024-12-11 2025-01-15 2025-02-12 2025-03-12 2025-04-10 2025-05-13
2025-06-11 2025-07-15 2025-08-12 2025-09-11 2025-10-24 2025-12-18 2026-01-13 2026-02-13 2026-03-11
2026-04-10 2026-05-12 2026-06-10 2026-07-14 2026-08-12 2026-09-11 2026-10-14 2026-11-10
2026-12-10""".split()
EVENTS_FROM = dt.date(2021, 1, 1)
EVENTS_TO = dt.date(2026, 12, 10)
FOMC_SET, CPI_SET = set(FOMC), set(CPI)

FIELDS = ["date", "symbol", "signal_time", "entry", "stop", "target", "risk", "outcome", "exit_price", "r",
          "swing_outcome", "swing_day", "swing_exit", "swing_r", "hold_status", "hold_r", "trail_status",
          "trail_r", "trail_stop", "trail_max_r", "journaled", "tick_rank", "watch_rank", "setups", "or_high",
          "or_low", "event", "spy_pct", "source"]


class BTError(Exception):
    pass


class BadRequest(BTError):
    pass


def say(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- Alpaca

class Alpaca:
    def __init__(self, key, secret, pause=PAUSE):
        self.h = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json",
                  "User-Agent": "trader-backtest/1.0"}
        self.pause = pause
        self.calls = 0

    def get(self, base, path, params):
        url = base + path + "?" + urllib.parse.urlencode(params)
        wait = 3.0
        for attempt in range(6):
            if self.pause:
                time.sleep(self.pause)
            self.calls += 1
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=self.h), timeout=60) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")[:200]
                if e.code in (401, 403):
                    if "subscription" in body:
                        raise BTError("Alpaca ücretsiz planı son 15 dakikanın SIP verisini vermiyor (%s)" % body)
                    raise BTError("Alpaca isteği reddetti (HTTP %d): %s. ALPACA_KEY_ID ve ALPACA_SECRET_KEY "
                                  "doğru mu, paper hesabın anahtarları mı?" % (e.code, body))
                if e.code in (400, 422):
                    raise BadRequest("Alpaca HTTP %d: %s" % (e.code, body))
                if e.code == 429 or e.code >= 500:
                    time.sleep(wait)
                    wait = min(wait * 2, 60)
                    continue
                raise BTError("Alpaca HTTP %d: %s" % (e.code, body))
            except (urllib.error.URLError, OSError, ValueError) as e:
                if attempt == 5:
                    raise BTError("Alpaca'ya ulaşılamadı: %s" % e)
                time.sleep(wait)
                wait = min(wait * 2, 60)
        raise BTError("Alpaca 6 denemede yanıt vermedi")

    def calendar(self, start, end):
        last = None
        for base in TRADE_URLS:
            try:
                doc = self.get(base, "/v2/calendar", {"start": start.isoformat(), "end": end.isoformat()})
                out = {}
                for d in doc:
                    day = dt.date.fromisoformat(d["date"])
                    o = dt.datetime.strptime(d["open"], "%H:%M").time()
                    c = dt.datetime.strptime(d["close"], "%H:%M").time()
                    out[day] = (o, c)
                return out
            except BTError as e:
                last = e
        raise last

    def bars_safe(self, symbols, timeframe, start, end, skipped):
        """bars(), but a symbol Alpaca refuses is left out instead of failing the whole request."""
        try:
            return self.bars(symbols, timeframe, start, end)
        except BadRequest:
            if len(symbols) == 1:
                skipped.add(symbols[0])
                return {}
            mid = len(symbols) // 2
            out = dict(self.bars_safe(symbols[:mid], timeframe, start, end, skipped))
            out.update(self.bars_safe(symbols[mid:], timeframe, start, end, skipped))
            return out

    def bars(self, symbols, timeframe, start, end):
        """{SYM: [bar, ...]} (bar = Alpaca dict: t o h l c v), every page."""
        out = defaultdict(list)
        params = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start, "end": end,
                  "limit": 10000, "adjustment": "split", "feed": "sip", "sort": "asc"}
        token = None
        while True:
            p = dict(params)
            if token:
                p["page_token"] = token
            doc = self.get(DATA_URL, "/v2/stocks/bars", p)
            for sym, bs in (doc.get("bars") or {}).items():
                out[sym].extend(bs or [])
            token = doc.get("next_page_token")
            if not token:
                return out


def utc(ts):
    """Alpaca time stamp ('2026-12-08T14:30:00Z') -> aware UTC datetime."""
    return dt.datetime(int(ts[0:4]), int(ts[5:7]), int(ts[8:10]), int(ts[11:13]), int(ts[14:16]),
                       int(ts[17:19]), tzinfo=dt.timezone.utc)


def ny_naive(t_utc):
    return (t_utc - dt.timedelta(hours=tn.ny_utc_offset(t_utc.date()))).replace(tzinfo=None)


def ny_to_utc(day, t):
    naive = dt.datetime.combine(day, t) + dt.timedelta(hours=tn.ny_utc_offset(day))
    return naive.replace(tzinfo=dt.timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- daily data

class Daily:
    """Per symbol: sorted dates and o h l c v lists."""

    def __init__(self):
        self.d, self.o, self.h, self.l, self.c, self.v = {}, {}, {}, {}, {}, {}

    def add(self, sym, bars):
        rows = {}
        for b in bars:
            day = utc(b["t"]).date()           # Alpaca: gece yarısı New York = aynı UTC tarihi
            rows[day] = (float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"]), float(b.get("v") or 0))
        if not rows:
            return
        days = sorted(rows)
        self.d[sym] = days
        self.o[sym] = [rows[x][0] for x in days]
        self.h[sym] = [rows[x][1] for x in days]
        self.l[sym] = [rows[x][2] for x in days]
        self.c[sym] = [rows[x][3] for x in days]
        self.v[sym] = [rows[x][4] for x in days]

    def close_on(self, sym, day):
        ds = self.d.get(sym)
        if not ds:
            return None
        i = bisect.bisect_left(ds, day)
        return self.c[sym][i] if i < len(ds) and ds[i] == day else None

    def prev_close(self, sym, day):
        ds = self.d.get(sym)
        if not ds:
            return None
        i = bisect.bisect_left(ds, day) - 1
        return self.c[sym][i] if i >= 0 else None

    def after(self, sym, day, n):
        """[(date, (o, h, l, c))] of the n sessions after day."""
        ds = self.d.get(sym) or []
        i = bisect.bisect_right(ds, day)
        return [(ds[k], (self.o[sym][k], self.h[sym][k], self.l[sym][k], self.c[sym][k]))
                for k in range(i, min(i + n, len(ds)))]


def three_months_before(day):
    """Yahoo's range=3mo: the same day three months earlier (clamped to the month's end)."""
    y, m = day.year, day.month - 3
    if m <= 0:
        y, m = y - 1, m + 12
    for d in (day.day, 30, 29, 28):
        try:
            return dt.date(y, m, d)
        except ValueError:
            continue


def watchlist(daily, symbols, day, max_n):
    """The live daily scan as it would have run before the open of `day`: (hits, scanned count)."""
    lo = three_months_before(day)
    hits, scanned = [], 0
    for sym in symbols:
        ds = daily.d.get(sym)
        if not ds:
            continue
        j = bisect.bisect_left(ds, day) - 1        # the last complete session before `day`
        if j < 0:
            continue
        price, vol = daily.c[sym][j], daily.v[sym][j]
        if price < MIN_PRICE or vol < MIN_VOLUME:
            continue
        i = bisect.bisect_left(ds, lo)
        if j - i + 1 < MIN_DAILY_BARS:
            continue
        scanned += 1
        tags, _ = scan.find_setups(daily.c[sym][i:j + 1])
        if tags:
            p = round(price, 2)
            hits.append((sym, tags, p, int(vol)))
    hits.sort(key=lambda h: (-(h[2] * h[3]), h[0]))  # scan.py: en çok işlem gören önce
    return hits[:max_n], scanned


# ---------------------------------------------------------------- intraday

def five_min(raw):
    """Alpaca 5Min bars -> [(utc, ny_naive_start, o, h, l, c)] sorted."""
    out = []
    for b in raw:
        t = utc(b["t"])
        out.append((t, ny_naive(t), float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"])))
    out.sort()
    return out


def orb_hit(bars, day, close_t):
    """scan.py's rule, bar by bar as the live ticks see it: the bars must run unbroken from 9:30;
    the first completed bar (closing 9:50-15:30) to CLOSE above the 9:30-9:45 high is the signal."""
    by = {b[1]: b for b in bars if b[1].date() == day}
    seq, k = [], 0
    close_dt = dt.datetime.combine(day, close_t)
    while True:
        s = dt.datetime.combine(day, dt.time(9, 30)) + dt.timedelta(minutes=5 * k)
        if s >= close_dt or s not in by:
            break
        seq.append(by[s])
        k += 1
    if len(seq) <= N_RANGE:
        return None
    oh = max(b[3] for b in seq[:N_RANGE])
    ol = min(b[4] for b in seq[:N_RANGE])
    hit = None
    for k in range(N_RANGE, len(seq)):
        b = seq[k]
        closes_at = b[1] + dt.timedelta(minutes=5)
        if closes_at.time() > NO_ENTRIES_AFTER:
            return None
        if closes_at.time() < ENTRY_FROM:
            continue
        if hit is None and b[5] > oh:
            hit = {"price": round(b[5], 2), "at": scan.clock_label(closes_at), "_t": closes_at,
                   "or_high": round(oh, 2), "or_low": round(ol, 2)}
        # a tick skips a chart whose last close is under the price floor; a later tick still reports
        # the first bar that closed above the range, at its own time and price
        if hit is not None and b[5] >= MIN_PRICE:
            hit["_tick"] = closes_at
            return hit
    return None


def plan_row(day, sym, h):
    try:
        c = ex.compute(str(h["price"]), "or_mid", None, "r", Decimal("2"), str(h["or_high"]), str(h["or_low"]))
    except (ex.PlanError, ArithmeticError):
        return None
    return {"date": day.isoformat(), "symbol": sym, "signal_time": h["at"], "entry": "%.2f" % c["entry"],
            "stop": "%.2f" % c["stop"], "target": "%.2f" % c["target"], "risk": "%.2f" % c["risk"],
            "or_high": "%.2f" % h["or_high"], "or_low": "%.2f" % h["or_low"], "source": "backtest"}


# ---------------------------------------------------------------- the run

def trading_days(cal, start, end):
    return [d for d in sorted(cal) if start <= d <= end]


def run(api, symbols, start, end, max_watch, sim_max, hold_days, today):
    t0 = time.time()
    cal = api.calendar(start - dt.timedelta(days=130), min(today, end + dt.timedelta(days=60)))
    days = trading_days(cal, start, end)
    if not days:
        raise BTError("%s - %s arasında işlem günü yok" % (start, end))
    say("%d işlem günü, evren %d hisse" % (len(days), len(symbols)))
    # yıllık parçalar: bellek sınırlı kalsın
    chunks, cur = [], []
    for d in days:
        if cur and d.year != cur[0].year:
            chunks.append(cur)
            cur = []
        cur.append(d)
    chunks.append(cur)
    rows, stats = [], Counter()
    watch_log, skipped = {}, set()
    for ch in chunks:
        lo = ch[0] - dt.timedelta(days=100)
        later = [d for d in sorted(cal) if d > ch[-1]]
        hi = later[min(len(later), max(hold_days, tn.SWING_DAYS)) - 1] if later else ch[-1]
        hi = min(hi, today - dt.timedelta(days=1))
        say("günlük barlar: %s - %s, %d hisse" % (lo, hi, len(symbols)))
        daily = Daily()
        allsyms = list(symbols) + [s for s in INDEX if s not in symbols]
        for i in range(0, len(allsyms), DAILY_CHUNK):
            part = allsyms[i:i + DAILY_CHUNK]
            got = api.bars_safe(part, "1Day", lo.isoformat(), hi.isoformat(), skipped)
            for sym in part:
                if got.get(sym):
                    daily.add(sym, got[sym])
            if (i // DAILY_CHUNK) % 10 == 9:
                say("  %d / %d hisse" % (min(i + DAILY_CHUNK, len(allsyms)), len(allsyms)))
        stats["symbols_with_data"] = max(stats["symbols_with_data"], sum(1 for s in symbols if s in daily.d))
        for day in ch:
            open_t, close_t = cal[day]
            wl, scanned = watchlist(daily, symbols, day, max_watch)
            stats["days"] += 1
            watch_log[day.isoformat()] = [h[0] for h in wl]
            if not wl:
                continue
            raw = api.bars_safe([h[0] for h in wl], "5Min", iso(ny_to_utc(day, open_t)), iso(ny_to_utc(day, close_t)),
                                skipped)
            day_hits = []
            for rank, (sym, tags, price, vol) in enumerate(wl, 1):
                bars = five_min(raw.get(sym) or [])
                h = orb_hit(bars, day, close_t)
                if not h:
                    continue
                stats["signals"] += 1
                row = plan_row(day, sym, h)
                if row is None:
                    stats["refused"] += 1
                    continue
                row["watch_rank"] = rank
                row["setups"] = "+".join(tags)
                got = tn.score(row, [(b[0], b[2], b[3], b[4], b[5]) for b in bars])
                if got is None:
                    stats["unscored"] += 1
                    continue
                row["outcome"], row["exit_price"], row["r"] = got
                row["_t"] = h["_tick"]
                day_hits.append(row)
            # canlı sistem: bir turda (5 dakikalık bar) en fazla sim_max sinyal deftere girer, alfabetik
            by_t = defaultdict(list)
            for r in day_hits:
                by_t[r["_t"]].append(r)
            for t, grp in by_t.items():
                for k, r in enumerate(sorted(grp, key=lambda r: r["symbol"]), 1):
                    r["tick_rank"] = k
                    r["journaled"] = "1" if k <= sim_max else "0"
            # gün sonunda açık kalanlar: 2R hedefle 5 seans (5 dakikalık), sabit ve takip eden stop (günlük)
            held = [r for r in day_hits if r["outcome"] == "kapanış"]
            nxt = [d for d in sorted(cal) if d > day][:tn.SWING_DAYS]
            if held and nxt and nxt[-1] < today:
                o0, _ = cal[nxt[0]]
                _, c1 = cal[nxt[-1]]
                raw2 = api.bars_safe(sorted(set(r["symbol"] for r in held)), "5Min",
                                     iso(ny_to_utc(nxt[0], o0)), iso(ny_to_utc(nxt[-1], c1)), skipped)
                for r in held:
                    b2 = [(utc(b["t"]), float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"]))
                          for b in raw2.get(r["symbol"]) or []]
                    if len(nxt) == tn.SWING_DAYS:
                        sw = tn.swing(r, sorted(b2))
                        if sw:
                            r["swing_outcome"], r["swing_day"], r["swing_exit"], r["swing_r"] = sw
            for r in held:
                hd = daily.after(r["symbol"], day, hold_days)
                got = tn.hold_trail(r, hd)
                if got:
                    (r["hold_status"], r["hold_r"], r["trail_status"], r["trail_r"],
                     r["trail_stop"], r["trail_max_r"]) = got
            spy_c, spy_p = daily.close_on("SPY", day), daily.prev_close("SPY", day)
            spy = (spy_c / spy_p - 1) if spy_c and spy_p else None
            ev = []
            if day.isoformat() in FOMC_SET:
                ev.append("fed")
            if day.isoformat() in CPI_SET:
                ev.append("tüfe")
            for r in day_hits:
                r["event"] = "+".join(ev)
                r["spy_pct"] = "" if spy is None else "%.4f" % spy
                del r["_t"]
            rows.extend(day_hits)
            if stats["days"] % 20 == 0:
                say("  %s: %d gün, %d sinyal, %d istek, %.0f sn" % (day, stats["days"], len(rows), api.calls,
                                                                    time.time() - t0))
    stats["skipped_symbols"] = len(skipped)
    if skipped:
        say("Alpaca'nın kabul etmediği semboller: %s" % ", ".join(sorted(skipped)[:30]))
    stats["calls"] = api.calls
    stats["seconds"] = int(time.time() - t0)
    return rows, stats, watch_log, days


# ---------------------------------------------------------------- report

def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def method_r(r, key):
    """A method's R for one trade: the intraday R unless the trade was still open at the bell."""
    if r["outcome"] == "kapanış" and f(r.get(key)) is not None:
        return f(r[key])
    return f(r["r"])


def block(rows, label, usd):
    return tn.stats_line(rows, label, usd)


def methods_lines(rows):
    held = [r for r in rows if r["outcome"] == "kapanış"]
    sw_pending = sum(1 for r in held if f(r.get("swing_r")) is None)
    out = ["Dört çıkış yöntemi, bütün sinyallerde (gün içi bitenler aynen, gün sonunda açık kalanlara yöntem uygulanır):"]
    for key, name in (("r", "gün içi kapanış"), ("swing_r", "2R hedefle bekleme (en çok 5 seans)"),
                      ("hold_r", "sabit stop, hedefsiz"), ("trail_r", "takip eden stop")):
        xs = [method_r(r, key) for r in rows]
        xs = [x for x in xs if x is not None]
        if xs:
            out.append("  %-36s toplam %s · ort. %s" % (name, tn.r_txt(sum(xs)), tn.r_txt(sum(xs) / len(xs))))
    if sw_pending:
        out.append("  (2R beklemede %d işlemin 5 seansı dolmadı; onlarda gün içi sonuç kullanıldı)" % sw_pending)
    if held:
        out.append("Gün sonunda açık kalan %d işlemde: gün içi %s · 2R bekleme %s · sabit stop %s · takip eden %s" % (
            len(held), tn.r_txt(sum(f(r["r"]) for r in held)),
            tn.r_txt(sum(method_r(r, "swing_r") for r in held)),
            tn.r_txt(sum(method_r(r, "hold_r") for r in held)),
            tn.r_txt(sum(method_r(r, "trail_r") for r in held))))
    return out


def group_line(rows, label):
    xs = [f(r["r"]) for r in rows if f(r["r"]) is not None]
    if not xs:
        return "  %-26s işlem yok" % label
    days = len(set(r["date"] for r in rows))
    sw = [method_r(r, "swing_r") for r in rows]
    return "  %-26s %3d gün · %4d işlem · ort. %s · kazanan %%%d · 2R beklemeyle ort. %s" % (
        label, days, len(xs), tn.r_txt(sum(xs) / len(xs)), sum(1 for x in xs if x > 0) * 100 // len(xs),
        tn.r_txt(sum(sw) / len(sw)))


def compare_live(rows, start, end):
    """The live journal on the same dates: did the backtest find the same signals?"""
    live = [r for r in tn.journal_read() if start.isoformat() <= r["date"] <= end.isoformat()]
    if not live:
        return []
    bt = {(r["date"], r["symbol"]): r for r in rows}
    lv = {(r["date"], r["symbol"]): r for r in live}
    both = sorted(set(bt) & set(lv))
    only_live = sorted(set(lv) - set(bt))
    only_bt = sorted(k for k in set(bt) - set(lv) if bt[k].get("journaled") == "1" and k[0] >= min(r["date"] for r in live))
    out = ["Canlı kayıtla karşılaştırma (%s - %s, %d canlı sinyal):" % (
        min(r["date"] for r in live), max(r["date"] for r in live), len(live))]
    out.append("  ikisinde de: %d · yalnızca canlıda: %d · yalnızca backtestte (deftere girecek): %d" % (
        len(both), len(only_live), len(only_bt)))
    if both:
        same_t = sum(1 for k in both if bt[k]["signal_time"] == lv[k]["signal_time"])
        near = sum(1 for k in both if f(lv[k]["entry"]) and abs(f(bt[k]["entry"]) / f(lv[k]["entry"]) - 1) < 0.002)
        same_o = sum(1 for k in both if bt[k]["outcome"] == lv[k].get("outcome"))
        out.append("  ortak olanlarda: aynı sinyal saati %d · giriş fiyatı ‰2 içinde %d · aynı sonuç %d" % (
            same_t, near, same_o))
        lr = [f(lv[k].get("r")) for k in both if f(lv[k].get("r")) is not None]
        br = [f(bt[k]["r"]) for k in both if f(lv[k].get("r")) is not None]
        if lr:
            out.append("  ortak olanların toplamı: canlı %s · backtest %s" % (tn.r_txt(sum(lr)), tn.r_txt(sum(br))))
    if only_live:
        out.append("  yalnızca canlıda: " + ", ".join("%s %s" % (d[5:], s) for d, s in only_live[:15])
                   + (" ..." if len(only_live) > 15 else ""))
    if only_bt:
        out.append("  yalnızca backtestte: " + ", ".join("%s %s" % (d[5:], s) for d, s in only_bt[:15])
                   + (" ..." if len(only_bt) > 15 else ""))
    return out


def summary(rows, stats, start, end, days, usd):
    jr = [r for r in rows if r.get("journaled") == "1"]
    lines = ["Backtest: %s - %s (%d işlem günü)" % (days[0].isoformat(), days[-1].isoformat(), len(days)),
             "Modelin seçimi her gün o sabahki veriyle: günlük tarama → ilk 40 → açılış aralığı kırılımı. "
             "Veri Alpaca (SIP), 5 dakikalık bar.",
             "%d sinyal bulundu, %d planı reddedildi (stop çok dar)%s; bir turda 12 sınırıyla %d tanesi deftere "
             "girerdi." % (stats.get("signals", 0), stats.get("refused", 0),
                           (", %d sonuçlanamadı" % stats["unscored"]) if stats.get("unscored") else "", len(jr)),
             ""]
    c = Counter(r["outcome"] for r in jr)
    lines.append(block(jr, "Deftere girecek sinyaller", usd))
    lines.append("  hedef %d · stop %d · gün sonu %d" % (c["hedef"], c["stop"], c["kapanış"]))
    lines.append(block(tn.first_n(jr), "Günün ilk 3 sinyali", usd))
    if len(jr) != len(rows):
        lines.append(block(rows, "12 sınırı olmasaydı (tümü)", usd))
    lines.append("")
    lines.extend(methods_lines(jr))
    # days
    by_day = defaultdict(list)
    for r in jr:
        by_day[r["date"]].append(f(r["r"]))
    if by_day:
        tot = sorted((sum(v), d) for d, v in by_day.items())
        pos = sum(1 for t, _ in tot if t > 0)
        lines.append("")
        lines.append("Sinyal olan %d günün %d'i artıda (%%%d). En iyi gün %s %s, en kötü gün %s %s." % (
            len(tot), pos, pos * 100 // len(tot), tot[-1][1], tn.r_txt(tot[-1][0]), tot[0][1], tn.r_txt(tot[0][0])))
        no_sig = len(days) - len(by_day)
        if no_sig:
            lines.append("%d günde hiç sinyal yoktu." % no_sig)
    # SPY up / down
    up = [r for r in jr if f(r.get("spy_pct")) is not None and f(r["spy_pct"]) > 0]
    dn = [r for r in jr if f(r.get("spy_pct")) is not None and f(r["spy_pct"]) <= 0]
    lines.append("")
    lines.append("Piyasaya göre (SPY o gün):")
    lines.append(group_line(up, "SPY yükselen günler"))
    lines.append(group_line(dn, "SPY düşen günler"))
    big = [r for r in jr if f(r.get("spy_pct")) is not None and abs(f(r["spy_pct"])) >= 0.01]
    if big:
        lines.append(group_line(big, "SPY %1'den fazla oynayan"))
    # events
    lo, hi = max(days[0], EVENTS_FROM), min(days[-1], EVENTS_TO)
    if lo <= hi:
        lines.append("")
        lines.append("Haber günleri (%s - %s):" % (lo.isoformat(), hi.isoformat()))
        inside = [r for r in jr if lo.isoformat() <= r["date"] <= hi.isoformat()]
        fed = [r for r in inside if "fed" in r.get("event", "")]
        cpi = [r for r in inside if "tüfe" in r.get("event", "")]
        rest = [r for r in inside if not r.get("event")]
        lines.append(group_line(fed, "Fed karar günü"))
        if fed:
            pre = [r for r in fed if tn.clock12_minutes(r["signal_time"]) < 14 * 60]
            post = [r for r in fed if tn.clock12_minutes(r["signal_time"]) >= 14 * 60]
            lines.append(group_line(pre, "  karardan önce (14:00)"))
            lines.append(group_line(post, "  karardan sonra"))
        lines.append(group_line(cpi, "TÜFE günü"))
        lines.append(group_line(rest, "Diğer günler"))
        fed_days = sum(1 for d in days if lo <= d <= hi and d.isoformat() in FOMC_SET)
        cpi_days = sum(1 for d in days if lo <= d <= hi and d.isoformat() in CPI_SET)
        lines.append("  dönemde %d Fed ve %d TÜFE günü vardı." % (fed_days, cpi_days))
    # months
    by_m = defaultdict(list)
    for r in jr:
        by_m[r["date"][:7]].append(f(r["r"]))
    if len(by_m) > 1:
        lines.append("")
        lines.append("Aylar (gün içi): " + " · ".join(
            "%s %s" % (m[2:].replace("-", "/"), tn.r_txt(sum(v))) for m, v in sorted(by_m.items())))
        pos_m = sum(1 for v in by_m.values() if sum(v) > 0)
        lines.append("%d ayın %d'i artıda." % (len(by_m), pos_m))
    cmp_lines = compare_live(rows, days[0], days[-1])
    if cmp_lines:
        lines.append("")
        lines.extend(cmp_lines)
    lines.append("")
    lines.append("Notlar: evren bugünkü hisse listesi (o dönemde işlem görüp sonra borsadan çıkanlar yok); "
                 "giriş ve çıkışlar bar fiyatından, kayma ve komisyon yok; sabit ve takip eden stop en çok %s "
                 "seans tutulur, sonra son kapanışla değerlenir; Time Machine filtresi backtestte yok. "
                 "Geçmiş sonuç geleceği göstermez, yatırım tavsiyesi değildir." % stats.get("hold_days", 20))
    return "\n".join(lines)


def write_out(out_dir, rows, text, stats, watch_log, meta):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "trades.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})
    with open(os.path.join(out_dir, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write("```\n%s\n```\n" % text)
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(dict(meta, stats=dict(stats)), fh, ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(out_dir, "watchlists.json"), "w", encoding="utf-8") as fh:
        json.dump(watch_log, fh, separators=(",", ":"))


def mail_files(ms, subject, text, files):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Trader raporu", ms["sender"]))
    msg["To"] = ", ".join(ms["to"])
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=ms["sender"].rsplit("@", 1)[-1] or "localhost")
    msg.set_content(text)
    for path in files:
        sub = "csv" if path.endswith(".csv") else "markdown"
        with open(path, "rb") as fh:
            msg.add_attachment(fh.read(), maintype="text", subtype=sub, filename=os.path.basename(path))
    ctx = ssl.create_default_context()
    try:
        server = (smtplib.SMTP_SSL(ms["host"], ms["port"], timeout=45, context=ctx) if ms["ssl"]
                  else smtplib.SMTP(ms["host"], ms["port"], timeout=45))
        with server:
            if not ms["ssl"]:
                server.starttls(context=ctx)
            server.login(ms["user"], ms["password"])
            server.send_message(msg, from_addr=ms["sender"], to_addrs=ms["to"])
    except (smtplib.SMTPException, OSError) as e:
        raise BTError("e-posta gönderilemedi: %s" % tn.scrub("%s: %s" % (type(e).__name__, e), ms)[:300])


def parse_day(text, what):
    try:
        return dt.date.fromisoformat(text.strip())
    except ValueError:
        raise BTError("%s YYYY-AA-GG olmalı, %r değil" % (what, text))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Canlı modelin seçim yöntemiyle geriye dönük test (Alpaca verisi)")
    ap.add_argument("--start", default="")
    ap.add_argument("--end", default="")
    ap.add_argument("--max-watch", type=int, default=None, help="izleme listesi (varsayılan: canlı ayar, 40)")
    ap.add_argument("--sim-max", type=int, default=None, help="bir turda deftere giren (varsayılan: canlı ayar, 12)")
    ap.add_argument("--hold-days", type=int, default=20, help="sabit/takip eden stopta en çok kaç seans")
    ap.add_argument("--out", default=OUT_ROOT)
    ap.add_argument("--dry-run", action="store_true", help="Telegram ve e-posta yok")
    a = ap.parse_args(argv)
    os.chdir(HERE)
    cfg = tn.load_config()
    max_watch = a.max_watch or int(cfg.get("max_symbols", 40))
    sim_max = a.sim_max or int(cfg.get("sim_max", 12))
    usd = float(cfg.get("r_dollars", 50))
    today = dt.datetime.now(dt.timezone.utc).date()
    try:
        end = parse_day(a.end, "bitiş") if a.end.strip() else today - dt.timedelta(days=1)
        end = min(end, today - dt.timedelta(days=1))
        start = parse_day(a.start, "başlangıç") if a.start.strip() else end - dt.timedelta(days=60)
        if start > end:
            raise BTError("başlangıç bitişten sonra")
        if start < dt.date(2016, 4, 1):
            raise BTError("Alpaca verisi 2016'dan başlıyor; başlangıç en erken 2016-04-01 olabilir")
        key = (os.environ.get("ALPACA_KEY_ID") or os.environ.get("APCA_API_KEY_ID") or "").strip()
        secret = (os.environ.get("ALPACA_SECRET_KEY") or os.environ.get("APCA_API_SECRET_KEY") or "").strip()
        if not key or not secret:
            raise BTError("ALPACA_KEY_ID ve ALPACA_SECRET_KEY yok (GitHub > Settings > Secrets and variables > Actions)")
        symbols = scan.symbols_from_file(UNIVERSE)
        api = Alpaca(key, secret)
        rows, stats, watch_log, days = run(api, symbols, start, end, max_watch, sim_max, a.hold_days, today)
        stats["hold_days"] = a.hold_days
        text = summary(rows, stats, start, end, days, usd)
        run_id = "%s_%s" % (days[0].isoformat(), days[-1].isoformat())
        out_dir = os.path.join(a.out, run_id)
        write_out(out_dir, rows, text, stats, watch_log,
                  {"start": days[0], "end": days[-1], "max_watch": max_watch, "sim_max": sim_max,
                   "universe": len(symbols), "created": dt.datetime.now(dt.timezone.utc).isoformat()})
        print(text)
        say("%d istek, %d sn; sonuçlar %s" % (stats["calls"], stats["seconds"], out_dir))
        if not a.dry_run:
            tn.send(cfg, text + "\n\nAyrıntı: depoda 'backtest' dalı, trader/backtest/%s/trades.csv" % run_id)
            ms = tn.mail_settings(cfg)
            if ms:
                mail_files(ms, "Backtest sonucu: %s - %s" % (days[0].isoformat(), days[-1].isoformat()), text,
                           [os.path.join(out_dir, "trades.csv"), os.path.join(out_dir, "summary.md")])
                say("e-posta gönderildi")
        return 0
    except (BTError, tn.NotifyError, scan.ScanError) as e:
        msg = "Hata (backtest): %s" % e
        print(msg, file=sys.stderr)
        if not a.dry_run:
            try:
                tn.send(cfg, msg)
            except tn.NotifyError:
                pass
        return 2


if __name__ == "__main__":
    sys.exit(main())
