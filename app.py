import os
import sqlite3
import threading
import time
from datetime import datetime
from flask import Flask, request, redirect, render_template_string
from alpaca.data.live import StockDataStream

app = Flask(__name__)
DB_PATH = "alerts.db"
latest_prices = {}

def init_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            target_price REAL NOT NULL,
            direction TEXT NOT NULL,
            triggered INTEGER DEFAULT 0,
            hit_time TEXT
        )
    """)
    conn.commit()
    conn.close()

init_db()

HTML = """
<!doctype html>
<html>
<head>
  <title>Stock Bot</title>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    body { font-family: Arial, sans-serif; max-width: 720px; margin: 30px auto; padding: 0 16px; background: #0f172a; color: #f8fafc; }
    input, select, button { padding: 8px 10px; margin: 4px 0; border-radius: 6px; border: 1px solid #334155; }
    input, select { background: #1e293b; color: #f8fafc; }
    button { background: #2563eb; color: white; border: none; cursor: pointer; font-weight: bold; }
    table { width: 100%; border-collapse: collapse; margin-top: 20px; }
    th, td { padding: 10px; border-bottom: 1px solid #334155; text-align: left; }
  </style>
</head>
<body>
  <h2>Live Stock Target Bot</h2>
  <form method="post" action="/add">
    <input name="symbol" placeholder="Ticker (e.g. NVDA)" required>
    <input name="target_price" type="number" step="0.01" placeholder="Target $" required>
    <select name="direction">
      <option value="above">Hit or go above</option>
      <option value="below">Drop to or below</option>
    </select>
    <button type="submit">Add Target</button>
  </form>

  <table>
    <tr><th>Stock</th><th>Live $</th><th>Target</th><th>Status</th><th>Hit Time</th><th></th></tr>
    {% for r in rows %}
    <tr>
      <td><b>{{ r[1] }}</b></td>
      <td>{{ latest_prices.get(r[1], "-") }}</td>
      <td>{{ "≥" if r[3] == "above" else "≤" }} ${{ "%.2f"|format(r[2]) }}</td>
      <td>{{ "HIT" if r[4] else "Watching" }}</td>
      <td>{{ r[5] or "-" }}</td>
      <td><a href="/delete/{{ r[0] }}" style="color:#f87171;">Remove</a></td>
    </tr>
    {% endfor %}
  </table>
</body>
</html>
"""

@app.route("/")
def home():
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute("SELECT * FROM targets ORDER BY id DESC").fetchall()
    conn.close()
    return render_template_string(HTML, rows=rows, latest_prices=latest_prices)

@app.route("/add", methods=["POST"])
def add():
    symbol = request.form["symbol"].strip().upper()
    target_price = float(request.form["target_price"])
    direction = request.form["direction"]
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "INSERT INTO targets (symbol, target_price, direction) VALUES (?, ?, ?)",
        (symbol, target_price, direction),
    )
    conn.commit()
    conn.close()
    return redirect("/")

@app.route("/delete/<int:item_id>")
def delete(item_id):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("DELETE FROM targets WHERE id = ?", (item_id,))
    conn.commit()
    conn.close()
    return redirect("/")

async def handle_trade(trade):
    sym = trade.symbol.upper()
    price = float(trade.price)
    latest_prices[sym] = f"${price:.2f}"
    hit_now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT id, target_price, direction FROM targets WHERE symbol = ? AND triggered = 0",
        (sym,),
    ).fetchall()

    for tid, target, direction in rows:
        hit = (direction == "above" and price >= target) or (direction == "below" and price <= target)
        if hit:
            cur.execute(
                "UPDATE targets SET triggered = 1, hit_time = ? WHERE id = ?",
                (hit_now, tid),
            )
            print(f"ALERT: {sym} hit ${price:.2f} (target {target}) at {hit_now}", flush=True)
    conn.commit()
    conn.close()

def start_stream():
    key = os.getenv("ALPACA_API_KEY")
    secret = os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        print("Waiting for ALPACA_API_KEY and ALPACA_SECRET_KEY...", flush=True)
        return

    while True:
        try:
            conn = sqlite3.connect(DB_PATH)
            symbols = [r[0] for r in conn.execute("SELECT DISTINCT symbol FROM targets WHERE triggered = 0").fetchall()]
            conn.close()
            if symbols:
                stream = StockDataStream(key, secret)
                stream.subscribe_trades(handle_trade, *symbols)
                stream.run()
        except Exception as e:
            print("Stream retry:", e, flush=True)
        time.sleep(5)

threading.Thread(target=start_stream, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)))
