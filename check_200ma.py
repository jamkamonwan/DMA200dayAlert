import json
import os
from datetime import datetime, timedelta, timezone
import pandas as pd
import requests
import yfinance as yf

# ==========================================
# 1. ตั้งค่าพอร์ตตามแผน Core-Satellite
# ==========================================
CORE_ASSETS = {
    "VOO": {"signal_ticker": "VOO", "name": "VOO (S&P 500)"},
    "QQQ": {"signal_ticker": "QQQ", "name": "QQQ (Nasdaq-100)"},
    "USD": {"signal_ticker": "SOXX", "name": "USD (2x Chip | อิงสัญญาณ SOXX)"},
}

SATELLITE_ASSETS = [
    "TSM", "RCL", "ORCL", "AEHR", "PLTR",
    "AMZN", "SOFI", "AAPL", "GOOGL", "PANW"
]

NEAR_THRESHOLD = 0.02  # กรอบเฝ้าระวัง +-2% รอบเส้น 200-MA
STATE_FILE = "state.json"

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                return {}
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def get_zone(price, ma200):
    diff_pct = (price - ma200) / ma200
    if diff_pct > NEAR_THRESHOLD:
        return "ABOVE", diff_pct
    elif diff_pct < -NEAR_THRESHOLD:
        return "BELOW", diff_pct
    else:
        return "NEAR", diff_pct


def analyze_ticker(ticker):
    df = yf.download(ticker, period="1y", interval="1d", auto_adjust=True, progress=False)
    if df.empty or len(df) < 200:
        return None
    close = df["Close"].squeeze().dropna()
    ma200 = close.rolling(window=200).mean().iloc[-1]
    latest_price = float(close.iloc[-1])
    zone, diff_pct = get_zone(latest_price, float(ma200))
    return {
        "price": latest_price,
        "ma200": float(ma200),
        "zone": zone,
        "diff_pct": diff_pct * 100
    }


def format_core_action(ticker, old_zone, new_zone, diff_pct):
    zone_th = {"ABOVE": "เหนือเส้น", "NEAR": "ใกล้เส้น", "BELOW": "หลุดเส้น"}
    header = f"• <b>{ticker}</b> ({zone_th.get(old_zone, 'เริ่มต้น')} -> {zone_th[new_zone]} | {diff_pct:+.2f}%)"
    if ticker == "USD":
        if new_zone == "BELOW":
            advice = "↳ กลุ่มชิปหลุด 200-MA: <b>หยุดเติมเงิน USD ชั่วคราว</b>"
        elif new_zone == "ABOVE":
            advice = "↳ กลุ่มชิปกลับมายืนเหนือ 200-MA: <b>กลับมาสะสม USD ได้</b>"
        else:
            advice = "↳ กลุ่มชิปเข้าใกล้เส้น 200-MA: เฝ้าระวังความผันผวน"
    else:
        if new_zone == "BELOW":
            advice = "↳ ทยอยสะสมอย่างระมัดระวัง / เก็บเงินสดใน SGOV รอจังหวะ"
        elif new_zone == "NEAR":
            advice = "↳ ย่อตัวใกล้แนวรับ 200-MA: จับตาดูจังหวะเพิ่มไม้"
        else:
            advice = "↳ กลับมายืนเหนือเทรนด์ขาขึ้น: DCA ตามแผนปกติ"
    return f"{header}\n  {advice}"


def format_satellite_action(ticker, old_zone, new_zone, diff_pct):
    zone_th = {"ABOVE": "เหนือเส้น", "NEAR": "ใกล้เส้น", "BELOW": "หลุดเส้น"}
    header = f"• <b>{ticker}</b> ({zone_th.get(old_zone, 'เริ่มต้น')} -> {zone_th[new_zone]} | {diff_pct:+.2f}%)"
    if new_zone == "BELOW":
        advice = "↳ <b>เข้าเงื่อนไขพิจารณาขายทำกำไร / ลดพอร์ต</b>"
    elif new_zone == "NEAR":
        advice = "↳ กำลังทดสอบแนวรับ 200-MA เตรียมวางแผนล่วงหน้า"
    else:
        advice = "↳ กลับมายืนเหนือเส้น 200-MA ได้อีกครั้ง"
    return f"{header}\n  {advice}"


def send_telegram(message):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Missing Telegram credentials. Message preview:\n", message)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML"
    }
    res = requests.post(url, json=payload, timeout=15)
    res.raise_for_status()


def main():
    old_state = load_state()
    new_state = dict(old_state)

    core_alerts = []
    sat_alerts = []
    failed = []

    for asset, cfg in CORE_ASSETS.items():
        info = analyze_ticker(cfg["signal_ticker"])
        if not info:
            failed.append(asset)
            continue
        prev_zone = old_state.get(asset)
        curr_zone = info["zone"]
        new_state[asset] = curr_zone

        if prev_zone != curr_zone:
            core_alerts.append(
                format_core_action(cfg["name"], prev_zone, curr_zone, info["diff_pct"])
            )

    for ticker in SATELLITE_ASSETS:
        info = analyze_ticker(ticker)
        if not info:
            failed.append(ticker)
            continue
        prev_zone = old_state.get(ticker)
        curr_zone = info["zone"]
        new_state[ticker] = curr_zone

        if prev_zone != curr_zone:
            sat_alerts.append(
                format_satellite_action(ticker, prev_zone, curr_zone, info["diff_pct"])
            )

    save_state(new_state)

    bkk_now = datetime.now(timezone(timedelta(hours=7)))
    failed_note = f"\n\n⚠️ ดึงข้อมูลไม่ได้: {', '.join(failed)}" if failed else ""
    status = "ดึงข้อมูลได้ไม่ครบ ตัวที่เช็กได้" if failed else "ระบบทำงานปกติ วันนี้"

    if core_alerts or sat_alerts:
        lines = [f"<b>200-MA Portfolio Alert</b> ({bkk_now.strftime('%d/%m/%Y')})\n"]
        if core_alerts:
            lines.append("<b>1. พอร์ตหลักถือยาว (Core):</b>")
            lines.extend(core_alerts)
            lines.append("")
        if sat_alerts:
            lines.append("<b>2. หุ้นรายตัว (Satellite — จังหวะขายทำเงิน):</b>")
            lines.extend(sat_alerts)
        send_telegram("\n".join(lines) + failed_note)
    elif bkk_now.weekday() == 2:  # วันพุธ (เวลาไทย): ส่งข้อความเช็กว่าระบบยังทำงาน
        send_telegram(
            f"<b>200-MA Weekly Check ({bkk_now.strftime('%d/%m/%Y')})</b>\n"
            f"{status}ไม่มีหุ้นหรือ ETF ตัวไหนเปลี่ยนสถานะเทียบกับเส้น 200 วันครับ{failed_note}"
        )


if __name__ == "__main__":
    main()
