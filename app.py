import os
import smtplib
import sqlite3
import threading
import time
from email.message import EmailMessage

from alpaca.data.enums import DataFeed
from alpaca.data.live import StockDataStream
from alpaca.trading.client import TradingClient
from flask import Flask, redirect, render_template_string, request, url_for

app = Flask(__name__)
DB_PATH = "alerts.db"

API_KEY = os.environ.get("ALPACA_API_KEY", "")
SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "")
EMAIL_SENDER = os.environ.get("EMAIL_SENDER", "")
EMAIL_APP_PASSWORD = os.environ.get("EMAIL_APP_PASSWORD", "").replace(" ", "")
EMAIL_RECIPIENT = os.environ.get("EMAIL_RECIPIENT", "") or EMAIL_SENDER

trading_client = TradingClient(API_KEY, SECRET_KEY, paper=True)


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                target_price REAL NOT NULL,
                direction TEXT NOT NULL,
                triggered INTEGER DEFAULT 0
            )
            """
        )


def send_alert_email(symbol: str, target_price: float, current_price: float, direction: str):
    if not EMAIL_SENDER or not EMAIL_APP_PASSWORD or not EMAIL_RECIPIENT:
        print("Missing email env vars; skipping email.")
        return

    msg = EmailMessage()
    msg["Subject"] = f"{symbol} hit ${current_price:.2f}!"
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECIPIENT
    msg.set_content(
        f"It hit the price, yay! {symbol} is now at ${current_price:.2f} "
        f"(your target was {direction} ${target_price:.2f})."
    )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(EMAIL_SENDER, EMAIL_APP_PASSWORD)
        smtp.send_message(msg)


def check_price_against_alerts(symbol: str, price: float):
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, target_price, direction FROM alerts WHERE symbol = ? AND triggered = 0",
            (symbol,),
        ).fetchall()

        for alert_id, target_price, direction in rows:
            hit = (direction == "above" and price >= target_price) or (
                direction == "below" and price <= target_price
            )
            if hit:
                conn.execute("UPDATE alerts SET triggered = 1 WHERE id = ?", (alert_id,))
                conn.commit()
                send_alert_email(symbol, target_price, price, direction)


def stream_worker():
    while True:
        try:
            with sqlite3.connect(DB_PATH) as conn:
                symbols = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT symbol FROM alerts WHERE triggered = 0"
                    ).fetchall()
                ]

            if not symbols:
                time.sleep(5)
                continue

            stream = StockDataStream(API_KEY, SECRET_KEY, feed=DataFeed.IEX)

            async def on_trade(trade):
                sym = trade.symbol.upper()
                price = float(trade.price)
                check_price_against_alerts(sym, price)

            stream.subscribe_trades(on_trade, *symbols)
            stream.run()
        except Exception as exc:
            print("Stream error, retrying:", exc)
            time.sleep(5)


HTML_PAGE = """
<!doctype html>
<html>
<head>
  <title>Dad's Stock Alert Bot</title>
  <style>
    body { font-family: Arial, sans-serif; max-width: 600px; margin: 40px auto; padding: 0 16px; background: #f5f7fb; }
    .card { background: white; padding: 20px; border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); margin-bottom: 20px; }
    input, select, button { padding: 10px; margin: 6px 0; width: 100%; box-sizing: border-box; }
    button { background: #2563eb; color: white; border: none; border-radius: 6px; cursor: pointer; font-weight: bold; }
    .error { color: #b91c1c; background: #fee2e2; padding: 10px; border-radius: 6px; margin-bottom: 12px; }
  </style>
</head>
<body>
  <div class="card">
    <h2>Stock Price Alert Bot</h2>
    {% if error %}<div class="error">{{ error }}</div>{% endif %}
    <form method="post" action="/add">
      <label>Stock Ticker (e.g. NVDA, AAPL)</label>
      <input name="symbol" placeholder="NVDA" required>
      <label>Target Price ($)</label>
      <input name="target_price" type="number" step="0.01" placeholder="140.00" required>
      <label>Alert When Price Goes</label>
      <select name="direction">
        <option value="above">At or Above Target</option>
        <option value="below">At or Below Target</option>
      </select>
      <button type="submit">Set Alert</button>
    </form>
  </div>

  <div class="card">
    <h3>Your Alerts</h3>
    {% for a in alerts %}
      <p>
        <strong>{{ a[1] }}</strong> — {{ a[3] }} ${{ "%.2f"|format(a[2]) }}
        {% if a[4] == 1 %} (Triggered ✅){% else %} (Watching 👀){% endif %}
      </p>
    {% else %}
      <p>No alerts yet.</p>
    {% endfor %}
  </div>
</body>
</html>
"""


@app.route("/")
def index():
    with sqlite3.connect(DB_PATH) as conn:
        alerts = conn.execute(
            "SELECT id, symbol, target_price, direction, triggered FROM alerts ORDER BY id DESC"
        ).fetchall()
    error = request.args.get("error")
    return render_template_string(HTML_PAGE, alerts=alerts, error=error)


@app.route("/add", methods=["POST"])
def add_alert():
    symbol = request.form.get("symbol", "").strip().upper()
    direction = request.form.get("direction", "above")
    try:
        target_price = float(request.form.get("target_price", "0"))
    except ValueError:
        return redirect(url_for("index", error="Enter a valid target price."))

    if not symbol or target_price <= 0:
        return redirect(url_for("index", error="Enter a valid ticker and price."))

    try:
        asset = trading_client.get_asset(symbol)
        if not asset.tradable:
            return redirect(url_for("index", error=f"{symbol} is not a tradable stock."))
    except Exception:
        return redirect(url_for("index", error=f"Error: '{symbol}' isn't a valid stock name."))

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO alerts (symbol, target_price, direction, triggered) VALUES (?, ?, ?, 0)",
            (symbol, target_price, direction),
        )
        conn.commit()

    return redirect(url_for("index"))


init_db()
threading.Thread(target=stream_worker, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
