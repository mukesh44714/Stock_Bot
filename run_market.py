"""Starts at 9:00 IST, scans every 5 minutes until close.
Run:  python run_market.py            (stops 15:40)
      python run_market.py 12:30      (stops at the given time)
"""
import subprocess, sys, time as t
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SCANNERS = ["india_bull_alert.py", "nifty250_spike.py"]
START = time(9, 0)


def main():
    end = time.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else time(15, 40)
    now = datetime.now(IST)
    if now.weekday() > 4 or now.time() > end:
        print("Nothing to do"); return
    start = datetime.combine(now.date(), START, IST)
    if now < start:
        t.sleep((start - now).total_seconds())
        subprocess.run([sys.executable, "-c",
                        "from india_bull_alert import send; send('⏰ Scanner started. Market opens 9:15.')"])
    while datetime.now(IST).time() <= end:
        for script in SCANNERS:
            try:
                subprocess.run([sys.executable, script], timeout=240)
            except subprocess.TimeoutExpired:
                print(script, "timed out")
        now = datetime.now(IST)
        # next 5-minute mark + 20 seconds, so the candle has closed
        nxt = now.replace(second=20, microsecond=0) + timedelta(minutes=5 - now.minute % 5)
        t.sleep(max((nxt - datetime.now(IST)).total_seconds(), 0))


if __name__ == "__main__":
    main()
