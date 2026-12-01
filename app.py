import os
import sqlite3
import threading
import smtplib
from email.message import EmailMessage
from flask import Flask, request, redirect, render_template_string

from alpaca.data.live import StockDataStream
from alpaca.data.enums import DataFeed
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import GetAssetsRequest
from alpaca.trading.enums import AssetClass, AssetStatus

app = Flask(__name__)
DB_PATH = "alerts.db"

ALPACA_API_KEY = os.environ.get("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "")
EMAIL_SENDER = os.environ.get("EMAIL_SENDER", "")
EMAIL_APP_PASSWORD = os.environ.get("EMAIL_APP_PASSWORD", "")
EMAIL_RECIPIENT = os.environ.get("EMAIL_RECIPIENT") or EMAIL_SENDER

HTML_PAGE = """
<!doctype html>
<html>
<head>
  <title>Stock Price Alert Bot</title>
  <style>
    body { font-family: Arial, sans-serif; max-width: 650px; margin: 40px auto; padding: 0 16px; background: #f7f8fa; }
    .card { background: white; padding: 20px; border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); margin-bottom: 20px; }
    label { display: block; margin-top: 12px; font-weight: bold; }
    input, select, button { width: 100%; padding: 10px; margin-top: 6px; border-radius: 6px; border: 1px solid #ccc; box-sizing: border-box; }
    button { background: #2563eb; color: white; border: none; font-weight: bold; cursor: pointer; margin-top: 14px; }
    button:hover { background: #1d4ed8; }
    .error { background: #fee2e2; color: #991b1b; padding: 10px; border-radius: 6px; margin-bottom: 14px; }
    .alert-item { padding: 12px 0; border-bottom: 1px solid #eee; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .alert-item:last-child { border-bottom: none; }
    .badge { font-size: 12px; padding: 4px 8px; border-radius: 999px; background: #e5e7eb; }
    .edit-form { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
    .edit-form input, .edit-form select { width: auto; padding: 6px 8px; margin-top: 0; }
    .btn-small { width: auto; padding: 6px 10px; margin-top: 0; font-size: 13px; }
    .btn-delete { background: #dc2626; }
    .btn-delete:hover { background: #b91c1c; }
  </style>
</head>
<body>
  <div class="card">
    <h2>Stock Price Alert Bot</h2>
    {% if error %}
      <div class="error">{{ error }}</div>
    {% endif %}
    <form method="POST" action="/add">
      <label>Stock Ticker (e.g. NVDA, AAPL)</label>
      <input type="text" name="symbol" placeholder="NVDA" required>

      <label>Target Price ($)</label>
      <input type="number" step="0.01" min="0.01" name="target_price" placeholder="140.00" required>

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
    {% if alerts %}
      {% for a in alerts %}
        <div class="alert-item">
          <div>
            <strong>{{ a["symbol"] }}</strong> — {{ a["direction"] }} ${{ "%.2f"|format(a["target_price"]) }}
            <span class="badge">{{ "Triggered ✅" if a["triggered"] else "Watching 👀" }}</span>
          </div>
          <form class="edit-form" method="POST" action="/edit/{{ a['id'] }}">
            <input type="number" step="0.01" min="0.01" name="target_price" value="{{ a['target_price'] }}" required>
            <select name="direction">
              <option value="above" {% if a["direction"] == "above" %}selected{% endif %}>Above</option>
              <option value="below" {% if a["direction"] == "below" %}selected{% endif %}>Below</option>
            </select>
            <button type="submit" class="btn-small">Save</button>
          </form>
          <form method="POST" action="/delete/{{ a['id'] }}" style="margin:0;">
            <button type="submit" class="btn-small btn-delete">Delete</button>
          </form>
        </div>
      {% endfor %}
    {% else %}
      <p>No alerts yet.</p>
    {% endif %}
  </div>
</body>
</html>
"""

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                target_price REAL NOT NULL,
                direction TEXT NOT NULL,
                triggered INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.commit()

def is_valid_ticker(symbol: str) -> bool:
    if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
        return True
    try:
        client = TradingClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, paper=True)
        request_params = GetAssetsRequest(asset_class=AssetClass.US_EQUITY, status=AssetStatus.ACTIVE)
        assets = client.get_all_assets(request_params)
        valid_symbols = {a.symbol.upper() for a in assets if a.tradable}
        return symbol.upper() in valid_symbols
    except Exception as e:
        print("Ticker check error:", e)
        return False

def send_alert_email(symbol: str, price: float, target_price: float, direction: str):
    if not (EMAIL_SENDER and EMAIL_APP_PASSWORD and EMAIL_RECIPIENT):
        print("Email env vars missing; skipping email.")
        return

    msg = EmailMessage()
    msg["Subject"] = f"Stock Alert: {symbol} hit ${price:.2f}!"
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECIPIENT
    msg.set_content(
        f"{symbol} is now trading at ${price:.2f}, which is {direction} your target of ${target_price:.2f}."
    )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(EMAIL_SENDER, EMAIL_APP_PASSWORD)
        smtp.send_message(msg)

def get_active_symbols():
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT DISTINCT symbol FROM alerts WHERE triggered = 0").fetchall()
        return [r[0] for r in rows]

async def handle_trade(trade):
    symbol = trade.symbol.upper()
    price = float(trade.price)

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM alerts WHERE symbol = ? AND triggered = 0", (symbol,)
        ).fetchall()

        for row in rows:
            target = float(row["target_price"])
            hit = (row["direction"] == "above" and price >= target) or (
                row["direction"] == "below" and price <= target
            )
            if hit:
                conn.execute("UPDATE alerts SET triggered = 1 WHERE id = ?", (row["id"],))
                conn.commit()
                try:
                    send_alert_email(symbol, price, target, row["direction"])
                except Exception as e:
                    print("Email send error:", e)

def stream_worker():
    if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
        print("Alpaca keys missing; stream not started.")
        return

    stream = StockDataStream(ALPACA_API_KEY, ALPACA_SECRET_KEY, feed=DataFeed.IEX)
    watched = set()

    while True:
        current = set(get_active_symbols())
        new_syms = current - watched
        if new_syms:
            for sym in new_syms:
                stream.subscribe_trades(handle_trade, sym)
            watched = current
        if watched and not stream._running:
            try:
                stream.run()
            except Exception as e:
                print("Stream error:", e)
        threading.Event().wait(5)

@app.route("/", methods=["GET"])
def index():
    error = request.args.get("error")
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        alerts = conn.execute("SELECT * FROM alerts ORDER BY id DESC").fetchall()
    return render_template_string(HTML_PAGE, alerts=alerts, error=error)

@app.route("/add", methods=["POST"])
def add_alert():
    symbol = request.form.get("symbol", "").strip().upper()
    direction = request.form.get("direction", "above").strip().lower()
    raw_price = request.form.get("target_price", "").strip()

    try:
        target_price = float(raw_price)
        if target_price <= 0:
            raise ValueError()
    except ValueError:
        return redirect("/?error=Please+enter+a+valid+positive+price.")

    if not symbol or not is_valid_ticker(symbol):
        return redirect(f"/?error={symbol}+is+not+a+valid+tradable+stock+ticker.")

    if direction not in ("above", "below"):
        direction = "above"

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO alerts (symbol, target_price, direction, triggered) VALUES (?, ?, ?, 0)",
            (symbol, target_price, direction),
        )
        conn.commit()

    return redirect("/")

@app.route("/edit/<int:alert_id>", methods=["POST"])
def edit_alert(alert_id):
    direction = request.form.get("direction", "above").strip().lower()
    raw_price = request.form.get("target_price", "").strip()

    try:
        target_price = float(raw_price)
        if target_price <= 0:
            raise ValueError()
    except ValueError:
        return redirect("/?error=Please+enter+a+valid+positive+price.")

    if direction not in ("above", "below"):
        direction = "above"

    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE alerts SET target_price = ?, direction = ?, triggered = 0 WHERE id = ?",
            (target_price, direction, alert_id),
        )
        conn.commit()

    return redirect("/")

@app.route("/delete/<int:alert_id>", methods=["POST"])
def delete_alert(alert_id):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))
        conn.commit()
    return redirect("/")

init_db()
threading.Thread(target=stream_worker, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)
