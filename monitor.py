import json
import os
import smtplib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestTradeRequest
from alpaca.data.enums import DataFeed


def send_email(subject: str, body: str) -> None:
    gmail_user = os.environ["GMAIL_USER"]
    gmail_app_password = os.environ["GMAIL_APP_PASSWORD"]
    to_email = os.environ.get("ALERT_TO_EMAIL", gmail_user)

    msg = MIMEMultipart()
    msg["From"] = gmail_user
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, gmail_app_password)
        server.sendmail(gmail_user, to_email, msg.as_string())


def main() -> None:
    api_key = os.environ["ALPACA_API_KEY"]
    secret_key = os.environ["ALPACA_SECRET_KEY"]

    with open("watchlist.json", "r", encoding="utf-8") as f:
        watchlist = json.load(f)

    if not watchlist:
        print("Watchlist is empty.")
        return

    client = StockHistoricalDataClient(api_key, secret_key)
    symbols = list(watchlist.keys())

    req = StockLatestTradeRequest(symbol_or_symbols=symbols, feed=DataFeed.IEX)
    trades = client.get_stock_latest_trade(req)

    calgary_time = datetime.now(timezone.utc).astimezone(ZoneInfo("America/Edmonton"))
    print(f"Scan time: {calgary_time.strftime('%Y-%m-%d %H:%M:%S %Z')}")

    for symbol, rules in watchlist.items():
        if symbol not in trades:
            print(f"{symbol}: no trade data returned.")
            continue

        price = float(trades[symbol].price)
        target = float(rules["target"])
        print(f"{symbol}: latest ${price:.2f} | target ${target:.2f}")

        if price >= target:
            subject = f"Stock Alert: {symbol} reached ${price:.2f} (Target ${target:.2f})"
            body = (
                f"Stock: {symbol}\n"
                f"Latest Price: ${price:.2f}\n"
                f"Target Price: ${target:.2f}\n"
                f"Checked at: {calgary_time.strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
            )
            send_email(subject, body)
            print(f"Email sent for {symbol}!")


if __name__ == "__main__":
    main()
