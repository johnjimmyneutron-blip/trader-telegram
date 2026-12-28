#!/usr/bin/env python3
"""telegram_notify.py: day-trader-skill ciktilarini Telegram'a gonderir.

Bu dosya Belgeler\\trader klasorunde durur (trader-scanner, trader-alerts
klasorlerinin yaninda). Ek paket gerekmez; yalnizca haftalik PDF raporu matplotlib
ister ve o yoksa gecici bir ortama kendisi kurar.

    python telegram_notify.py setup      # bot token + sohbet kimligi, bir kez
    python telegram_notify.py test       # deneme mesaji
    python telegram_notify.py install    # Windows Gorev Zamanlayici: hafta ici 5 dakikada bir
    python telegram_notify.py run        # tek tur (zamanlayici bunu calistirir)
    python telegram_notify.py run --dry-run   # gonderme, ekrana yaz
    python telegram_notify.py status
    python telegram_notify.py uninstall
    python telegram_notify.py pdf        # gecen haftanin PDF raporu (--week 2026-W49, --mail)

Her turda New York saatine bakar (yaz/kis saati kendiliginden dogru olur):
  1. Acilis oncesi (varsayilan 09:00 NY) gunluk tarama, gunde bir kez.
  2. 09:50 - 15:30 NY arasi: izleme listesinin en cok islem goren hisselerinde
     acilis araligi kirilimi. Her hisse gunde bir kez bildirilir.
  3. trader/alerts.json icindeki alarmlar (stop, hedef, gun sonu).

Haftanin ilk islem gununde haftalik rapor Telegram'a gelir. E-posta ayarliysa
(SMTP_USER, SMTP_PASS, MAIL_TO) ayni raporun ayrintili PDF'i de e-postayla gider;
PDF'i weekly_pdf.py cizer.

Hicbir emir vermez. Mesajlar bilgi icindir, yatirim tavsiyesi degildir.
"""
import argparse
from collections import Counter
import csv
import gzip
import datetime
import html
import json
import os
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join("trader", "telegram.json")
STATE = os.path.join("trader", "state", "telegram_state.json")
LOG = os.path.join("trader", "state", "telegram.log")
LOCK = os.path.join("trader", "state", "telegram.lock")
UNIVERSE_META = os.path.join("trader", "state", "universe_meta.json")
TASK = "TraderTelegram"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

DEFAULTS = {
    "scan_time": "09:00",       # New York: gunluk tarama bu saatten sonra, gunde bir kez
    "entry_from": "09:50",      # New York: ilk kirilim kontrolu
    "entry_until": "15:30",     # New York: bundan sonra yeni sinyal bildirilmez
    "max_symbols": 40,          # izleme listesinin en cok islem goren ilk N hissesi
    "symbols": [],              # doluysa izleme listesi yerine bu hisseler izlenir
    "top_hits": 15,             # gunluk tarama mesajindaki hisse sayisi
    "daily_args": [],           # scan.py daily icin ek argumanlar
    "orb_args": [],             # scan.py orb icin ek argumanlar
    "simulate": True,           # her yeni sinyal icin plan + zaman makinesi
    "sim_max": 12,              # bir turda en fazla bu kadar sinyal simule edilir
    "sim_until": "15:55",       # simulasyon bu New York saatinde biter (gun sonu)
    "tm_args": [],              # timemachine.py run icin ek argumanlar
    "journal": True,            # her simule edilen sinyali trader/journal.csv'ye yaz, ertesi gun sonucla
    "eval_offline": "",         # test icin: sonuclari bu Yahoo chart dosyasindan oku
    "weekly_report": True,      # haftanin ilk islem gununde, sonuclar islendikten sonra haftalik rapor
    "report_from": "07:00",     # New York: rapor bu saatten once gonderilmez (Turkiye 15:00, kis saati)
    "index_symbols": ["SPY", "QQQ"],   # karsilastirma: S&P 500 ve Nasdaq 100 ETF'leri
    "index_offline": {},        # test icin: {"SPY": "dosya.json"}
    "r_dollars": 50,            # rapordaki dolar karsiligi: 1R = bu kadar dolar
    "weekly_pdf": True,         # e-posta ayarliysa haftalik raporun ayrintili PDF'ini e-postayla gonder
    "pdf_requirement": "matplotlib>=3.6,<4",   # PDF'i cizen kutuphane; yoksa gecici bir ortama kurulur
}
# Gizli degerler: PDF'i cizen ve kutuphane kuran yardimci surecler bunlari gormez.
SECRET_ENV = ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "SMTP_USER", "SMTP_PASS", "MAIL_TO", "MAIL_FROM",
              "SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY")
REPORT_STATE = os.path.join("trader", "state", "report.json")
REPORT_DIR = os.path.join("trader", "reports")
JOURNAL = os.path.join("trader", "journal.csv")
JFIELDS = ["date", "symbol", "signal_time", "entry", "stop", "target", "risk",
           "sim_target", "sim_stop", "sim_neither", "sim_avg_r", "hist_signals", "hist_target",
           "hist_stop", "hist_avg_r", "filter", "outcome", "exit_price", "r", "source",
           "swing_outcome", "swing_day", "swing_exit", "swing_r",
           "hold_status", "hold_r", "trail_status", "trail_r", "trail_stop", "trail_max_r"]
TRAIL_START_R = 1.0   # takip eden stop: fiyat +1R'ye ulasinca stop girise
TRAIL_GAP_R = 2.0     # sonra stop, ulasilan en yuksek fiyatin 2R altini takip eder
SWING_DAYS = 5   # "beklenseydi": gun sonunda acik kalan islem en fazla bu kadar seans daha tutulur
UA = "Mozilla/5.0 (compatible; day-trader-skill/2.0; +https://github.com/Jakeschincariol/day-trader-skill)"
SETUP_TR = {
    "breakout_20d": "20g zirve kırılımı",
    "bull_flag": "bayrak",
    "reclaim_ma20": "20g ort. geri alma",
    "oversold": "aşırı satım",
    "oversold_bounce": "aşırı satımdan dönüş",
}


class NotifyError(Exception):
    pass


# ---------- small helpers ----------

def log(msg):
    line = "%s  %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
    if sys.stdout:
        try:
            print(line)
        except (OSError, UnicodeError):
            pass


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path, doc):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def load_config():
    cfg = dict(DEFAULTS)
    cfg.update(read_json(CONFIG, {}) or {})
    # GitHub Actions (or any server): the secrets come from the environment, not from a file
    if os.environ.get("TELEGRAM_TOKEN"):
        cfg["token"] = os.environ["TELEGRAM_TOKEN"].strip()
    if os.environ.get("TELEGRAM_CHAT_ID"):
        cfg["chat_id"] = os.environ["TELEGRAM_CHAT_ID"].strip()
    return cfg


def child_python():
    """python.exe (not pythonw) so the trader scripts get a real stdout."""
    d = os.path.dirname(sys.executable)
    for name in ("python.exe", "python3.exe"):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return sys.executable


def run_script(rel, args, timeout=900):
    """Run one trader script; returns (exit code, stdout, stderr)."""
    path = os.path.join(HERE, *rel.split("/"))
    if not os.path.exists(path):
        raise NotifyError("%s bulunamadı (zip'i Belgeler\\trader klasörüne çıkardın mı?)" % rel)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        p = subprocess.run([child_python(), path] + [str(x) for x in args], capture_output=True,
                           timeout=timeout, env=env, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise NotifyError("%s %d saniyede bitmedi" % (rel, timeout))
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def minutes(hhmm):
    h, m = str(hhmm).strip().split(":")[:2]
    return int(h) * 60 + int(m)


def clock12_minutes(text):
    """'9:50 AM' -> minutes since midnight."""
    t = datetime.datetime.strptime(text.strip().upper(), "%I:%M %p")
    return t.hour * 60 + t.minute


def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def ny_utc_offset(day):
    """Hours New York is behind UTC on this date (US rule: 2nd Sun Mar to 1st Sun Nov)."""
    return 4 if _nth_sunday(day.year, 3, 2) <= day < _nth_sunday(day.year, 11, 1) else 5


def local_hhmm(day, ny_minutes):
    """A New York wall-clock time on `day` -> this computer's local HH:MM."""
    naive = datetime.datetime.combine(day, datetime.time(0, 0)) + datetime.timedelta(minutes=ny_minutes)
    utc = (naive + datetime.timedelta(hours=ny_utc_offset(day))).replace(tzinfo=datetime.timezone.utc)
    return utc.astimezone().strftime("%H:%M")


def hm(m):
    return "%d:%02d" % (m // 60, m % 60)


def money(x):
    return "{:,.2f}".format(x).replace(",", "X").replace(".", ",").replace("X", ".")


# ---------- telegram ----------

def tg_call(token, method, params=None, timeout=30):
    url = "https://api.telegram.org/bot%s/%s" % (token, method)
    data = urllib.parse.urlencode(params or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            doc = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:200]
        raise NotifyError("Telegram %s: HTTP %d %s" % (method, e.code, body))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise NotifyError("Telegram'a ulaşılamadı (%s): %s" % (method, e))
    if not doc.get("ok"):
        raise NotifyError("Telegram %s: %s" % (method, doc.get("description")))
    return doc["result"]


def send(cfg, text, dry=False):
    if dry:
        print("----- mesaj -----\n%s\n-----------------" % text)
        return
    if not cfg.get("token") or not cfg.get("chat_id"):
        raise NotifyError("Telegram ayarı yok: önce `python telegram_notify.py setup`")
    chunk = ""
    for line in text.split("\n"):
        if len(chunk) + len(line) + 1 > 3900:
            tg_call(cfg["token"], "sendMessage", {"chat_id": cfg["chat_id"], "text": chunk})
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        tg_call(cfg["token"], "sendMessage", {"chat_id": cfg["chat_id"], "text": chunk})


# ---------- the three jobs ----------

def market_clock(now_arg):
    code, out, err = run_script("trader-alerts/alerts.py", ["clock", "--json"] + now_arg, timeout=60)
    try:
        return json.loads(out)
    except ValueError:
        raise NotifyError("alerts.py clock: %s" % (err.strip() or out.strip())[:200])


def refresh_universe(state, clock):
    """Once a week (or when missing) try to rebuild trader/universe.txt; keep the old one on failure."""
    path = os.path.join("trader", "universe.txt")
    meta = read_json(UNIVERSE_META, {}) or {}
    try:
        age = (datetime.date.fromisoformat(clock["date"]) - datetime.date.fromisoformat(meta.get("date", ""))).days
    except ValueError:
        age = None
    if os.path.exists(path) and age is not None and age < 7:
        return
    try:
        code, out, err = run_script("trader-scanner/scan.py", ["universe"], timeout=180)
    except NotifyError as e:
        code, out, err = 1, "", str(e)
    if code == 0:
        write_json(UNIVERSE_META, {"date": clock["date"]})
        log("hisse listesi yenilendi")
    else:
        log("hisse listesi yenilenemedi: %s" % (err.strip() or out.strip())[-200:])
        if os.path.exists(path) and age is None:
            write_json(UNIVERSE_META, {"date": clock["date"]})   # a hand-made list: try again in a week


def job_daily(cfg, clock, now_arg, state):
    refresh_universe(state, clock)
    if not os.path.exists(os.path.join("trader", "universe.txt")):
        raise NotifyError("trader/universe.txt yok ve indirilemedi: bilgisayarındaki "
                          "Belgeler\\trader\\trader\\universe.txt dosyasını buraya koy")
    code, out, err = run_script("trader-scanner/scan.py", ["daily", "--json"] + now_arg + list(cfg["daily_args"]))
    try:
        doc = json.loads(out)
    except ValueError:
        raise NotifyError("günlük tarama: %s" % (err.strip() or out.strip())[-300:])
    c, hits = doc.get("counts", {}), doc.get("hits", [])
    day = datetime.date.fromisoformat(clock["date"])
    lines = ["Günlük tarama (%s)" % doc.get("as_of", ""),
             "%s grafikten %s geldi, %s tarandı, %s bir kurala uydu." % (
                 "{:,}".format(c.get("requested", 0)).replace(",", "."),
                 "{:,}".format(c.get("fetched", 0)).replace(",", "."),
                 "{:,}".format(c.get("scanned", 0)).replace(",", "."), len(hits))]
    per = []
    for key, label in SETUP_TR.items():
        n = sum(1 for h in hits if key in h.get("setups", []))
        if n:
            per.append("%s %d" % (label, n))
    if per:
        lines.append(" · ".join(per))
    if hits:
        lines.append("")
        lines.append("En çok işlem görenler:")
        for h in hits[:int(cfg["top_hits"])]:
            lines.append("%-5s %s$  RSI %.0f  %s" % (
                h["symbol"], money(h["price"]), h.get("rsi") or 0,
                ", ".join(SETUP_TR.get(s, s) for s in h.get("setups", []))))
    if clock.get("opens"):
        lines.append("")
        lines.append("Açılış %s, ilk kırılım kontrolü %s (yerel saat)." % (
            local_hhmm(day, minutes(clock["opens"])), local_hhmm(day, minutes(cfg["entry_from"]))))
    lines.append("Kurala uyan grafikler, al listesi değil.")
    return "\n".join(lines)


def watch_symbols(cfg):
    if cfg.get("symbols"):
        return [str(s).upper() for s in cfg["symbols"]]
    wl = read_json(os.path.join("trader", "watchlist.json"), {}) or {}
    return [h["symbol"] for h in wl.get("hits", []) if h.get("symbol")][:int(cfg["max_symbols"])]


# ---------- journal: every simulated signal, scored the next trading day ----------

def journal_read():
    try:
        with open(JOURNAL, encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def journal_write(rows):
    os.makedirs(os.path.dirname(JOURNAL), exist_ok=True)
    tmp = JOURNAL + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=JFIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    os.replace(tmp, JOURNAL)


def journal_add(row):
    rows = journal_read()
    if any(r["date"] == row["date"] and r["symbol"] == row["symbol"] for r in rows):
        return
    rows.append(row)
    journal_write(rows)


def fetch_bars(sym, cfg, rng="1mo"):
    """5-minute bars of the last month -> list of (utc datetime, open, high, low, close)."""
    if cfg.get("eval_offline"):
        path = cfg["eval_offline"]
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as fh:
            doc = json.load(fh)
    else:
        doc, last = None, None
        for host in ("query2", "query1"):
            url = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=5m" % (
                host, urllib.parse.quote(sym.upper().replace(".", "-")), rng)
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}),
                                            timeout=30) as r:
                    doc = json.loads(r.read().decode("utf-8"))
                break
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = e
                time.sleep(1)
        if doc is None:
            raise NotifyError("%s verisi alınamadı: %s" % (sym, last))
    res = ((doc.get("chart") or {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        raise NotifyError("%s için çubuk verisi yok" % sym)
    q = res["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(res["timestamp"]):
        op, hi, lo, cl = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (op, hi, lo, cl):
            continue
        out.append((datetime.datetime.fromtimestamp(ts, datetime.timezone.utc), op, hi, lo, cl))
    return out


def score(row, bars, flat_by="15:55"):
    """Walk the session after the entry bar. Stop and target in the same bar count as the stop."""
    day = datetime.date.fromisoformat(row["date"])
    off = datetime.timedelta(hours=ny_utc_offset(day))
    start = clock12_minutes(row["signal_time"])           # the entry bar's close = next bar's start
    end = minutes(flat_by)                                  # last bar must close by flat_by
    entry, stop, target, risk = (float(row[k]) for k in ("entry", "stop", "target", "risk"))
    session = []
    for t, op, hi, lo, cl in bars:
        ny = (t - off).replace(tzinfo=None)
        if ny.date() != day:
            continue
        m = ny.hour * 60 + ny.minute
        if start <= m and m + 5 <= end:
            session.append((m, hi, lo, cl))
    if not session:
        return None
    session.sort()
    for m, hi, lo, cl in session:
        if lo <= stop:
            return "stop", stop, -1.0
        if hi >= target:
            return "hedef", target, round((target - entry) / risk, 2)
    last_close = session[-1][3]
    return "kapanış", round(last_close, 2), round((last_close - entry) / risk, 2)


def regular_bars(bars):
    """{New York date: [(minute, open, high, low, close), ...]} for 9:30-16:00 bars."""
    days = {}
    for t, op, hi, lo, cl in bars:
        d = t.date()
        ny = (t - datetime.timedelta(hours=ny_utc_offset(d))).replace(tzinfo=None)
        m = ny.hour * 60 + ny.minute
        if 570 <= m and m + 5 <= 960:
            days.setdefault(ny.date(), []).append((m, op, hi, lo, cl))
    for v in days.values():
        v.sort()
    return days


def swing(row, bars, max_days=SWING_DAYS):
    """A trade still open at the close, held up to max_days more sessions with the same stop
    and target. A gap through the stop or the target fills at that bar's open."""
    day = datetime.date.fromisoformat(row["date"])
    entry, stop, target, risk = (float(row[k]) for k in ("entry", "stop", "target", "risk"))
    after = sorted(d for d in regular_bars(bars) if d > day)[:max_days]
    days = regular_bars(bars)
    for n, d in enumerate(after, 1):
        for m, op, hi, lo, cl in days[d]:
            if op <= stop:
                return "stop", n, round(op, 2), round((op - entry) / risk, 2)
            if op >= target:
                return "hedef", n, round(op, 2), round((op - entry) / risk, 2)
            if lo <= stop:
                return "stop", n, stop, -1.0
            if hi >= target:
                return "hedef", n, target, round((target - entry) / risk, 2)
    if len(after) < max_days:
        return None                       # not enough sessions yet: try again tomorrow
    last = days[after[-1]][-1][4]
    return "açık", max_days, round(last, 2), round((last - entry) / risk, 2)


def hold_trail(row, days):
    """Rows that were still open at the bell, held day by day with daily bars (after the signal day).
    hold:  the original stop only, no target.
    trail: original stop; at +1R the stop moves to the entry, then it trails 2R under the highest high.
    A day that opens through the stop fills at the open; otherwise a low at the stop fills at the stop.
    Returns (hold_status, hold_r, trail_status, trail_r, trail_stop, trail_max_r) or None."""
    entry, stop, risk = float(row["entry"]), float(row["stop"]), float(row["risk"])
    if not days:
        return None
    hold = None
    for d, (o, h, l, c) in days:
        if o <= stop:
            hold = ("stop", round((o - entry) / risk, 2))
            break
        if l <= stop:
            hold = ("stop", -1.0)
            break
    if hold is None:
        hold = ("açık", round((days[-1][1][3] - entry) / risk, 2))
    cs, mh, trail = stop, entry, None
    for d, (o, h, l, c) in days:
        if o <= cs or l <= cs:
            px = o if o <= cs else cs
            rv = (px - entry) / risk
            trail = ("stop" if rv < -0.01 else "kârla çıktı" if rv > 0.01 else "başa baş", round(rv, 2))
            break
        mh = max(mh, h)
        if mh >= entry + TRAIL_START_R * risk:
            cs = max(cs, entry, mh - TRAIL_GAP_R * risk)
    if trail is None:
        trail = ("açık", round((days[-1][1][3] - entry) / risk, 2))
    return hold[0], hold[1], trail[0], trail[1], round(cs, 2), round((mh - entry) / risk, 2)


def job_hold(rows, cfg, clock, failed):
    """Update hold_* and trail_* for every "kapanış" row that is not final yet. Silent (no message)."""
    todo = [r for r in rows if r.get("outcome") == "kapanış" and r["date"] < clock["date"]
            and not (r.get("hold_status") == "stop" and r.get("trail_status") not in ("", None, "açık"))]
    cache = {}
    for r in todo:
        sym = r["symbol"]
        try:
            if sym not in cache:
                cache[sym] = fetch_daily(sym, cfg, rng="1y", ohlc=True)
            bars = cache[sym]
        except NotifyError as e:
            failed.append("%s (%s)" % (sym, e))
            continue
        days = sorted((d, v) for d, v in bars.items() if r["date"] < d < clock["date"])
        got = hold_trail(r, days)
        if got:
            (r["hold_status"], r["hold_r"], r["trail_status"], r["trail_r"],
             r["trail_stop"], r["trail_max_r"]) = got


def r_sum(rows):
    rs = [float(r["r"]) for r in rows if r.get("r") not in ("", None)]
    return len(rs), (sum(rs) / len(rs) if rs else 0.0), sum(rs)


def job_journal(cfg, clock):
    """Score yesterday's (and any older) open rows; one summary message."""
    rows = journal_read()
    pending = [r for r in rows if not r.get("outcome") and r["date"] < clock["date"]]
    cache, failed = {}, []
    swing_msg = job_swing(rows, cfg, clock, cache, failed)
    job_hold(rows, cfg, clock, failed)
    if not pending:
        journal_write(rows)
        if not swing_msg:
            return None
        lines = swing_msg
        if failed:
            lines.append("Sonuçlanamadı: %s" % "; ".join(failed[:5]))
        return "\n".join(lines)
    for r in pending:
        try:
            if r["symbol"] not in cache:
                cache[r["symbol"]] = fetch_bars(r["symbol"], cfg)
            got = score(r, cache[r["symbol"]])
        except NotifyError as e:
            failed.append("%s (%s)" % (r["symbol"], e))
            continue
        if got is None:
            failed.append("%s (%s günü için çubuk yok)" % (r["symbol"], r["date"]))
            continue
        r["outcome"], r["exit_price"], r["r"] = got[0], got[1], got[2]
    journal_write(rows)
    done = [r for r in pending if r.get("outcome")]
    if not done and not failed:
        return None
    days = sorted(set(r["date"] for r in done)) or sorted(set(r["date"] for r in pending))
    lines = ["Sinyal sonuçları (%s)" % ", ".join(days)]
    flt = [r for r in done if r["filter"] == "1"]
    for r in sorted(done, key=lambda r: (r["filter"] != "1", r["symbol"])):
        if r["filter"] != "1":
            continue
        lines.append("✓ %-5s %s: %s %s$ → %s" % (r["symbol"], r["signal_time"], r["outcome"],
                                               money(float(r["exit_price"])), r_txt(float(r["r"]))))
    if not flt:
        lines.append("Filtreyi geçen sinyal yoktu.")
    n, avg, _ = r_sum(done)
    lines.append("Tüm sinyaller: %d işlem, ortalama %s." % (n, r_txt(avg)))
    scored = [r for r in rows if r.get("r") not in ("", None)]
    nf, avgf, totf = r_sum([r for r in scored if r["filter"] == "1"])
    na, avga, _ = r_sum(scored)
    lines.append("")
    lines.append("Başlangıçtan beri: filtreyi geçen %d işlem, ort. %s, toplam %s · tümü %d işlem, ort. %s."
                 % (nf, r_txt(avgf), r_txt(totf), na, r_txt(avga)))
    # swing for rows scored just now happens tomorrow; older rows were handled above
    if swing_msg:
        lines.append("")
        lines.extend(swing_msg)
    if failed:
        lines.append("Sonuçlanamadı: %s" % "; ".join(failed[:5]))
    lines.append("Sanal kayıt: sinyal fiyatından giriş, aynı mumda stop ve hedef varsa stop sayılır.")
    return "\n".join(lines)


def job_swing(rows, cfg, clock, cache, failed):
    """Rows closed at the bell ("kapanış"): what if we had held them? Returns message lines."""
    todo = [r for r in rows if r.get("outcome") == "kapanış" and not r.get("swing_outcome")
            and r["date"] < clock["date"]]
    done = []
    for r in todo:
        try:
            if r["symbol"] not in cache:
                cache[r["symbol"]] = fetch_bars(r["symbol"], cfg)
            got = swing(r, cache[r["symbol"]])
        except NotifyError as e:
            failed.append("%s (%s)" % (r["symbol"], e))
            continue
        if got:
            r["swing_outcome"], r["swing_day"], r["swing_exit"], r["swing_r"] = got
            done.append(r)
    if not done:
        return []
    lines = ["Bekleseydik (gün sonunda açık kalanlar, en fazla %d seans daha):" % SWING_DAYS]
    for r in sorted(done, key=lambda r: (r["date"], r["symbol"])):
        lines.append("%s%-5s %s: gün içi %s → %s. gün %s %s" % (
            "✓ " if r["filter"] == "1" else "  ", r["symbol"], r["date"][5:],
            r_txt(float(r["r"])), r["swing_day"], r["swing_outcome"], r_txt(float(r["swing_r"]))))
    held = [r for r in rows if r.get("swing_r") not in ("", None)]
    day_sum = sum(float(r["r"]) for r in held)
    swing_sum = sum(float(r["swing_r"]) for r in held)
    lines.append("Başlangıçtan beri bu %d işlemde: gün içi toplam %s, beklenseydi toplam %s." % (
        len(held), r_txt(day_sum), r_txt(swing_sum)))
    return lines


# ---------- weekly report ----------

def fetch_daily(sym, cfg, rng="3mo", ohlc=False):
    """{New York date: close} (or (open, high, low, close)) of daily bars."""
    off = (cfg.get("index_offline") or {}).get(sym)
    if off:
        opener = gzip.open if off.endswith(".gz") else open
        with opener(off, "rt", encoding="utf-8") as fh:
            doc = json.load(fh)
    else:
        doc, last = None, None
        for host in ("query2", "query1"):
            url = "https://%s.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d" % (
                host, urllib.parse.quote(sym.upper().replace(".", "-")), rng)
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}),
                                            timeout=30) as r:
                    doc = json.loads(r.read().decode("utf-8"))
                break
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = e
                time.sleep(1)
        if doc is None:
            raise NotifyError("%s verisi alınamadı: %s" % (sym, last))
    res = ((doc.get("chart") or {}).get("result") or [None])[0]
    if not res or not res.get("timestamp"):
        raise NotifyError("%s için günlük veri yok" % sym)
    gmt = (res.get("meta") or {}).get("gmtoffset")
    out = {}
    q = res["indicators"]["quote"][0]
    for i, ts in enumerate(res["timestamp"]):
        cl = q["close"][i]
        if cl is None:
            continue
        t = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)
        d = (t + datetime.timedelta(seconds=gmt)).date() if gmt is not None else \
            (t - datetime.timedelta(hours=ny_utc_offset(t.date()))).date()
        if ohlc:
            op, hi, lo = q["open"][i], q["high"][i], q["low"][i]
            if None in (op, hi, lo):
                continue
            out[d.isoformat()] = (op, hi, lo, cl)
        else:
            out[d.isoformat()] = cl
    return out


def pct_txt(x):
    return ("%+.2f" % (x * 100)).replace(".", ",").replace("-", "−") + "%"


def first_n(rows, n=3):
    by = {}
    for r in rows:
        by.setdefault(r["date"], []).append(r)
    out = []
    for d in by:
        out += sorted(by[d], key=lambda r: (clock12_minutes(r["signal_time"]), r["symbol"]))[:n]
    return out


def stats_line(rows, label, usd):
    xs = [float(r["r"]) for r in rows if r.get("r") not in ("", None)]
    if not xs:
        return "%s: işlem yok" % label
    win = sum(1 for x in xs if x > 0) * 100 // len(xs)
    return "%s: %d işlem · ort. %s · kazanan %%%d · toplam %s (~%s$)" % (
        label, len(xs), r_txt(sum(xs) / len(xs)), win, r_txt(sum(xs)),
        ("%+.0f" % (sum(xs) * usd)).replace("-", "−"))


def week_bounds(today, week=None):
    """(Monday, Sunday, id) of the week before `today`, or of an ISO week written like 2026-W49."""
    if week:
        try:
            year, number = week.upper().split("-W")
            monday = datetime.date.fromisocalendar(int(year), int(number), 1)
        except ValueError:
            raise NotifyError("hafta 2026-W49 biçiminde yazılmalı: %s" % week)
    else:
        monday = today - datetime.timedelta(days=today.weekday() + 7)
    return monday, monday + datetime.timedelta(days=6), "%d-W%02d" % monday.isocalendar()[:2]


def week_span(week_start, week_end):
    return "%s – %s" % (week_start.strftime("%d.%m"), (week_end - datetime.timedelta(days=2)).strftime("%d.%m.%Y"))


_INDEX_CACHE = {}


def load_index(cfg):
    """Daily closes of the comparison indexes, fetched once per run -> ({symbol: {date: close}}, errors)."""
    idx, errors = {}, []
    for sym in cfg.get("index_symbols", []):
        try:
            if sym not in _INDEX_CACHE:
                _INDEX_CACHE[sym] = fetch_daily(sym, cfg, rng="5y")
            idx[sym] = _INDEX_CACHE[sym]
        except NotifyError as e:
            errors.append(str(e))
    return idx, errors


def job_weekly(cfg, clock):
    """Last week's journal vs the index; Telegram + trader/reports/<week>.md"""
    week_start, week_end, week_id = week_bounds(datetime.date.fromisoformat(clock["date"]))
    st_doc = read_json(REPORT_STATE, {}) or {}
    if st_doc.get("last_week") == week_id:
        return None
    text = weekly_text(cfg, week_start, week_end)
    os.makedirs(REPORT_DIR, exist_ok=True)
    with open(os.path.join(REPORT_DIR, week_id + ".md"), "w", encoding="utf-8") as fh:
        fh.write("```\n" + text + "\n```\n")
    st_doc = read_json(REPORT_STATE, {}) or {}
    st_doc["last_week"] = week_id
    write_json(REPORT_STATE, st_doc)
    return text


def weekly_text(cfg, week_start, week_end):
    """The weekly report as text, for the week that ends on week_end (later records are left out)."""
    rows = [r for r in journal_read() if r.get("r") not in ("", None) and r["date"] <= week_end.isoformat()]
    wk = [r for r in rows if week_start.isoformat() <= r["date"]]
    usd = float(cfg.get("r_dollars", 50))
    idx, idx_err = load_index(cfg)

    def ret(sym, d0, d1):
        """close on the last trading day <= d1 vs the last close before d0"""
        s = idx.get(sym) or {}
        before = [d for d in s if d < d0]
        upto = [d for d in s if d0 <= d <= d1]
        if not before or not upto:
            return None
        return s[max(upto)] / s[max(before)] - 1

    lines = ["Haftalık rapor: %s" % week_span(week_start, week_end)]
    if not wk:
        lines.append("Bu hafta sonuçlanmış sinyal yok.")
    else:
        c = Counter(r["outcome"] for r in wk)
        lines.append(stats_line(wk, "Tüm sinyaller", usd))
        lines.append("  hedef %d · stop %d · gün sonu %d" % (c["hedef"], c["stop"], c["kapanış"]))
        lines.append(stats_line(first_n(wk), "Günün ilk 3 sinyali", usd))
        lines.append(stats_line([r for r in wk if r["filter"] == "1"], "Filtreyi geçenler", usd))
        sw = [r for r in wk if r.get("swing_r") not in ("", None)]
        if sw:
            lines.append("Bekleseydik (%d sonuçlanan): gün içi %s → beklenseydi %s" % (
                len(sw), r_txt(sum(float(r["r"]) for r in sw)), r_txt(sum(float(r["swing_r"]) for r in sw))))
        lines.append("")
        head = "Gün      sinyal  toplam  ort.   " + "  ".join("%-7s" % s for s in idx)
        lines.append(head)
        for d in sorted(set(r["date"] for r in wk)):
            xs = [float(r["r"]) for r in wk if r["date"] == d]
            cells = []
            for sym in idx:
                v = ret(sym, d, d)
                cells.append("%-7s" % (pct_txt(v) if v is not None else "-"))
            lines.append("%s  %3d  %7s %6s   %s" % (d[8:] + "." + d[5:7], len(xs), r_txt(sum(xs)),
                                                    r_txt(sum(xs) / len(xs)), "  ".join(cells)))
    wtxt = []
    for sym in idx:
        v = ret(sym, week_start.isoformat(), week_end.isoformat())
        if v is not None:
            wtxt.append("%s %s" % (sym, pct_txt(v)))
    if wtxt:
        lines.append("Endeks, hafta: " + " · ".join(wtxt))
    # since the start
    lines.append("")
    lines.append(stats_line(rows, "Başlangıçtan beri", usd))
    lines.append(stats_line(first_n(rows), "  günün ilk 3'ü", usd))
    start = min(r["date"] for r in rows) if rows else None
    if start:
        stxt = []
        for sym in idx:
            v = ret(sym, start, week_end.isoformat())
            if v is not None:
                stxt.append("%s %s" % (sym, pct_txt(v)))
        if stxt:
            lines.append("  aynı dönemde endeks: " + " · ".join(stxt))
        # up days vs down days of the first index
        if idx:
            sym = list(idx)[0]
            up, dn = [], []
            for d in sorted(set(r["date"] for r in rows)):
                v = ret(sym, d, d)
                if v is None:
                    continue
                xs = [float(r["r"]) for r in rows if r["date"] == d]
                (up if v > 0 else dn).extend(xs)
            if up or dn:
                def avg(xs):
                    return r_txt(sum(xs) / len(xs)) if xs else "-"
                lines.append("  %s yükselen günler: %d işlem, ort. %s · düşen günler: %d işlem, ort. %s" % (
                    sym, len(up), avg(up), len(dn), avg(dn)))
    held = [r for r in rows if r.get("outcome") == "kapanış" and r.get("trail_r") not in ("", None)]
    if held:
        def tot(k, rr):
            return r_txt(sum(float(r[k]) for r in rr))
        sw = [r for r in held if r.get("swing_r") not in ("", None)]
        lines.append("")
        lines.append("Gün sonunda açık kalan %d işlem, başlangıçtan beri:" % len(held))
        lines.append("  gün içi kapanış %s" % tot("r", held))
        if sw:
            lines.append("  2R hedefle bekleme %s (%d sonuçlanan; aynılarında gün içi %s)" % (
                tot("swing_r", sw), len(sw), tot("r", sw)))
        ho = sum(1 for r in held if r.get("hold_status") == "açık")
        to = sum(1 for r in held if r.get("trail_status") == "açık")
        lines.append("  sabit stop, hedefsiz %s (%d hâlâ açık)" % (tot("hold_r", held), ho))
        lines.append("  takip eden stop %s (%d hâlâ açık)" % (tot("trail_r", held), to))
    if idx_err:
        lines.append("Endeks verisi eksik: %s" % "; ".join(idx_err))
    lines.append("Sanal kayıt, komisyon ve kayma dahil değil. Yatırım tavsiyesi değildir.")
    return "\n".join(lines)


# ---------- weekly report as a PDF, by e-mail ----------

def mail_settings(cfg):
    """SMTP settings from the environment (GitHub secrets) or the local config.
    None when e-mail is not set up: then nothing below runs."""
    def pick(env, key, default=""):
        return str(os.environ.get(env) or cfg.get(key) or default).strip()
    user, password = pick("SMTP_USER", "smtp_user"), pick("SMTP_PASS", "smtp_pass")
    to = [x for x in re.split(r"[,;\s]+", pick("MAIL_TO", "mail_to")) if x]
    if not (user and password and to):
        return None
    host = pick("SMTP_HOST", "smtp_host", "smtp.gmail.com")
    try:
        port = int(pick("SMTP_PORT", "smtp_port", "465"))
    except ValueError:
        raise NotifyError("SMTP_PORT bir sayı olmalı")
    security = pick("SMTP_SECURITY", "smtp_security", "auto").lower()
    if "gmail" in host or "google" in host:
        password = password.replace(" ", "")        # Google shows its app passwords in four groups
    return {"host": host, "port": port, "user": user, "password": password, "to": to,
            "sender": pick("MAIL_FROM", "mail_from", user),
            "ssl": security == "ssl" or (security == "auto" and port == 465)}


def scrub(text, ms):
    """No address and no password in anything that is logged: the log is committed to the repository."""
    text = str(text)
    for secret in [ms["password"], ms["user"], ms["sender"]] + list(ms["to"]):
        if secret:
            text = text.replace(secret, "***")
    return re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "***", text)


def send_mail(ms, subject, text, html_body=None, attachments=()):
    """One message with PDF attachments [(path, file name)] over SMTP. Standard library only.
    Returns how many recipients the server turned down while it accepted the others."""
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Trader raporu", ms["sender"]))
    msg["To"] = ", ".join(ms["to"])
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=ms["sender"].rsplit("@", 1)[-1] or "localhost")
    msg.set_content(text)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    for path, name in attachments:
        with open(path, "rb") as fh:
            msg.add_attachment(fh.read(), maintype="application", subtype="pdf", filename=name)
    context = ssl.create_default_context()
    sent, refused = False, {}
    try:
        if ms["ssl"]:
            server = smtplib.SMTP_SSL(ms["host"], ms["port"], timeout=45, context=context)
        else:
            server = smtplib.SMTP(ms["host"], ms["port"], timeout=45)
        with server:
            if not ms["ssl"]:
                server.starttls(context=context)
            server.login(ms["user"], ms["password"])
            refused = server.send_message(msg, from_addr=ms["sender"], to_addrs=ms["to"])
            sent = True
    except smtplib.SMTPAuthenticationError as e:
        detail = e.smtp_error.decode("utf-8", "replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)
        raise NotifyError("e-posta sunucusu girişi kabul etmedi; SMTP_USER ve SMTP_PASS doğru mu? (Gmail hesap "
                          "şifresini değil, uygulama şifresini ister): %s" % scrub("%s %s" % (e.smtp_code, detail), ms)[:200])
    except (smtplib.SMTPException, OSError) as e:
        if not sent:                # an error while saying goodbye does not undo a message the server took
            raise NotifyError("e-posta gönderilemedi: %s" % scrub("%s: %s" % (type(e).__name__, e), ms)[:300])
    return len(refused or {})


def clean_env():
    """The environment for helper processes that run third-party code: everything except the secrets."""
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _helper(cmd, timeout, deadline=None):
    """Run a helper process without the secrets -> (exit code, stdout, the telling lines of stderr).
    deadline: a time.time() value that caps the timeout, shared by a chain of helpers."""
    if deadline is not None:
        timeout = min(timeout, deadline - time.time())
        if timeout < 2:
            return 124, "", "ayrılan süre doldu"
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, env=clean_env(), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "", "%d saniyede bitmedi" % timeout
    except OSError as e:
        return 127, "", str(e)
    err = [ln.strip() for ln in p.stderr.decode("utf-8", "replace").splitlines() if ln.strip()]
    telling = [ln for ln in err if "error" in ln.lower()] or err
    return p.returncode, p.stdout.decode("utf-8", "replace"), " / ".join(telling[-2:])


def pdf_python(cfg, deadline=None):
    """A Python that can import matplotlib: this one if it already can; otherwise a private
    environment in the temp folder (outside the repository), created and filled on first use.
    The system Python of the GitHub runner refuses plain `pip install`, hence the environment."""
    def can_draw(py):
        return _helper([py, "-c", "import matplotlib"], 120, deadline)[0] == 0
    me = child_python()
    if can_draw(me):
        return me
    requirement = cfg.get("pdf_requirement") or "matplotlib"
    venv = os.path.join(tempfile.gettempdir(), "trader-pdf-venv")
    vpy = os.path.join(venv, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv, "bin", "python")
    if os.path.exists(vpy) and can_draw(vpy):
        return vpy
    problems = []
    shutil.rmtree(venv, ignore_errors=True)
    code, _, err = _helper([me, "-m", "venv", venv], 180, deadline)
    if code == 0 and os.path.exists(vpy):
        code, _, err = _helper([vpy, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                                requirement], 300, deadline)
        if code == 0 and can_draw(vpy):
            return vpy
    problems.append("venv: %s" % (err or "kod %d" % code))
    for extra in (["--break-system-packages"], []):         # last resort: this Python's own user folder
        code, _, err = _helper([me, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--user"]
                               + extra + [requirement], 300, deadline)
        if code == 0 and can_draw(me):
            return me
        problems.append("pip: %s" % (err or "kod %d" % code))
    raise NotifyError("PDF için matplotlib kurulamadı (%s)" % "; ".join(problems)[:500])


def build_weekly_pdf(cfg, week_start, week_end, week_id, idx):
    """Draw the week's PDF with weekly_pdf.py in a separate process -> (path, number of pages)."""
    script = os.path.join(HERE, "weekly_pdf.py")
    if not os.path.exists(script):
        raise NotifyError("weekly_pdf.py bulunamadı (telegram_notify.py ile aynı klasörde olmalı)")
    rows = [dict(r) for r in journal_read() if r.get("r") not in ("", None) and r["date"] <= week_end.isoformat()]
    for r in rows:
        r["signal_min"] = clock12_minutes(r["signal_time"])
        r["local_time"] = local_hhmm(datetime.date.fromisoformat(r["date"]), r["signal_min"])
    first = min([r["date"] for r in rows] + [week_start.isoformat()])
    cut = (datetime.date.fromisoformat(first) - datetime.timedelta(days=14)).isoformat()
    now = datetime.datetime.now().astimezone()
    data = {"week_id": week_id, "week_start": week_start.isoformat(), "week_end": week_end.isoformat(),
            "generated": now.strftime("%d.%m.%Y %H:%M"),
            "time_label": "Türkiye saati" if now.utcoffset() == datetime.timedelta(hours=3) else "yerel saat",
            "r_dollars": cfg.get("r_dollars", 50),
            "index": {sym: {d: c for d, c in series.items() if d >= cut} for sym, series in idx.items()},
            "rows": rows}
    out = os.path.abspath(os.path.join(REPORT_DIR, week_id + ".pdf"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="rapor-")
    deadline = time.time() + 7 * 60         # installing and drawing together: seven minutes at most
    try:
        src = os.path.join(tmp, "veri.json")
        with open(src, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        code, stdout, err = _helper([pdf_python(cfg, deadline), script, "--input", src, "--out", out], 180, deadline)
        if code != 0 or not os.path.exists(out):
            raise NotifyError("PDF üretilemedi: %s" % (err or "kod %d" % code)[-300:])
        try:
            pages = json.loads(stdout.strip().splitlines()[-1]).get("pages")
        except (ValueError, IndexError):
            pages = None
        return out, pages
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def job_weekly_mail(cfg, clock, force=False, week=None, dry=False):
    """Last week's report as a PDF, sent by e-mail once per week (force: send it again)."""
    ms = mail_settings(cfg)
    if not ms:
        return None
    week_start, week_end, week_id = week_bounds(datetime.date.fromisoformat(clock["date"]), week)
    if not force and (read_json(REPORT_STATE, {}) or {}).get("mailed_week") == week_id:
        return None
    try:
        text = weekly_text(cfg, week_start, week_end)
        idx, _ = load_index(cfg)
        pdf, pages = build_weekly_pdf(cfg, week_start, week_end, week_id, idx)
        span = week_span(week_start, week_end)
        intro = "Haftalık raporun ayrıntılı hali ekteki PDF'te%s. Özeti:" % (" (%d sayfa)" % pages if pages else "")
        page = ('<p style="font-family:sans-serif">%s</p><pre style="font-family:Consolas,Menlo,monospace;'
                'font-size:13px">%s</pre>' % (html.escape(intro), html.escape(text)))
        refused = 0
        if dry:
            print("----- e-posta (gönderilmedi) -----\nKonu: Haftalık rapor: %s\nEk: %s\n%s" % (span, pdf, intro))
        else:
            refused = send_mail(ms, "Haftalık rapor: %s" % span, intro + "\n\n" + text, page,
                                [(pdf, "haftalik-rapor-%s.pdf" % week_id)])
    except NotifyError:
        raise
    except Exception as e:          # an optional job must never stop the signals: report it like any failure
        raise NotifyError("haftalık e-postada beklenmeyen hata: %s" % scrub("%s: %s" % (type(e).__name__, e), ms)[:300])
    st_doc = read_json(REPORT_STATE, {}) or {}
    st_doc["mailed_week"] = week_id
    write_json(REPORT_STATE, st_doc)
    if dry:
        return "Haftalık rapor PDF'i hazırlandı (%s); deneme olduğu için e-posta gönderilmedi." % span
    note = " Sunucu %d alıcı adresini kabul etmedi; MAIL_TO değerini kontrol et." % refused if refused else ""
    return "Haftalık rapor e-postayla gönderildi: %s (PDF%s).%s" % (
        span, ", %d sayfa" % pages if pages else "", note)


def pct(x):
    return ("%.0f" % (x * 100)) if x >= 0.095 else ("%.1f" % (x * 100)).replace(".", ",")


def r_txt(x):
    return ("%+.2f" % x).replace(".", ",").replace("-", "−") + "R"


def sim_until_for(cfg, clock):
    """The simulation's end (New York HH:MM): the config's time, moved up on a 1:00 p.m. early close."""
    until = cfg["sim_until"]
    closes = clock.get("closes")
    if closes:
        last = (datetime.datetime.strptime(closes, "%H:%M") - datetime.timedelta(minutes=5)).strftime("%H:%M")
        if last < until:
            until = last
    return until


def simulate(h, clock, now_arg, cfg):
    """Exit plan + Time Machine for one ORB hit -> (message lines, journal row or None). Never raises."""
    tmp = tempfile.mkdtemp(prefix="tm-")
    plan_path = os.path.join(tmp, "plan.json")
    try:
        code, out, err = run_script("trader-exit/exit.py", [
            "plan", "--symbol", h["symbol"], "--entry", h["price"], "--or-high", h["or_high"],
            "--or-low", h["or_low"], "--time", h["at"], "--date", clock["date"],
            "--write", plan_path, "--json"] + now_arg, timeout=120)
        if code != 0 or not os.path.exists(plan_path):
            reason = (err.strip() or out.strip()).splitlines()
            return ["  plan yok: %s" % (reason[-1][:160] if reason else "exit.py hata verdi")], None
        plan = read_json(plan_path, {})
        lines = ["  stop %s · hedef %s (2R) · risk %s$/hisse" % (
            money(plan["stop"]), money(plan["target"]), money(plan["risk_per_share"]))]
        code, out, err = run_script("trader-timemachine/timemachine.py", [
            "run", "--plan", plan_path, "--until", sim_until_for(cfg, clock), "--json"]
            + now_arg + list(cfg["tm_args"]), timeout=180)
        try:
            tm = json.loads(out)
        except ValueError:
            reason = (err.strip() or out.strip()).splitlines()
            return lines + ["  simülasyon yok: %s" % (reason[-1][:160] if reason else "hata")], None
        mc, hist = tm.get("mc", {}), tm.get("history", {})
        passed = bool(hist.get("triggered")) and mc.get("avg_R", 0) > 0 and hist.get("avg_R", 0) > 0
        lines.append("  simülasyon: hedef %%%s · stop %%%s · ikisi de değil %%%s · ort. %s" % (
            pct(mc.get("p_target", 0)), pct(mc.get("p_stop", 0)), pct(mc.get("p_neither", 0)),
            r_txt(mc.get("avg_R", 0))))
        if hist.get("triggered"):
            lines.append("  geçmiş %d gün: %d sinyal, %d hedef, %d stop · ort. %s" % (
                hist.get("sessions", 0), hist["triggered"], hist.get("target", 0), hist.get("stop", 0),
                r_txt(hist.get("avg_R", 0))))
        if passed:
            lines.append("  ✓ filtre: simülasyon ve geçmiş ortalaması ikisi de artıda")
        row = {"date": clock["date"], "symbol": h["symbol"], "signal_time": h["at"],
               "entry": plan["entry"], "stop": plan["stop"], "target": plan["target"],
               "risk": plan["risk_per_share"], "sim_target": mc.get("p_target"),
               "sim_stop": mc.get("p_stop"), "sim_neither": mc.get("p_neither"),
               "sim_avg_r": mc.get("avg_R"), "hist_signals": hist.get("triggered", 0),
               "hist_target": hist.get("target", 0), "hist_stop": hist.get("stop", 0),
               "hist_avg_r": hist.get("avg_R", 0), "filter": "1" if passed else "0",
               "outcome": "", "exit_price": "", "r": "", "source": "otomatik"}
        return lines, row
    except NotifyError as e:
        return ["  simülasyon yok: %s" % e], None
    finally:
        for f in os.listdir(tmp):
            try:
                os.remove(os.path.join(tmp, f))
            except OSError:
                pass
        try:
            os.rmdir(tmp)
        except OSError:
            pass


def job_orb(cfg, clock, now_arg, state):
    syms = watch_symbols(cfg)
    if not syms:
        return None
    code, out, err = run_script("trader-scanner/scan.py",
                                ["orb", "--symbols", ",".join(syms), "--no-write", "--json"]
                                + now_arg + list(cfg["orb_args"]), timeout=600)
    try:
        doc = json.loads(out)
    except ValueError:
        log("orb: %s" % (err.strip() or out.strip())[-200:])   # "not yet", "closed": nothing to say
        return None
    seen = set(state.get("triggered", []))
    new = [h for h in doc.get("hits", []) if h["symbol"] not in seen]
    if not new:
        return None
    day = datetime.date.fromisoformat(clock["date"])
    now_min = minutes(clock["now_new_york"].split()[1])
    new.sort(key=lambda h: clock12_minutes(h["at"]), reverse=True)
    lines = ["Açılış aralığı kırılımı (%s, New York %s)" % (local_hhmm(day, now_min), hm(now_min))]
    n_sim = int(cfg["sim_max"]) if cfg.get("simulate") else 0
    for i, h in enumerate(new):
        at = clock12_minutes(h["at"])
        age = now_min - at
        late = "  [%d dk önce, geç]" % age if age > 10 else ""
        if i:
            lines.append("")
        lines.append("%-5s %s$ · kırılım saati %s · aralık tepesi %s$ üstünde kapandı (+%%%s), aralık %s - %s%s" % (
            h["symbol"], money(h["price"]), local_hhmm(day, at), money(h["or_high"]),
            ("%.2f" % h["pct_over"]).replace(".", ","), money(h["or_low"]), money(h["or_high"]), late))
        if i < n_sim:
            sim_lines, row = simulate(h, clock, now_arg, cfg)
            lines.extend(sim_lines)
            if row and cfg.get("journal"):
                journal_add(row)
    lines.append("")
    if n_sim:
        lines.append("Simülasyon sinyal fiyatından, gün sonu %s New York'a kadar; tahmin değildir. "
                     "2R hedefte başa baş için hedefin, sonuçlananların %%33'ünde önce gelmesi gerekir."
                     % sim_until_for(cfg, clock))
    if len(new) > n_sim and cfg.get("simulate"):
        lines.append("İlk %d sinyal simüle edildi." % n_sim)
    lines.append("%d hisse izlendi. Sinyal bir emir değildir." % len(syms))
    state["triggered"] = sorted(seen | set(h["symbol"] for h in new))
    return "\n".join(lines)


def job_alerts(now_arg):
    if not os.path.exists(os.path.join("trader", "alerts.json")):
        return None
    code, out, err = run_script("trader-alerts/alerts.py", ["check", "--json"] + now_arg, timeout=120)
    try:
        doc = json.loads(out)
    except ValueError:
        return None          # no rules today
    rings = doc.get("rings", [])
    if not rings:
        return None
    return "\n".join(["ALARM"] + [r.get("message", str(r)) for r in rings]
                     + ["", "Alarm bilgidir, emir değildir."])


# ---------- run ----------

BACKFILL_FILE = os.path.join("trader", "state", "backfill.json")
# Signals sent to Telegram but missing from the journal, because the simulation refused the 1:00 p.m.
# early close (fixed above). Each day is replayed once, before an open, from the same 5-minute bars.
BACKFILL = {"2026-12-24": ["ABBV", "ANET", "BAC", "COHR", "CRWV", "CSCO", "DIS", "ETN", "FTNT", "GE", "GS",
                           "HCA", "HPE", "ISRG", "LSCC", "MCHP", "NFLX", "NVDA", "PANW", "PLTR", "PM", "QCOM",
                           "SMCI", "T", "TSM", "V", "VZ", "WFC"]}


BACKFILL_VERSION = 2      # 2: replays every 5-minute tick, as the live run saw the day


def backfill_pending():
    done = read_json(BACKFILL_FILE, {}) or {}
    out = []
    for d in BACKFILL:
        info = done.get(d, {})
        if info.get("v", 1) < BACKFILL_VERSION and info.get("tries_v%d" % BACKFILL_VERSION, 0) < 3:
            out.append(d)
    return out


def job_backfill(cfg):
    """Replay each pending BACKFILL day tick by tick (every 5 minutes from the first bar after the
    opening range to the last bar before the close), as the live run would have seen it: a chart is
    scanned with the bars up to that tick only, and each new hit gets its plan and simulation as of
    that tick. Rows already in the journal are kept."""
    done = read_json(BACKFILL_FILE, {}) or {}
    added = []
    for day in backfill_pending():
        syms = BACKFILL[day]
        info = done.setdefault(day, {})
        key = "tries_v%d" % BACKFILL_VERSION
        info[key] = info.get(key, 0) + 1
        write_json(BACKFILL_FILE, done)
        clock = market_clock(["--now", day + " 12:00"])
        if not clock.get("closes"):
            info.update(v=BACKFILL_VERSION)
            continue
        have = set(r["symbol"] for r in journal_read() if r["date"] == day)
        left = [x for x in syms if x not in have]
        t = datetime.datetime.strptime(day + " 09:50", "%Y-%m-%d %H:%M")
        last = min(datetime.datetime.strptime("%s %s" % (day, clock["closes"]), "%Y-%m-%d %H:%M")
                   - datetime.timedelta(minutes=5),
                   datetime.datetime.strptime("%s %s" % (day, cfg["entry_until"]), "%Y-%m-%d %H:%M"))
        n = found = 0
        while left and t <= last:
            now_arg = ["--now", t.strftime("%Y-%m-%d %H:%M")]
            code, out, err = run_script("trader-scanner/scan.py",
                                        ["orb", "--symbols", ",".join(left), "--no-write", "--json"]
                                        + now_arg + list(cfg["orb_args"]), timeout=600)
            t += datetime.timedelta(minutes=5)
            try:
                doc = json.loads(out)
            except ValueError:
                continue                      # nothing usable at this tick
            for h in doc.get("hits", []):
                if h["symbol"] not in left:
                    continue
                left.remove(h["symbol"])
                found += 1
                _, row = simulate(h, clock, now_arg, cfg)
                if row:
                    row["source"] = "geri doldurma"
                    journal_add(row)
                    n += 1
        info.update(v=BACKFILL_VERSION, ok=True, rows=info.get("rows", 0) + n, missing=left)
        write_json(BACKFILL_FILE, done)
        log("geri doldurma %s: %d sinyal daha bulundu, %d satır eklendi, bulunamayan %d" % (day, found, n, len(left)))
        added.append((day, n, len(syms), left))
    if not added:
        return None
    out = []
    for d, n, k, left in added:
        total = sum(1 for r in journal_read() if r["date"] == d)
        out.append("Sinyal kaydı tamamlandı: %s günü %d sinyal daha deftere eklendi; o gün defterde artık "
                   "%d sinyal var (Telegram'a %d sinyal gitmişti).%s Sonuçları ayrı mesajda geliyor." % (
                       d, n, total, k, (" Yeniden bulunamayan: %s." % ", ".join(left)) if left else ""))
    return "\n".join(out)


def tick(a):
    os.chdir(HERE)
    cfg = load_config()
    now_arg = ["--now", a.now] if a.now else []
    try:
        with open(LOCK) as fh:
            started = float(fh.read().split()[-1])
    except (OSError, ValueError, IndexError):
        started = 0.0
    # the lock's age comes from the time written inside it: a checkout gives every file today's date,
    # so a lock that was ever committed would look fresh for ever if its file date were trusted
    if 0 <= time.time() - started < 20 * 60:
        log("önceki tur hâlâ çalışıyor, bu tur atlandı")
        return 0
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    with open(LOCK, "w") as fh:
        fh.write("%d %d" % (os.getpid(), time.time()))
    try:
        clock = market_clock(now_arg)
        if not clock.get("opens"):
            log("borsa bugün kapalı (%s)" % clock.get("reason"))
            return 0
        now_min = minutes(clock["now_new_york"].split()[1])
        opens, closes = minutes(clock["opens"]), minutes(clock["closes"])
        state = read_json(STATE, {}) or {}
        if state.get("date") != clock["date"]:
            state = {"date": clock["date"], "triggered": [], "errors": []}

        def guarded(name, fn):
            """Run one job; report a failure to Telegram once a day, not every 5 minutes."""
            try:
                text = fn()
                if text:
                    send(cfg, text, a.dry_run)
                    log("%s: mesaj gönderildi" % name)
                return True
            except NotifyError as e:
                log("%s HATA: %s" % (name, e))
                if name not in state.get("errors", []):
                    state.setdefault("errors", []).append(name)
                    try:
                        send(cfg, "Hata (%s): %s" % (name, e), a.dry_run)
                    except NotifyError as e2:
                        log("hata mesajı gönderilemedi: %s" % e2)
                return False

        if cfg.get("journal") and now_min < opens and backfill_pending():
            if guarded("geri doldurma", lambda: job_backfill(cfg)):
                state.pop("journal_checked", None)      # score the replayed rows in this same tick
            write_json(STATE, state)
        if cfg.get("journal") and state.get("journal_checked") != clock["date"]:
            if guarded("sonuçlar", lambda: job_journal(cfg, clock)):
                state["journal_checked"] = clock["date"]
            write_json(STATE, state)
        if cfg.get("weekly_report") and state.get("journal_checked") == clock["date"] \
                and now_min >= minutes(cfg["report_from"]) and state.get("report_checked") != clock["date"]:
            if guarded("haftalık rapor", lambda: job_weekly(cfg, clock)):
                state["report_checked"] = clock["date"]
            write_json(STATE, state)
        if cfg.get("weekly_pdf") and state.get("journal_checked") == clock["date"] \
                and now_min >= minutes(cfg["report_from"]) and state.get("mail_tries", 0) < 3:
            if not guarded("haftalık e-posta", lambda: job_weekly_mail(cfg, clock, dry=a.dry_run)):
                state["mail_tries"] = state.get("mail_tries", 0) + 1     # at most three attempts a day
            write_json(STATE, state)
        if not state.get("scan_done") and minutes(cfg["scan_time"]) <= now_min < closes:
            if guarded("günlük tarama", lambda: job_daily(cfg, clock, now_arg, state)):
                state["scan_done"] = True
            write_json(STATE, state)
        until = min(minutes(cfg["entry_until"]), closes)
        if max(minutes(cfg["entry_from"]), opens + 20) <= now_min <= until:
            guarded("kırılım", lambda: job_orb(cfg, clock, now_arg, state))
        if opens <= now_min <= closes:
            guarded("alarm", lambda: job_alerts(now_arg))
        write_json(STATE, state)
        return 0
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


# ---------- setup, install ----------

def cmd_setup(a):
    os.chdir(HERE)
    print("1) Telegram'da @BotFather ile konuş: /newbot yaz, bir ad ve bir kullanıcı adı ver.")
    print("   BotFather sana bir token verir (123456:ABC... biçiminde).")
    token = input("Token'ı buraya yapıştır (yalnızca bu bilgisayarda saklanır): ").strip()
    me = tg_call(token, "getMe")
    print("Bot bulundu: @%s" % me.get("username"))
    print("2) Telegram'da @%s sohbetini aç ve bota herhangi bir mesaj yaz (örn. merhaba)." % me.get("username"))
    input("Yazdıktan sonra burada Enter'a bas... ")
    chat = None
    for _ in range(6):
        for u in reversed(tg_call(token, "getUpdates", {"timeout": 5})):
            msg = u.get("message") or u.get("channel_post") or {}
            if msg.get("chat", {}).get("id") is not None:
                chat = msg["chat"]
                break
        if chat:
            break
        print("   henüz mesaj görünmüyor, tekrar deniyorum...")
    if not chat:
        raise NotifyError("mesaj bulunamadı: bota bir mesaj yazıp setup'ı yeniden çalıştır")
    cfg = read_json(CONFIG, {}) or {}
    cfg.update({"token": token, "chat_id": chat["id"]})
    for k, v in DEFAULTS.items():
        cfg.setdefault(k, v)
    write_json(CONFIG, cfg)
    send(cfg, "Bağlantı tamam. Day trader bildirimleri bu sohbete gelecek.")
    print("Kaydedildi: %s. Telegram'a deneme mesajı gönderildi." % CONFIG)
    print("Sıradaki: python telegram_notify.py install")
    return 0


def cmd_test(a):
    """A Telegram test message; when e-mail is set up, last week's PDF is e-mailed as well."""
    os.chdir(HERE)
    cfg = load_config()
    lines, code = ["Deneme mesajı: bağlantı çalışıyor."], 0
    try:
        if mail_settings(cfg):
            try:
                today = market_clock([])["date"]
            except NotifyError:
                today = datetime.date.today().isoformat()
            lines.append(job_weekly_mail(cfg, {"date": today}, force=True, dry=a.dry_run))
        else:
            lines.append("E-posta ayarlı değil (SMTP_USER, SMTP_PASS, MAIL_TO); PDF gönderilmedi.")
    except NotifyError as e:
        log("e-posta denemesi HATA: %s" % e)
        lines.append("E-posta denemesi başarısız: %s" % e)
        code = 2
    send(cfg, "\n".join(lines), a.dry_run)
    print("Gönderildi.")
    return code


def cmd_pdf(a):
    """Build the PDF of last week (or of --week); --mail sends it as well."""
    os.chdir(HERE)
    cfg = load_config()
    today = datetime.date.fromisoformat(a.now.split()[0]) if a.now else datetime.date.today()
    if a.mail:
        if not mail_settings(cfg):
            raise NotifyError("e-posta ayarlı değil: SMTP_USER, SMTP_PASS ve MAIL_TO gerekli")
        print(job_weekly_mail(cfg, {"date": today.isoformat()}, force=True, week=a.week))
        return 0
    week_start, week_end, week_id = week_bounds(today, a.week)
    idx, errors = load_index(cfg)
    out, pages = build_weekly_pdf(cfg, week_start, week_end, week_id, idx)
    print("%s (%s sayfa)%s" % (out, pages, "; endeks verisi eksik: %s" % "; ".join(errors) if errors else ""))
    return 0


def cmd_install(a):
    if os.name != "nt":
        raise NotifyError("install yalnızca Windows'ta çalışır")
    d = os.path.dirname(sys.executable)
    pyw = os.path.join(d, "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    today = datetime.date.today()
    start = local_hhmm(today, 7 * 60 + 30)          # 07:30 New York, an hour of slack for the clock change
    cmd = ["schtasks", "/Create", "/F", "/TN", TASK, "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI",
           "/ST", start, "/RI", "5", "/DU", "10:00",
           "/TR", '"%s" "%s" run' % (exe, os.path.abspath(__file__))]
    p = subprocess.run(cmd, capture_output=True)
    out = (p.stdout + p.stderr).decode("mbcs" if os.name == "nt" else "utf-8", "replace").strip()
    if p.returncode != 0:
        raise NotifyError("görev oluşturulamadı: %s" % out)
    print(out)
    print("Görev kuruldu: hafta içi %s'den itibaren 10 saat boyunca 5 dakikada bir." % start)
    print("Bilgisayar açık ve uyanık olmalı. Kaldırmak için: python telegram_notify.py uninstall")
    return 0


def cmd_uninstall(a):
    p = subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK], capture_output=True)
    print((p.stdout + p.stderr).decode("mbcs" if os.name == "nt" else "utf-8", "replace").strip())
    return p.returncode


def cmd_status(a):
    os.chdir(HERE)
    cfg = load_config()
    tok = cfg.get("token") or ""
    print("Token: %s" % (tok[:6] + "..." if tok else "yok (setup çalıştır)"))
    print("Sohbet: %s" % cfg.get("chat_id", "yok"))
    print("İzlenen: %s" % (", ".join(watch_symbols(cfg)) or "izleme listesi boş"))
    print("Durum: %s" % json.dumps(read_json(STATE, {}), ensure_ascii=False))
    if os.path.exists(LOG):
        with open(LOG, encoding="utf-8") as fh:
            print("Son kayıtlar:\n" + "".join(fh.readlines()[-8:]).rstrip())
    return 0


def main():
    ap = argparse.ArgumentParser(description="day-trader-skill -> Telegram")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--dry-run", action="store_true", help="gönderme, ekrana yaz")
    p.add_argument("--now", help='saat sabitle, New York: "2026-10-19 10:15"')
    p.set_defaults(fn=tick)
    p = sub.add_parser("test")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_test)
    p = sub.add_parser("pdf")
    p.add_argument("--week", help="ISO hafta, örn. 2026-W49 (yazılmazsa geçen hafta)")
    p.add_argument("--mail", action="store_true", help="PDF'i e-postayla da gönder")
    p.add_argument("--now", help='tarihi sabitle: "2026-12-07"')
    p.set_defaults(fn=cmd_pdf)
    for name, fn in (("setup", cmd_setup), ("install", cmd_install), ("uninstall", cmd_uninstall),
                     ("status", cmd_status)):
        sub.add_parser(name).set_defaults(fn=fn)
    a = ap.parse_args()
    try:
        return a.fn(a)
    except NotifyError as e:
        log("HATA: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
