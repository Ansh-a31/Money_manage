import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime, timedelta
import pytz
import os
from Algo.credentials import login, password, server
from Algo.logger import logger


# ---------------------------------------------------------------------------
# Timeframe map  (label -> (MT5 constant, minutes per bar))
# ---------------------------------------------------------------------------
TIMEFRAME_MAP = {
    "1min":  (mt5.TIMEFRAME_M1,   1),
    "5min":  (mt5.TIMEFRAME_M5,   5),
    "15min": (mt5.TIMEFRAME_M15,  15),
    "1Hr":   (mt5.TIMEFRAME_H1,   60),
    "4Hr":   (mt5.TIMEFRAME_H4,   240),
}

# MA periods to calculate
MA_PERIODS = [5, 9, 15, 21, 30, 60, 100, 200]

# Extra bars fetched before from_date so the largest MA is fully warmed up
WARMUP_BARS = max(MA_PERIODS)   # 200

IST = pytz.timezone("Asia/Kolkata")
UTC = pytz.utc


def connect_mt5() -> bool:
    if not mt5.initialize():
        logger.error(f"[connect_mt5]: MT5 init failed: {mt5.last_error()}")
        return False
    if not mt5.login(login, password, server):
        logger.error(f"[connect_mt5]: MT5 login failed: {mt5.last_error()}")
        return False
    return True


def calculate_ma(symbol_data: pd.DataFrame, period: int, close_col: str = "close") -> float:
    """
    Calculates and returns the latest Simple Moving Average (SMA) value
    for the specified period using the last `period` closes.
    """
    if symbol_data is None or len(symbol_data) < period:
        logger.error(
            f"[calculate_ma]: Not enough data to calculate MA {period} | "
            f"received: {len(symbol_data) if symbol_data is not None else 0}"
        )
        return None

    close_prices = symbol_data[close_col].astype(float).values
    ma = round(float(close_prices[-period:].mean()), 5)
    logger.info(f"[calculate_ma]: MA{period} calculated: {ma:.5f}")
    return ma


# ---------------------------------------------------------------------------
# Helper: fetch historical bars from MT5 for a date range
# ---------------------------------------------------------------------------
def _fetch_bars(symbol: str, timeframe: int, from_date: datetime, to_date: datetime) -> pd.DataFrame | None:
    """
    Fetch OHLCV bars from MT5 between from_date and to_date.
    Dates can be IST-aware or naive (treated as IST).
    Returns DataFrame with datetime_ist column, or None on failure.
    """
    if from_date.tzinfo is None:
        from_date = IST.localize(from_date).astimezone(UTC)
    else:
        from_date = from_date.astimezone(UTC)

    if to_date.tzinfo is None:
        to_date = IST.localize(to_date).astimezone(UTC)
    else:
        to_date = to_date.astimezone(UTC)
    # import ipdb;ipdb.set_trace()

    rates = mt5.copy_rates_range(symbol, timeframe, from_date, to_date)
    if rates is None or len(rates) == 0:
        logger.error(f"[_fetch_bars]: No data for {symbol} | tf={timeframe} | error: {mt5.last_error()}")
        return None

    df = pd.DataFrame(rates)
    df["datetime_utc"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df["datetime_ist"] = df["datetime_utc"].dt.tz_convert(IST)
    df.rename(columns={"tick_volume": "volume"}, inplace=True)
    return df


# ---------------------------------------------------------------------------
# Helper: compute MA columns for all required periods
# ---------------------------------------------------------------------------
def _compute_ma_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    For each period in MA_PERIODS, compute the rolling SMA series over the
    entire DataFrame — same formula as calculate_ma applied to every row.
    """
    close = df["close"].astype(float)
    for period in MA_PERIODS:
        col_name = f"MA_{period}"
        df[col_name] = close.rolling(window=period).mean().round(5)

        latest = calculate_ma(df, period, close_col="close")
        logger.info(
            f"[_compute_ma_columns]: period={period} | "
            f"rolling_MA={df[col_name].iloc[-1]:.5f} | calculate_ma={latest}"
        )
    return df


# ---------------------------------------------------------------------------
# Main exported function
# ---------------------------------------------------------------------------
def export_ma_data(
    symbol: str,
    from_date: datetime,
    to_date: datetime,
    output_dir: str = ".",
) -> dict[str, str]:
    """
    Fetch OHLCV bars for `symbol` across all standard timeframes (1min, 5min,
    15min, 1Hr, 4Hr) between `from_date` and `to_date`, compute SMA for
    periods [5, 15, 21, 30, 60, 100, 200] on each timeframe, and export one
    CSV per timeframe.

    Extra warm-up candles (WARMUP_BARS = 200) are fetched automatically before
    from_date so that every MA column is fully populated from row 1 of the CSV.

    Parameters
    ----------
    symbol      : MT5 symbol string, e.g. "XAUUSDz" or "EURUSD"
    from_date   : Start datetime (IST or naive).  e.g. datetime(2024, 1, 1)
    to_date     : End datetime (IST or naive).
    output_dir  : Directory where CSVs are saved.  Defaults to current dir.

    Returns
    -------
    dict mapping timeframe label -> saved CSV file path.

    CSV columns
    -----------
    datetime_ist, open, high, low, close, volume,
    MA_5, MA_15, MA_21, MA_30, MA_60, MA_100, MA_200
    """
    os.makedirs(output_dir, exist_ok=True)
    saved_files: dict[str, str] = {}

    # Normalise from_date to IST-aware for later filtering
    if from_date.tzinfo is None:
        from_date_ist = IST.localize(from_date)
    else:
        from_date_ist = from_date.astimezone(IST)

    for tf_label, (tf_const, tf_minutes) in TIMEFRAME_MAP.items():
        logger.info(f"[export_ma_data]: Fetching {symbol} | timeframe={tf_label} | {from_date} -> {to_date}")

        # --- extend fetch window backwards for warm-up candles ----------------
        # Multiply by 3 and add 10 calendar days to safely cross weekends/holidays.
        # e.g. 1min: 200*1*3 + 14400 mins = 600+14400 = 15000 mins (~10.4 days)
        # e.g. 4Hr:  200*240*3 + 14400 mins = 144000+14400 = 158400 mins (~110 days)
        warmup_delta = timedelta(minutes=tf_minutes * WARMUP_BARS * 3) + timedelta(days=10)
        fetch_from = from_date - warmup_delta
        logger.info(f"[export_ma_data]: Warm-up fetch starts at {fetch_from}")
        # import ipdb;ipdb.set_trace()
        # --- fetch bars (warm-up + requested range) ---------------------------
        df = _fetch_bars(symbol, tf_const, fetch_from, to_date)
        if df is None:
            logger.warning(f"[export_ma_data]: Skipping {tf_label} — no data returned.")
            continue

        # --- compute MAs on full dataset (warm-up included) -------------------
        df = _compute_ma_columns(df)

        # --- drop warm-up rows; keep only rows >= original from_date ----------
        df = df[df["datetime_ist"] >= from_date_ist].reset_index(drop=True)
        logger.info(f"[export_ma_data]: {tf_label} — {len(df)} rows after removing warm-up candles")

        # --- sanity check: warn if any MA column still has NaN ----------------
        ma_cols = [f"MA_{p}" for p in MA_PERIODS]
        for col in ma_cols:
            nan_count = df[col].isna().sum()
            if nan_count > 0:
                logger.warning(
                    f"[export_ma_data]: {tf_label} | {col} still has {nan_count} NaN rows — "
                    f"not enough warm-up bars fetched. Increase warmup buffer."
                )

        # --- build output CSV -------------------------------------------------
        output_cols = ["datetime_ist",] + \
                      [f"MA_{p}" for p in MA_PERIODS]
        output_cols = [c for c in output_cols if c in df.columns]

        out_df = df[output_cols].copy()
        out_df["datetime_ist"] = out_df["datetime_ist"].dt.strftime("%Y-%m-%d %H:%M:%S %Z")

        filename = f"{symbol}_{tf_label}_MA.csv"
        filepath = os.path.join(output_dir, filename)
        out_df.to_csv(filepath, index=False)
        logger.info(f"[export_ma_data]: Saved {len(out_df)} rows -> {filepath}")
        saved_files[tf_label] = filepath

    logger.info(f"[export_ma_data]: Done. Files: {saved_files}")
    return saved_files


# ---------------------------------------------------------------------------
# Quick self-test  (run:  python -m test.test1)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if not connect_mt5():
        logger.error("[main]: Failed to connect to MT5. Exiting.")
        exit(1)

    try:
        files = export_ma_data(
            symbol="XAUUSDz",
            from_date=datetime(2025, 1, 1),
            to_date=datetime(2026, 11, 29),
            output_dir="test/output",
        )
        print("Exported files:")
        for tf, path in files.items():
            print(f"  {tf:6s} -> {path}")
    finally:
        mt5.shutdown()
