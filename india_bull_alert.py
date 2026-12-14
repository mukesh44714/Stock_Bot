"""Bullish-only NSE scanner: liquidity + relative volume + previous-day volume profile -> Telegram.
pip install yfinance pandas numpy requests
Run:  python india_bull_alert.py [--test | --dry-run]
"""
import json, os, sys
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
BAR_MIN = 5
MIN_AVG_VALUE_CR = 100   # liquidity: average daily traded value, Rs crore
MIN_RVOL = 2.0           # volume vs same time of day on earlier days
RR = 2.0                 # target = RR x risk
STATE = Path("alert_state.json")

SYMBOLS = """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE BAJAJFINSV BEL
BHARTIARTL CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE HINDALCO
HINDUNILVR ICICIBANK INDIGO INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M MARUTI MAXHEALTH NESTLEIND
NTPC ONGC POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA TATACONSUM TMPV TATASTEEL TCS TECHM
TITAN TRENT ULTRACEMCO WIPRO""".split()


def volume_profile(day, bins=50, area=0.70):
    """Return (VAL, POC, VAH). Each candle's volume is spread over its high-low range."""
    lo, hi = day.Low.min(), day.High.max()
    if hi <= lo or day.Volume.sum() <= 0:
        return None
    edges = np.linspace(lo, hi, bins + 1)
    vol = np.zeros(bins)
    for r in day.itertuples():
        a = max(np.searchsorted(edges, r.Low, "right") - 1, 0)
        b = min(np.searchsorted(edges, r.High, "left"), bins)
        b = max(b, a + 1)
        vol[a:b] += r.Volume / (b - a)
    poc = int(vol.argmax())
    l = h = poc
    total = vol[poc]
    while total < area * vol.sum():
        below = vol[l - 1] if l > 0 else -1
        above = vol[h + 1] if h < bins - 1 else -1
        if above >= below:
            h += 1; total += above
        else:
            l -= 1; total += below
    return edges[l], (edges[poc] + edges[poc + 1]) / 2, edges[h + 1]


def check(df, now):
    """Return a signal dict for the last completed candle, or None."""
    df = df.dropna()
    df = df[df.index + timedelta(minutes=BAR_MIN) <= now]
    if len(df) < 100:
        return None
    last, ts = df.iloc[-1], df.index[-1]
    # skip stale data (holiday, feed delay)
    if ts.date() != now.date() or now - ts > timedelta(minutes=20):
        return None

    past = df[df.index.date < ts.date()]
    today = df[df.index.date == ts.date()]
    days = sorted(set(past.index.date))[-20:]
    past = past[np.isin(past.index.date, days)]
    if len(days) < 10:
        return None

    value_cr = (past.Close * past.Volume).groupby(past.index.date).sum().mean() / 1e7
    if value_cr < MIN_AVG_VALUE_CR:
        return None

    same_time = past[past.index.time == ts.time()].Volume
    if same_time.mean() <= 0 or np.isnan(same_time.mean()):
        return None
    rvol = last.Volume / same_time.mean()

    typical = (today.High + today.Low + today.Close) / 3
    vwap = (typical * today.Volume).sum() / today.Volume.sum()

    rng = last.High - last.Low
    strong = rng > 0 and last.Close > last.Open and (last.Close - last.Low) / rng >= 0.7
    if not (rvol >= MIN_RVOL and strong and last.Close > vwap):
        return None

    prev = past[past.index.date == days[-1]]
    profile = volume_profile(prev)
    if not profile:
        return None
    val, poc, vah = profile
    prev_close_bar = today.Close.iloc[-2] if len(today) > 1 else prev.Close.iloc[-1]
    pdl = prev.Low.min()

    if prev_close_bar <= vah < last.Close:
        setup = "Value Area High breakout"
    elif last.Low < pdl < last.Close:
        setup = "Liquidity sweep of previous day low, reclaimed"
    elif last.Low < val < last.Close:
        setup = "Value Area Low reclaim"
    else:
        return None

    entry = float(last.Close)
    sl = float(last.Low) * 0.999
    return dict(setup=setup, entry=entry, sl=sl, target=entry + RR * (entry - sl),
                rvol=float(rvol), value_cr=float(value_cr), vwap=float(vwap),
                val=float(val), poc=float(poc), vah=float(vah), time=ts.strftime("%H:%M"))


def message(sym, s):
    return (f"🟢 BULL ALERT: {sym}\n{s['setup']}\n"
            f"Candle: {s['time']} IST ({BAR_MIN}m)\n"
            f"Price: ₹{s['entry']:.2f} | SL: ₹{s['sl']:.2f} | Target: ₹{s['target']:.2f}\n"
            f"Volume: {s['rvol']:.1f}x | Avg value: ₹{s['value_cr']:.0f} Cr | VWAP: ₹{s['vwap']:.2f}\n"
            f"Prev day VAL {s['val']:.2f} / POC {s['poc']:.2f} / VAH {s['vah']:.2f}")


def send(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        sys.exit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID")
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": text}, timeout=20)
    if not r.ok:
        sys.exit(f"Telegram error {r.status_code}: {r.text}")


def main():
    if "--test" in sys.argv:
        return send("✅ India bull alert bot is connected")
    dry = "--dry-run" in sys.argv
    now = datetime.now(IST)
    if now.weekday() > 4 or not time(9, 20) <= now.time() <= time(15, 40):
        print("Market closed"); return

    import yfinance as yf
    data = yf.download([s + ".NS" for s in SYMBOLS], period="59d", interval=f"{BAR_MIN}m",
                       group_by="ticker", auto_adjust=False, progress=False, threads=True)
    if data.empty:
        sys.exit("No data from Yahoo")
    data.index = data.index.tz_convert(IST)

    today = now.date().isoformat()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    sent = set(state.get(today, []))
    for sym in SYMBOLS:
        try:
            s = check(data[sym + ".NS"], now)
        except KeyError:
            continue
        key = f"{sym}|{s['setup']}" if s else None
        if not s or key in sent:
            continue
        print(message(sym, s))
        if not dry:
            send(message(sym, s))
            sent.add(key)
            STATE.write_text(json.dumps({today: sorted(sent)}))
    print(f"Scan done {now:%H:%M}")


if __name__ == "__main__":
    main()
