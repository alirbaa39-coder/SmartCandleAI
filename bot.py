import logging
import os
from datetime import datetime, timezone

import pandas as pd
import yfinance as yf
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, ContextTypes
)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")
TIMEFRAMES = {
    "1m": {"label": "دقيقة واحدة", "interval": "1m", "period": "5d"},
    "5m": {"label": "5 دقائق", "interval": "5m", "period": "5d"},
}
PAIRS = {
    "EUR/USD": "EURUSD=X", "GBP/USD": "GBPUSD=X",
    "USD/JPY": "JPY=X", "AUD/USD": "AUDUSD=X",
    "USD/CHF": "CHF=X", "USD/CAD": "CAD=X",
    "NZD/USD": "NZDUSD=X", "EUR/GBP": "EURGBP=X",
    "EUR/JPY": "EURJPY=X", "GBP/JPY": "GBPJPY=X",
    "EUR/CHF": "EURCHF=X", "GBP/CHF": "GBPCHF=X",
    "AUD/JPY": "AUDJPY=X", "CAD/JPY": "CADJPY=X",
    "EUR/AUD": "EURAUD=X", "GBP/AUD": "GBPAUD=X",
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("smartcandle")


def timeframe_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⏱ دقيقة واحدة", callback_data="tf:1m")],
        [InlineKeyboardButton("⏱ 5 دقائق", callback_data="tf:5m")],
        [InlineKeyboardButton("15 ثانية (غير متاح حالياً)", callback_data="tf:15s")],
    ])


def pair_keyboard():
    rows, row = [], []
    for name in PAIRS:
        row.append(InlineKeyboardButton(name, callback_data=f"pair:{name}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("↩ تغيير الإطار الزمني", callback_data="back:tf")])
    return InlineKeyboardMarkup(rows)


def get_frame(ticker: str, timeframe: str) -> pd.DataFrame:
    settings = TIMEFRAMES[timeframe]
    df = yf.download(
        ticker, period=settings["period"], interval=settings["interval"],
        progress=False, auto_adjust=False, threads=False
    )
    if df is None or df.empty:
        raise ValueError("مصدر الأسعار لم يُرجع بيانات.")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    needed = ["Open", "High", "Low", "Close"]
    if not all(col in df.columns for col in needed):
        raise ValueError("بيانات الشموع غير مكتملة.")
    df = df.dropna(subset=needed)
    if len(df) > 1:
        df = df.iloc[:-1]
    if len(df) < 35:
        raise ValueError("عدد الشموع المتاح غير كافٍ.")
    return df


def analyze(pair: str, ticker: str, timeframe: str) -> str:
    df = get_frame(ticker, timeframe)
    close = df["Close"].astype(float)
    open_ = df["Open"].astype(float)
    ema9 = close.ewm(span=9, adjust=False).mean()
    ema21 = close.ewm(span=21, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-12)
    rsi = float((100 - (100 / (1 + rs))).iloc[-1])
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    macd_signal = macd.ewm(span=9, adjust=False).mean()
    last = float(close.iloc[-1])
    prev = float(close.iloc[-2])
    candle_up = float(close.iloc[-1]) > float(open_.iloc[-1])

    score = 0
    score += 1 if ema9.iloc[-1] > ema21.iloc[-1] else -1
    score += 1 if ema21.iloc[-1] > ema50.iloc[-1] else -1
    score += 1 if last > ema9.iloc[-1] else -1
    score += 1 if macd.iloc[-1] > macd_signal.iloc[-1] else -1
    score += 1 if candle_up else -1
    score += 1 if last > prev else -1

    direction = "صعود 🟢" if score >= 0 else "هبوط 🔴"
    # Agreement score, not a statistically validated win probability.
    confidence = min(76, 50 + abs(score) * 4)
    if 45 <= rsi <= 55:
        confidence = max(50, confidence - 4)
    stamp = datetime.now(timezone.utc).strftime("%H:%M UTC")
    candle_label = "صاعدة" if candle_up else "هابطة"
    return (
        f"📊 *تحليل {pair}*\n"
        f"⏱ *الإطار:* {TIMEFRAMES[timeframe]['label']}\n\n"
        f"*الاتجاه المرجّح:* {direction}\n"
        f"*توافق المؤشرات:* {confidence}%\n"
        f"*RSI:* {rsi:.1f}\n"
        f"*آخر شمعة مغلقة:* {candle_label}\n"
        f"*السعر المرجعي:* {last:.5f}\n"
        f"*وقت التحليل:* {stamp}\n\n"
        "⚠️ النسبة تقدير لتوافق المؤشرات وليست نسبة نجاح مثبتة أو ضماناً. "
        "الأسعار من Yahoo Finance وقد تختلف عن Pocket Option. "
        "أزواج OTC غير مدعومة بهذا المصدر."
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "أهلاً بك في *Smart Candle AI* 👋\n"
        "اختر الإطار الزمني، وبعدها اختر زوج العملات.",
        reply_markup=timeframe_keyboard(), parse_mode="Markdown"
    )


async def timeframe_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    timeframe = query.data.split(":", 1)[1]
    if timeframe == "15s":
        await query.answer("مصدر الأسعار الحالي لا يدعم بيانات 15 ثانية.", show_alert=True)
        return
    await query.answer()
    context.user_data["timeframe"] = timeframe
    await query.edit_message_text(
        f"اختر زوج العملات لتحليله على إطار {TIMEFRAMES[timeframe]['label']}:",
        reply_markup=pair_keyboard()
    )


async def back_to_timeframes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    context.user_data.pop("timeframe", None)
    await query.edit_message_text("اختر الإطار الزمني:", reply_markup=timeframe_keyboard())


async def choose_pair(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer("جارٍ تحليل الزوج...")
    pair = query.data.split(":", 1)[1]
    ticker = PAIRS.get(pair)
    timeframe = context.user_data.get("timeframe")
    if not ticker or not timeframe:
        await query.edit_message_text("ابدأ من جديد عبر /start")
        return
    try:
        result = analyze(pair, ticker, timeframe)
        await query.edit_message_text(
            result, parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔁 تحليل زوج آخر", callback_data="back:pairs")],
                [InlineKeyboardButton("⏱ تغيير الإطار", callback_data="back:tf")],
            ])
        )
    except Exception:
        log.exception("Analysis failed for %s", pair)
        await query.edit_message_text(
            f"تعذّر جلب بيانات {pair} حالياً. جرّب بعد قليل.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 إعادة المحاولة", callback_data=f"pair:{pair}")],
                [InlineKeyboardButton("↩ القائمة", callback_data="back:pairs")],
            ])
        )


async def back_to_pairs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    timeframe = context.user_data.get("timeframe")
    if not timeframe:
        await query.edit_message_text("اختر الإطار الزمني:", reply_markup=timeframe_keyboard())
        return
    await query.edit_message_text(
        f"اختر زوج العملات على إطار {TIMEFRAMES[timeframe]['label']}:",
        reply_markup=pair_keyboard()
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("اكتب /start ثم اختر الإطار الزمني والزوج.")


def main():
    if not TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing.")
    if not WEBHOOK_SECRET:
        raise SystemExit("WEBHOOK_SECRET is missing.")
    external_url = os.getenv("RENDER_EXTERNAL_URL")
    if not external_url:
        raise SystemExit("RENDER_EXTERNAL_URL is missing.")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(timeframe_callback, pattern=r"^tf:"))
    app.add_handler(CallbackQueryHandler(choose_pair, pattern=r"^pair:"))
    app.add_handler(CallbackQueryHandler(back_to_timeframes, pattern=r"^back:tf$"))
    app.add_handler(CallbackQueryHandler(back_to_pairs, pattern=r"^back:pairs$"))
    port = int(os.getenv("PORT", "10000"))
    log.info("Smart Candle AI webhook is starting.")
    app.run_webhook(
        listen="0.0.0.0", port=port, url_path=WEBHOOK_SECRET,
        webhook_url=f"{external_url.rstrip('/')}/{WEBHOOK_SECRET}"
    )


if __name__ == "__main__":
    main()
