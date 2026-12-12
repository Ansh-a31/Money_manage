'''
    FOR NZD    at 0.5 Lot 400 points  is 200 USD
'''

import os
import time
import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime, timedelta
import pytz

from Algo.common.common import prevent_sleep, allow_sleep
from Algo.credentials import login, password, server
from Algo.logger import logger
from communication.send_email import send_email_price_alert
from database import mongo_client


TIMEFRAME    = mt5.TIMEFRAME_M15
NUM_CANDLES = 100
LOT_SIZE = 0.5
TP_POINTS = 300.0
SL_POINTS = 30.0

prev_9_ma = None
prev_21_ma = None
prev_3_ma = None

def connect_mt5() -> bool:
    if not mt5.initialize():
        logger.error(f"[connect_mt5]: MT5 init failed: {mt5.last_error()}")
        return False
    if not mt5.login(login, password, server):
        logger.error(f"[connect_mt5]: MT5 login failed: {mt5.last_error()}")
        return False
    return True


TIMEFRAME_LABELS = {
    mt5.TIMEFRAME_M1:  ("1min",  1),
    mt5.TIMEFRAME_M5:  ("5min",  5),
    mt5.TIMEFRAME_M15: ("15min", 15),
    mt5.TIMEFRAME_M30: ("30min", 30),
    mt5.TIMEFRAME_H1:  ("1Hr",   60),
    mt5.TIMEFRAME_H4:  ("4Hr",   240),
    mt5.TIMEFRAME_D1:  ("1D",    1440),
}


def get_symbol_data_range(symbol: str, timeframe: int, date_from, date_to):
    """
    Get historical rates for a symbol between two datetimes.
    
    Parameters:
        symbol (str): Trading symbol (e.g. "EURUSD")
        timeframe (int): MT5 timeframe constant (e.g. mt5.TIMEFRAME_H1)
        date_from: Start datetime (datetime object or string 'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM')
        date_to: End datetime (datetime object or string)
    
    Returns:
        pd.DataFrame or None
    """
    # Convert strings to datetime if needed
    if isinstance(date_from, str):
        date_from = pd.to_datetime(date_from)
    if isinstance(date_to, str):
        date_to = pd.to_datetime(date_to)

    rates = mt5.copy_rates_range(symbol, timeframe, date_from, date_to)
    
    if rates is None or len(rates) == 0:
        logger.error(f"[get_symbol_data_range]: Failed to retrieve data for {symbol}: {mt5.last_error()}")
        return None
    
    df = pd.DataFrame(rates)
    return df


def _get_point_and_usd_per_point(symbol: str, lot_size: float) -> tuple[float, float]:
    """Returns (point_size, usd_per_point_at_lot_size) using MT5 symbol_info or NZDUSD 5-digit fallback."""
    point = 0.00001
    usd_per_point = lot_size  # At 0.5 lot on 5-digit USD-quoted pairs, 400 pts = $200 => $0.50/pt
    try:
        info = mt5.symbol_info(symbol)
        if info is not None and info.point > 0:
            point = float(info.point)
            if info.trade_tick_size > 0 and info.trade_tick_value > 0:
                usd_per_point = (float(info.trade_tick_value) / float(info.trade_tick_size)) * point * lot_size
    except Exception:
        pass
    return point, usd_per_point


def _evaluate_tp_sl(
    symbol_data: pd.DataFrame,
    entry_idx: int,
    direction: str,
    tp_distance: float,
    sl_distance: float,
    point: float,
    usd_per_point: float,
    max_tp_distance: float = TP_POINTS * 0.00001,
) -> tuple[str, float]:
    """
    Checks subsequent candles after `entry_idx` (entering at close[entry_idx])
    and returns (status, earned_usd):
      - ('TP', max_profit_usd): reached >= min target profit before SL; reports max
        favorable profit in USD reached before SL (capped at max_tp_distance).
      - ('SL', -sl_loss_usd): hit SL before reaching target profit.
      - ('OPEN', mark_to_market_usd): neither TP nor SL hit in the fetched range.
    """
    entry_price = float(symbol_data.at[entry_idx, "close"])
    is_buy = direction == "BUY"
    tp_price = entry_price + tp_distance if is_buy else entry_price - tp_distance
    sl_price = entry_price - sl_distance if is_buy else entry_price + sl_distance
    sl_loss_usd = round(-(sl_distance / point) * usd_per_point, 2)
    max_tp_usd = round((max_tp_distance / point) * usd_per_point, 2)

    hit_tp_confirmed = False
    best_move = 0.0

    future_bars = symbol_data.loc[entry_idx + 1 :]
    for _, bar in future_bars.iterrows():
        high = float(bar["high"])
        low = float(bar["low"])
        if is_buy:
            hit_sl = low <= sl_price
            hit_tp = high >= tp_price
            bar_move = high - entry_price
        else:
            hit_sl = high >= sl_price
            hit_tp = low <= tp_price
            bar_move = entry_price - low

        if hit_sl:
            if not hit_tp_confirmed:
                return "SL", sl_loss_usd
            break

        if hit_tp:
            hit_tp_confirmed = True

        if bar_move > best_move:
            best_move = bar_move

        if max_tp_distance > 0 and best_move >= max_tp_distance:
            return "TP", max_tp_usd

    if hit_tp_confirmed:
        earned = round((best_move / point) * usd_per_point, 2)
        return "TP", earned

    last_close = float(symbol_data.iloc[-1]["close"])
    unrealized_move = (last_close - entry_price) if is_buy else (entry_price - last_close)
    return "OPEN", round((unrealized_move / point) * usd_per_point, 2)


def export_crossover_history_csv(
    symbol: str = "NZDUSDz",
    timeframe: int = mt5.TIMEFRAME_M15,
    date_from=None,
    date_to=None,
    fast_period: int = 9,
    slow_period: int = 21,
    min_profit_usd: float = 5.0,
    lot_size: float = LOT_SIZE,
    sl_points: float = SL_POINTS,
    output_path: str | None = None,
) -> pd.DataFrame:
    """
    Detect historical MA crossovers for `symbol` on `timeframe` between `date_from`
    and `date_to` (using the OHLC/4 moving-average formula from `calculate_ma`)
    and export all detected BUY/SELL crossover rows to a CSV file with IST timestamps.
    """
    ist = pytz.timezone("Asia/Kolkata")
    if date_to is None:
        date_to_dt = datetime.now()
    elif isinstance(date_to, str):
        raw_to = date_to.strip()
        date_to_dt = pd.to_datetime(raw_to).to_pydatetime()
        if len(raw_to) <= 10:
            date_to_dt = date_to_dt.replace(hour=23, minute=59, second=59)
    else:
        date_to_dt = date_to

    if date_from is None:
        date_from_dt = date_to_dt - timedelta(days=10)
    elif isinstance(date_from, str):
        date_from_dt = pd.to_datetime(date_from).to_pydatetime()
    else:
        date_from_dt = date_from

    tf_label, tf_minutes = TIMEFRAME_LABELS.get(timeframe, (f"tf_{timeframe}", 15))
    # Fetch extra warm-up bars before date_from so slow_period MA is ready from bar 1
    warmup_delta = timedelta(minutes=tf_minutes * slow_period * 3) + timedelta(days=7)
    fetch_from = date_from_dt - warmup_delta

    symbol_data = get_symbol_data_range(
        symbol=symbol,
        timeframe=timeframe,
        date_from=fetch_from,
        date_to=date_to_dt,
    )
    if symbol_data is None or symbol_data.empty:
        logger.warning(f"[export_crossover_history_csv]: No data returned for {symbol} ({tf_label})")
        return pd.DataFrame()

    # Convert MT5 UTC epoch time to IST
    dt_ist = pd.to_datetime(symbol_data["time"], unit="s", utc=True).dt.tz_convert(ist)
    symbol_data["time_ist"] = dt_ist.dt.strftime("%Y-%m-%d %H:%M:%S")
    symbol_data["_dt_ist_naive"] = dt_ist.dt.tz_localize(None)

    # Compute OHLC/4 and rolling SMAs matching calculate_ma
    symbol_data["ohlc4"] = (
        symbol_data["open"].astype(float)
        + symbol_data["high"].astype(float)
        + symbol_data["low"].astype(float)
        + symbol_data["close"].astype(float)
    ) / 4.0

    fast_col = f"ma_{fast_period}"
    slow_col = f"ma_{slow_period}"
    prev_fast_col = f"prev_ma_{fast_period}"
    prev_slow_col = f"prev_ma_{slow_period}"

    symbol_data[fast_col] = symbol_data["ohlc4"].rolling(window=fast_period).mean().round(5)
    symbol_data[slow_col] = symbol_data["ohlc4"].rolling(window=slow_period).mean().round(5)
    symbol_data[prev_fast_col] = symbol_data[fast_col].shift(1)
    symbol_data[prev_slow_col] = symbol_data[slow_col].shift(1)

    # Crossover detection matching global_stock_analyzer logic
    buy_cross = (symbol_data[fast_col] > symbol_data[slow_col]) & (
        symbol_data[prev_fast_col] <= symbol_data[prev_slow_col]
    )
    sell_cross = (symbol_data[fast_col] < symbol_data[slow_col]) & (
        symbol_data[prev_fast_col] >= symbol_data[prev_slow_col]
    )

    symbol_data["direction"] = None
    symbol_data.loc[buy_cross, "direction"] = "BUY"
    symbol_data.loc[sell_cross, "direction"] = "SELL"

    # Keep only rows within [date_from_dt, date_to_dt] where a crossover occurred
    from_naive = date_from_dt.replace(tzinfo=None) if getattr(date_from_dt, "tzinfo", None) else date_from_dt
    to_naive = date_to_dt.replace(tzinfo=None) if getattr(date_to_dt, "tzinfo", None) else date_to_dt
    in_range = (symbol_data["_dt_ist_naive"] >= from_naive) & (symbol_data["_dt_ist_naive"] <= to_naive)
    crossovers = symbol_data[in_range & symbol_data["direction"].notna()].copy()

    crossovers["symbol"] = symbol
    crossovers["timeframe"] = tf_label
    crossovers["ohlc4"] = crossovers["ohlc4"].round(5)
    crossovers["price_ma_diff"] = (crossovers["close"].astype(float) - crossovers[slow_col]).abs().round(5)

    point, usd_per_point = _get_point_and_usd_per_point(symbol, lot_size)
    tp_points = min_profit_usd / usd_per_point if usd_per_point > 0 else 10.0
    tp_distance = tp_points * point
    sl_distance = sl_points * point
    max_tp_distance = TP_POINTS * point

    tp_sl_results = [
        _evaluate_tp_sl(
            symbol_data,
            idx,
            row["direction"],
            tp_distance,
            sl_distance,
            point,
            usd_per_point,
            max_tp_distance,
        )
        for idx, row in crossovers.iterrows()
    ]
    crossovers["tp/sl"] = [r[0] for r in tp_sl_results]
    crossovers["earned_usd"] = [r[1] for r in tp_sl_results]

    output_cols = [
        "time_ist",
        "symbol",
        "timeframe",
        "direction",
        "open",
        "high",
        "low",
        "close",
        "ohlc4",
        fast_col,
        slow_col,
        prev_fast_col,
        prev_slow_col,
        "price_ma_diff",
        "tp/sl",
        "earned_usd",
    ]
    crossovers = crossovers[output_cols].reset_index(drop=True)

    if output_path is None:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        output_path = os.path.join(base_dir, f"{symbol}_{tf_label}_crossovers.csv")
    else:
        parent = os.path.dirname(os.path.abspath(output_path))
        os.makedirs(parent, exist_ok=True)

    crossovers.to_csv(output_path, index=False)
    logger.info(
        f"[export_crossover_history_csv]: Saved {len(crossovers)} crossovers "
        f"({tf_label}, MA{fast_period}/MA{slow_period}) -> {output_path}"
    )
    return crossovers


def backtest_15_min_crossover():
    return export_crossover_history_csv(
        symbol="BTCUSDz",
        timeframe=mt5.TIMEFRAME_M15,
        date_from=datetime(2026, 1, 1),
        date_to=datetime(2026, 12, 11),
        fast_period=9,
        slow_period=21,
    )


if __name__ == "__main__":
    if not connect_mt5():
        logger.error("[main]: Failed to connect to MT5. Exiting.")
        exit(1)

    try:
        prevent_sleep()
        backtest_15_min_crossover()
        # _place_order("NZDUSDz", mt5.ORDER_TYPE_BUY)
        # while True:
            
        #     global_stock_analyzer("NZDUSDz")
        #     positions = mt5.positions_get(symbol="NZDUSDz")
        #     if positions:
        #         for pos in positions: 
        #             handle_trailing_sl(pos)  # Assuming only one position for simplicity
            
        #     logger.info("[main]: Sleeping for 5 seconds before next analysis.")
        #     logger.info("[main]:-------------------------------------------------------------------------------------------------")
        #     time.sleep(5)  # Sleep for 5 seconds before next analysis
    except Exception as e:
        logger.exception(f"[main]: Exception occurred: {e}")
    finally:
        allow_sleep()
        mt5.shutdown()
        logger.info("[main]: MT5 shutdown complete")
