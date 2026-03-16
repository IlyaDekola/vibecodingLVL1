#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
from dotenv import load_dotenv
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("CHAT_ID", "")

import asyncio
import logging
import traceback
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional
import pandas as pd
import requests
import time

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, ContextTypes, CallbackContext, Defaults
)

# ═══════════════════════════════════════════════════════════════════
# КОНФИГУРАЦИЯ
# ═══════════════════════════════════════════════════════════════════

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

CHECK_INTERVAL_MINUTES = 60  # период статуса

# ═══════════════════════════════════════════════════════════════════
# ВЫБРАННЫЕ АКТИВЫ (Maya System V3)
# BTC/ETH с MEXC, золото с Bybit
# ═══════════════════════════════════════════════════════════════════

WATCHED_SYMBOLS = {
    "BTCUSDT":  {"name": "BTC/USDT",         "emoji": "", "source": "MEXC"},
    "ETHUSDT":  {"name": "ETH/USDT",         "emoji": "", "source": "MEXC"},
    "XAUTUSDT": {"name": "GOLD/USDT",        "emoji": "", "source": "BYBIT"},
}

# ═══════════════════════════════════════════════════════════════════
# ТЕХНИЧЕСКИЙ АНАЛИЗ
# ═══════════════════════════════════════════════════════════════════

class TechnicalAnalyzer:
    @staticmethod
    def ema(series: pd.Series, period: int) -> pd.Series:
        return series.ewm(span=period, adjust=False).mean()

    @staticmethod
    def rsi(series: pd.Series, period: int = 14) -> pd.Series:
        delta = series.diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)
        avg_gain = gain.ewm(com=period - 1, min_periods=period).mean()
        avg_loss = loss.ewm(com=period - 1, min_periods=period).mean()
        rs = avg_gain / avg_loss
        return 100 - (100 / (1 + rs))

    @staticmethod
    def macd(series: pd.Series, fast=12, slow=26, signal=9):
        ema_fast = series.ewm(span=fast, adjust=False).mean()
        ema_slow = series.ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    @staticmethod
    def bollinger_bands(series: pd.Series, period=20, std_dev=2):
        sma = series.rolling(window=period).mean()
        std = series.rolling(window=period).std()
        upper = sma + (std * std_dev)
        lower = sma - (std * std_dev)
        return upper, sma, lower

class TrendDetector:
    def __init__(self):
        self.ta = TechnicalAnalyzer()
        self.previous_signals: Dict[str, str] = {}

    def analyze(self, df: pd.DataFrame, symbol: str) -> Optional[Dict]:
        if len(df) < 210:
            return None

        close = df["close"]

        ema_20 = self.ta.ema(close, 20)
        ema_50 = self.ta.ema(close, 50)
        ema_200 = self.ta.ema(close, 200)
        rsi_14 = self.ta.rsi(close, 14)
        macd_line, signal_line, macd_hist = self.ta.macd(close)
        bb_upper, bb_mid, bb_lower = self.ta.bollinger_bands(close)

        current_price = close.iloc[-1]
        curr_ema20 = ema_20.iloc[-1]
        curr_ema50 = ema_50.iloc[-1]
        curr_ema200 = ema_200.iloc[-1]
        curr_rsi = rsi_14.iloc[-1]
        curr_macd = macd_line.iloc[-1]
        curr_signal = signal_line.iloc[-1]
        curr_macd_hist = macd_hist.iloc[-1]
        prev_macd_hist = macd_hist.iloc[-2]
        curr_bb_upper = bb_upper.iloc[-1]
        curr_bb_lower = bb_lower.iloc[-1]

        score = 0
        signals = []

        if curr_ema20 > curr_ema50 > curr_ema200:
            score += 30
            signals.append("📈 EMA: бычье выравнивание (20>50>200)")
        elif curr_ema20 < curr_ema50 < curr_ema200:
            score -= 30
            signals.append("📉 EMA: медвежье выравнивание (20<50<200)")

        if curr_rsi > 70:
            score -= 15
            signals.append(f"🔴 RSI перекуплен: {curr_rsi:.1f}")
        elif curr_rsi < 30:
            score += 15
            signals.append(f"🟢 RSI перепродан: {curr_rsi:.1f}")

        if curr_macd > curr_signal and prev_macd_hist <= 0 and curr_macd_hist > 0:
            score += 25
            signals.append("🚀 MACD: бычье пересечение")
        elif curr_macd < curr_signal and prev_macd_hist >= 0 and curr_macd_hist < 0:
            score -= 25
            signals.append("💥 MACD: медвежье пересечение")

        if current_price >= curr_bb_upper:
            score -= 10
            signals.append("🔴 Цена у верхней полосы Боллинджера")
        elif current_price <= curr_bb_lower:
            score += 10
            signals.append("🟢 Цена у нижней полосы Боллинджера")

        pct_change_24h = ((current_price - close.iloc[-24]) / close.iloc[-24]) * 100 if len(close) >= 24 else 0

        if score >= 40:
            trend = "STRONG_BULL"
            trend_text = "🟢🟢 СИЛЬНЫЙ БЫЧИЙ ТРЕНД"
        elif score >= 20:
            trend = "BULL"
            trend_text = "🟢 БЫЧИЙ ТРЕНД"
        elif score <= -40:
            trend = "STRONG_BEAR"
            trend_text = "🔴🔴 СИЛЬНЫЙ МЕДВЕЖИЙ ТРЕНД"
        elif score <= -20:
            trend = "BEAR"
            trend_text = "🔴 МЕДВЕЖИЙ ТРЕНД"
        else:
            trend = "NEUTRAL"
            trend_text = "⚪ НЕЙТРАЛЬНЫЙ / БОКОВОЙ"

        prev_trend = self.previous_signals.get(symbol)
        trend_changed = prev_trend is not None and prev_trend != trend
        self.previous_signals[symbol] = trend

        if trend_changed or prev_trend is None:
            return {
                "symbol": symbol,
                "trend": trend,
                "trend_text": trend_text,
                "score": score,
                "price": current_price,
                "signals": signals,
                "rsi": curr_rsi,
                "pct_24h": pct_change_24h,
                "trend_changed": trend_changed,
                "prev_trend": prev_trend,
            }
        return None

# ═══════════════════════════════════════════════════════════════════
# ЗАГРУЗКА ДАННЫХ
# ═══════════════════════════════════════════════════════════════════

class MexcSpotDataFetcher:
    BASE_URL = "https://api.mexc.com"

    def fetch_ohlcv(self, symbol: str, interval="60m", limit=250) -> Optional[pd.DataFrame]:
        url = f"{self.BASE_URL}/api/v3/klines"
        params = {"symbol": symbol, "interval": interval, "limit": limit}
        headers = {"Content-Type": "application/json"}
        max_retries = 2
        retry_delay = 60

        for attempt in range(max_retries):
            try:
                resp = requests.get(url, params=params, headers=headers, timeout=60)
                if resp.status_code != 200:
                    raise ValueError(f"HTTP {resp.status_code}: {resp.text}")

                kline_data = resp.json()
                if not isinstance(kline_data, list) or len(kline_data) == 0:
                    raise ValueError("Нет данных (ответ пустой или не массив)")

                df = pd.DataFrame(
                    kline_data,
                    columns=[
                        "timestamp", "open", "high", "low", "close", "volume",
                        "close_time", "quote_volume"
                    ]
                )
                df = df[["timestamp", "open", "high", "low", "close", "volume"]]
                df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
                df.set_index("timestamp", inplace=True)
                for col in ["open", "high", "low", "close", "volume"]:
                    df[col] = df[col].astype(float)
                return df

            except Exception as e:
                if attempt < max_retries - 1:
                    logging.warning(f"[{symbol}] Ошибка загрузки ({e}). Повтор через {retry_delay} сек...")
                    time.sleep(retry_delay)
                else:
                    logging.error(f"[{symbol}] Не удалось загрузить свечи после {max_retries} попыток.")
                    traceback.print_exc()
                    return None

class BybitSpotDataFetcher:
    BASE_URL = "https://api.bybit.com"

    def fetch_ohlcv(self, symbol: str, interval="60", limit=250) -> Optional[pd.DataFrame]:
        url = f"{self.BASE_URL}/v5/market/kline"
        params = {
            "category": "spot",
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        }
        headers = {"Content-Type": "application/json"}
        max_retries = 2
        retry_delay = 60

        for attempt in range(max_retries):
            try:
                resp = requests.get(url, params=params, headers=headers, timeout=60)
                if resp.status_code != 200:
                    raise ValueError(f"Bybit HTTP {resp.status_code}: {resp.text}")

                data = resp.json()
                if data.get("retCode") != 0:
                    raise ValueError(f"Bybit error {data.get('retCode')}: {data.get('retMsg')}")

                kline_list = data.get("result", {}).get("list", [])
                if not kline_list:
                    raise ValueError("Bybit: пустой список свечей")

                records = []
                for item in kline_list:
                    ts_ms = int(item[0])
                    o = float(item[1])
                    h = float(item[2])
                    l = float(item[3])
                    c = float(item[4])
                    v = float(item[5])
                    records.append((ts_ms, o, h, l, c, v))

                df = pd.DataFrame(
                    records,
                    columns=["timestamp", "open", "high", "low", "close", "volume"],
                )
                df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
                df.set_index("timestamp", inplace=True)
                return df.sort_index()

            except Exception as e:
                if attempt < max_retries - 1:
                    logging.warning(f"[BYBIT {symbol}] Ошибка загрузки ({e}). Повтор через {retry_delay} сек...")
                    time.sleep(retry_delay)
                else:
                    logging.error(f"[BYBIT {symbol}] Не удалось загрузить свечи после {max_retries} попыток.")
                    traceback.print_exc()
                    return None

# ═══════════════════════════════════════════════════════════════════
# ФОРМАТИРОВАНИЕ СООБЩЕНИЙ
# ═══════════════════════════════════════════════════════════════════

def format_signal_message(signal: Dict, asset_info: Dict) -> str:
    emoji = asset_info.get("emoji", "📊")
    name = asset_info.get("name", signal["symbol"])

    if signal["trend_changed"]:
        header = f"🔔 СМЕНА ТРЕНДА {emoji} {name}"
    else:
        header = f"📊 Анализ {emoji} {name}"

    direction = ""
    if signal["trend_changed"]:
        arrow_map = {
            "STRONG_BULL": "🟢🟢", "BULL": "🟢",
            "STRONG_BEAR": "🔴🔴", "BEAR": "🔴",
            "NEUTRAL": "⚪"
        }
        prev = arrow_map.get(signal["prev_trend"], "❓")
        curr = arrow_map.get(signal["trend"], "❓")
        direction = f"\n{prev} → {curr}"

    price = signal["price"]
    price_str = f"${price:,.2f}" if price >= 1 else f"${price:.6f}"

    pct_24h = signal["pct_24h"]
    pct_24h_emoji = "🟢" if pct_24h >= 0 else "🔴"

    msg = f"""
{'='*35}
{header}{direction}
{'='*35}

💰 Цена: {price_str}
📊 Скор: {signal['score']}/100
🏷️ Тренд: {signal['trend_text']}

{pct_24h_emoji} 24ч: {pct_24h:+.2f}%
📏 RSI(14): {signal['rsi']:.1f}

📋 Сигналы:
"""
    for s in signal["signals"]:
        msg += f"  • {s}\n"

    tz = timezone(timedelta(hours=3))
    local_time = datetime.now(tz).strftime("%Y-%m-%d %H:%M MSK")
    msg += f"\n🕐 {local_time}"
    return msg

# ═══════════════════════════════════════════════════════════════════
# БОТ
# ═══════════════════════════════════════════════════════════════════

class MayaCryptoBot:
    def __init__(self):
        self.fetcher = MexcSpotDataFetcher()
        self.bybit_fetcher = BybitSpotDataFetcher()
        self.detector = TrendDetector()
        self.app = None

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat_id = update.effective_chat.id
        symbols_list = "\n".join(
            f"  {info['emoji']} {info['name']}" for sym, info in WATCHED_SYMBOLS.items()
        )
        await update.message.reply_text(
            "🤖 Привет! Я Maya System, анализирую крипторынок\n\n"
            f"📋 Отслеживаемые активы:\n{symbols_list}\n\n"
            f"⏰ Проверка тренда: каждую минуту\n"
            f"⏰ Статус: каждые {CHECK_INTERVAL_MINUTES} мин\n"
            f"📨 Твой Chat ID: {chat_id}\n\n"
            "Команды:\n"
            "/status — текущий статус рынка\n"
        )

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text("⏳ Maya System is activated...")
        text = await self._build_status_text()
        await update.message.reply_text(text)

    async def cmd_analyze(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not context.args:
            await update.message.reply_text("Использование: /analyze BTCUSDT (или ETHUSDT, XAUTUSDT)")
            return

        symbol = context.args[0].upper()
        if symbol not in WATCHED_SYMBOLS:
            await update.message.reply_text(
                f"❌ {symbol} не отслеживается Maya. Выбери из: " + ", ".join(WATCHED_SYMBOLS.keys())
            )
            return

        await update.message.reply_text(f"⏳ Анализирую Спот {symbol}...")

        source = WATCHED_SYMBOLS[symbol].get("source", "MEXC")
        if source == "BYBIT":
            df = self.bybit_fetcher.fetch_ohlcv("XAUTUSDT", "60", 250)
            error_prefix = "Bybit API"
        else:
            df = self.fetcher.fetch_ohlcv(symbol, "60m", 250)
            error_prefix = "MEXC API"

        if df is None:
            await update.message.reply_text(f"❌ {error_prefix} не вернул данные для {symbol}")
            return

        prev = self.detector.previous_signals.get(symbol)
        self.detector.previous_signals.pop(symbol, None)
        signal = self.detector.analyze(df, symbol)
        if prev:
            self.detector.previous_signals[symbol] = prev

        if signal:
            msg = format_signal_message(signal, WATCHED_SYMBOLS[symbol])
            await update.message.reply_text(msg)
        else:
            await update.message.reply_text(f"⚠️ Недостаточно истории свечей для {symbol}")

    async def _build_status_text(self) -> str:
        results = []
        for symbol, info in WATCHED_SYMBOLS.items():
            try:
                source = info.get("source", "MEXC")
                if source == "BYBIT":
                    df = self.bybit_fetcher.fetch_ohlcv("XAUTUSDT", "60", 250)
                else:
                    df = self.fetcher.fetch_ohlcv(symbol, "60m", 250)

                if df is None or len(df) <= 210:
                    results.append(f"⚠️ {info['emoji']} {info['name']}\n   ошибка загрузки данных")
                    continue

                close = df["close"]
                curr_price = close.iloc[-1]
                rsi = TechnicalAnalyzer.rsi(close, 14).iloc[-1]
                ema20 = TechnicalAnalyzer.ema(close, 20).iloc[-1]
                ema50 = TechnicalAnalyzer.ema(close, 50).iloc[-1]

                trend_icon = "🟢" if ema20 > ema50 else "🔴"
                p = f"${curr_price:,.2f}" if curr_price >= 1 else f"${curr_price:.6f}"

                results.append(
                    f"{trend_icon} {info['emoji']} {info['name']}\n"
                    f"   {p} | RSI: {rsi:.0f}"
                )
                await asyncio.sleep(0.5)
            except Exception as e:
                logging.error(f"Ошибка при формировании статуса {symbol}: {e}")
                results.append(f"⚠️ {info['emoji']} {info['name']}\n   ошибка при обработке")

        tz = timezone(timedelta(hours=3))
        local_time = datetime.now(tz).strftime("%Y-%m-%d %H:%M MSK")
        header = f"⏰ Maya Status ({CHECK_INTERVAL_MINUTES} мин)\n{local_time}\n" + "=" * 30 + "\n\n"
        return header + "\n\n".join(results)

    async def send_periodic_status(self, context: CallbackContext):
        logging.info("⏰ Отправка периодического статуса...")
        text = await self._build_status_text()
        await context.bot.send_message(chat_id=CHAT_ID, text=text)
        logging.info("📨 Периодический статус отправлен")

    async def check_trends(self, context: CallbackContext):
        logging.info("🔄 Maya запускает проверку трендов...")
        for symbol, info in WATCHED_SYMBOLS.items():
            try:
                source = info.get("source", "MEXC")
                if source == "BYBIT":
                    df = self.bybit_fetcher.fetch_ohlcv("XAUTUSDT", "60", 250)
                else:
                    df = self.fetcher.fetch_ohlcv(symbol, "60m", 250)

                if df is None:
                    continue

                signal = self.detector.analyze(df, symbol)
                if signal and signal["trend_changed"]:
                    msg = format_signal_message(signal, info)
                    await context.bot.send_message(chat_id=CHAT_ID, text=msg)
                    logging.info(f"📨 Отправлено уведомление: {symbol} -> {signal['trend']}")

                await asyncio.sleep(1)
            except Exception as e:
                logging.error(f"Ошибка при анализе {symbol}: {e}")

        logging.info("✅ Проверка трендов завершена")

    def run(self):
        logging.basicConfig(
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            level=logging.INFO
        )
        logging.getLogger("httpx").setLevel(logging.WARNING)

        tz = timezone(timedelta(hours=3))
        defaults = Defaults(tzinfo=tz)

        self.app = Application.builder().token(TELEGRAM_BOT_TOKEN).defaults(defaults).build()

        self.app.add_handler(CommandHandler("start", self.cmd_start))
        self.app.add_handler(CommandHandler("status", self.cmd_status))
        self.app.add_handler(CommandHandler("analyze", self.cmd_analyze))

        job_queue = self.app.job_queue

        # мониторинг тренда каждую минуту
        job_queue.run_repeating(
            self.check_trends,
            interval=60,      # секунды
            first=10
        )

        # статус каждые 60 минут
        job_queue.run_repeating(
            self.send_periodic_status,
            interval=CHECK_INTERVAL_MINUTES * 60, 
            first=CHECK_INTERVAL_MINUTES * 60,
        )


        # один статус сразу после старта (через 5 секунд)
        job_queue.run_once(self.send_periodic_status, when=5)

        logging.info("🤖 Maya System запущена!")
        self.app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    import sys
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())

    if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 3:
        os.environ["TELEGRAM_BOT_TOKEN"] = sys.argv[1]
        os.environ["CHAT_ID"] = sys.argv[2]

    bot = MayaCryptoBot()
    bot.run()
