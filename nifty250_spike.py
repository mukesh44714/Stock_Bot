"""Sudden bullish volume spike scanner for Nifty LargeMidcap 250.
Needs india_bull_alert.py in the same folder (for Telegram + settings).
Files: nifty250.csv  = constituents CSV downloaded from NSE (has a 'Symbol' column)
       shortlist.txt = optional, NSE symbols from your Screener result, one per line
Run:   python nifty250_spike.py [--dry-run]
"""
import json, sys
from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd

from india_bull_alert import IST, send

BAR_MIN = 5
LOOKBACK = 7            # trading days to compare with
SPIKE = 3.0             # candle volume vs same time on those days
DAY_SPIKE = 1.5         # today's volume so far vs same period on those days
MIN_MOVE = 0.5          # candle price rise, %
STATE = Path("spike_state.json")


def universe():
    if not Path("nifty250.csv").exists():
        sys.exit("nifty250.csv not found: download the constituents list from NSE")
    syms = pd.read_csv("nifty250.csv")["Symbol"].dropna().str.strip().tolist()
    short = Path("shortlist.txt")
    if short.exists():
        wanted = {x.strip().upper() for x in short.read_text().split() if x.strip()}
        syms = [s for s in syms if s in wanted]
    return syms


def spike(df, now):
    df = df.dropna()
    df = df[df.index + timedelta(minutes=BAR_MIN) <= now]
    if df.empty:
        return None
    ts, last = df.index[-1], df.iloc[-1]
    if ts.date() != now.date() or now - ts > timedelta(minutes=20):
        return None
    days = sorted({d for d in df.index.date if d < ts.date()})[-LOOKBACK:]
    if len(days) < LOOKBACK:
        return None
    past = df[[d in days for d in df.index.date]]
    base = past[past.index.time == ts.time()].Volume.mean()
    so_far = past[past.index.time <= ts.time()]
    day_base = so_far.Volume.groupby(so_far.index.date).sum().mean()
    if not base > 0 or not day_base > 0:
        return None
    today = df[df.index.date == ts.date()].Volume.sum()
    move = (last.Close / last.Open - 1) * 100
    x, day_x = last.Volume / base, today / day_base
    if x < SPIKE or day_x < DAY_SPIKE or move < MIN_MOVE:
        return None
    daily = past.Volume.groupby(past.index.date).sum()
    return dict(x=x, day_x=day_x, move=move, price=last.Close, time=ts.strftime("%H:%M"),
                daily=daily, today=today)


def message(sym, s):
    rows = "\n".join(f"{d:%d %b}: {v / 1e5:.2f} L" for d, v in s["daily"].items())
    return (f"🚀 VOLUME SPIKE: {sym}\n{s['time']} IST | ₹{s['price']:.2f} | +{s['move']:.2f}%\n"
            f"Candle volume: {s['x']:.1f}x | Day so far: {s['day_x']:.1f}x\n\n"
            f"Last {LOOKBACK} days volume:\n{rows}\nToday so far: {s['today'] / 1e5:.2f} L")


def main():
    dry = "--dry-run" in sys.argv
    now = datetime.now(IST)
    if now.weekday() > 4 or not time(9, 20) <= now.time() <= time(15, 40):
        print("Market closed"); return
    syms = universe()
    if not syms:
        sys.exit("No symbols to scan")

    import yfinance as yf
    data = yf.download([s + ".NS" for s in syms], period="1mo", interval=f"{BAR_MIN}m",
                       group_by="ticker", auto_adjust=False, progress=False, threads=True)
    if data.empty:
        sys.exit("No data from Yahoo")
    data.index = data.index.tz_convert(IST)

    today = now.date().isoformat()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    sent = set(state.get(today, []))
    for sym in syms:
        try:
            s = spike(data[sym + ".NS"], now)
        except KeyError:
            continue
        if not s or sym in sent:      # one alert per stock per day
            continue
        print(message(sym, s))
        if not dry:
            send(message(sym, s))
            sent.add(sym)
            STATE.write_text(json.dumps({today: sorted(sent)}))
    print(f"Scanned {len(syms)} stocks at {now:%H:%M}")


if __name__ == "__main__":
    main()
