'''
    FOR GBP    200 POINTS = 20 PIPS
'''

import time
import MetaTrader5 as mt5
import pandas as pd
from datetime import datetime
import pytz

from Algo.common.common import _calculate_ema_mt5, prevent_sleep, allow_sleep
from Algo.credentials import login, password, server
from Algo.logger import logger
from communication.send_email import send_email_price_alert
from database import mongo_client
from Algo.symbol_directory import mt5_symbol

TIMEFRAME    = mt5.TIMEFRAME_H1
NUM_CANDLES = 100
LOT_SIZE = 0.1
TP_POINTS = 1200.0
SL_POINTS = 120.0

prev_9_ma = None
prev_21_ma = None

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
    Calculates and returns the latest Moving Average value for the specified period
    using the OHLC/4 ((open + high + low + close) / 4) price of each candle.
    """
    if symbol_data is None or len(symbol_data) < period:
        logger.error(f"[calculate_ma]: Not enough data to calculate MA {period} | received: {len(symbol_data) if symbol_data is not None else 0}")
        return None

    required_cols = ("open", "high", "low", close_col)
    missing_cols = [col for col in required_cols if col not in symbol_data.columns]
    if missing_cols:
        logger.error(f"[calculate_ma]: Missing OHLC columns {missing_cols} in symbol_data")
        return None

    recent = symbol_data.iloc[-period:]
    ohlc4 = (
        recent["open"].astype(float).values
        + recent["high"].astype(float).values
        + recent["low"].astype(float).values
        + recent[close_col].astype(float).values
    ) / 4.0
    ma = round(float(ohlc4.mean()), 5)
    logger.info(f"[calculate_ma][1H]: MA{period} (OHLC/4) calculated: {ma:.6f}")
    return ma


def _send_trade_execution_alert(direction: str):
        """Send email notification when trade is executed"""
        msg = (
            f"GBPUSD Trade Executed!\n\n"
            f"Direction: {direction}\n"
            f"Lot Size: {LOT_SIZE}\n"
            f"Time: {datetime.now(pytz.timezone('Asia/Kolkata')).strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        send_email_price_alert(msg)


def get_symbol_data(symbol: str, timeframe: int, num_candles: int):
    rates = mt5.copy_rates_from_pos(symbol, timeframe, 0, num_candles)
    if rates is None or len(rates) == 0:
        logger.error(f"[get_symbol_data]: Failed to retrieve data for {symbol}: {mt5.last_error()}")
        return None
    return pd.DataFrame(rates)


def close_all_positions(symbol: str):
    positions = mt5.positions_get(symbol=symbol)
    if not positions:
        logger.info(f"[close_all_positions]: No open positions for {symbol}")
        return

    for pos in positions:
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            logger.error(f"[close_all_positions]: Failed to get tick for {symbol} | ticket: {pos.ticket}")
            continue

        order_type = mt5.ORDER_TYPE_SELL if pos.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY
        price      = tick.bid if order_type == mt5.ORDER_TYPE_SELL else tick.ask

        request = {
            "action":      mt5.TRADE_ACTION_DEAL,
            "symbol":      symbol,
            "volume":      pos.volume,
            "type":        order_type,
            "position":    pos.ticket,
            "price":       price,
            "deviation":   100,
            "magic":       pos.magic,
            "comment":     "close all positions",
            "type_time":   mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }

        result = mt5.order_send(request)
        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            logger.error(f"[close_all_positions]: Failed to close ticket {pos.ticket} | retcode: {result.retcode if result else 'None'} | error: {mt5.last_error()}")
        else:
            logger.info(f"[close_all_positions]: Closed ticket {pos.ticket} | price: {price:.6f}")


def _place_order(SYMBOL, order_type):
        """Place market order at whatever price is available - executes immediately"""
        tick = mt5.symbol_info_tick(SYMBOL)
        symbol_info = mt5.symbol_info(SYMBOL)
        if tick is None or symbol_info is None:
            logger.error(f"[_place_order]: Failed to get tick or symbol info for {SYMBOL}")
            return None
        
        point = symbol_info.point
        digits = symbol_info.digits

        # Get current market price - whatever is available
        price = tick.ask if order_type == mt5.ORDER_TYPE_BUY else tick.bid
        direction = "BUY" if order_type == mt5.ORDER_TYPE_BUY else "SELL"

        # In 5-digit Forex (GBPUSD), multiply points by point (0.00001)
        if order_type == mt5.ORDER_TYPE_BUY:
            tp = round(price + (TP_POINTS * point), digits)
            sl = round(price - (SL_POINTS * point), digits)
        else:
            tp = round(price - (TP_POINTS * point), digits)
            sl = round(price + (SL_POINTS * point), digits)

        logger.info(f"[_place_order]: Placing {direction} order at market price | symbol: {SYMBOL} | lot: {LOT_SIZE} | price: {price:.{digits}f} | TP: {tp:.{digits}f} | SL: {sl:.{digits}f}")
        
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": SYMBOL,
            "volume": LOT_SIZE,
            "type": order_type,
            "price": price,
            "sl": 0.0,
            "tp": tp,
            "deviation": 50,
            "magic": 10004,
            "comment": "Script trade",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        
        result = mt5.order_send(request)
        if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
            logger.error(f"[_place_order]: Order failed | retcode: {result.retcode if result else 'None'} | error: {mt5.last_error()}")
            return None
        _send_trade_execution_alert(direction)
        reason = f"Crossover at 15 Min trade executed. Direction: {direction}"
        mongo_client.push(doc={"symbol": SYMBOL, "reason": reason, "created_at": datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%Y-%m-%d %H:%M:%S")}, collection_name="instant_trade")
        time.sleep(5)  # Sleep for 5 seconds to ensure order execution is processed
        logger.info(f"[_place_order]: Order executed successfully | {direction} | ticket: {result.order} | executed_price: {result.price:.{digits}f}")
        return result


def global_stock_analyzer(symbol):
    global prev_9_ma, prev_21_ma
    # symbols = get_specific_symbols()
    order_placed = None
    if symbol:
        logger.info(f"[main]: Processing symbol: {symbol}")

        symbol_data = get_symbol_data(symbol, TIMEFRAME, NUM_CANDLES)
        if symbol_data is not None:
            ma_9 = calculate_ma(symbol_data, 9)
            ma_21 = calculate_ma(symbol_data, 21)
            if ma_9 is None or ma_21 is None:
                return

            if prev_9_ma is not None and prev_21_ma is not None:
                if ma_9 > ma_21 and prev_9_ma <= prev_21_ma:

                    # for refying the direction and order type
                    time.sleep(10)  # Sleep for 10 seconds to ensure the crossover is confirmed
                    symbol_data = get_symbol_data(symbol, TIMEFRAME, NUM_CANDLES)
                    ma_9 = calculate_ma(symbol_data, 9)
                    ma_21 = calculate_ma(symbol_data, 21)
                    if ma_9 > ma_21 and prev_9_ma <= prev_21_ma:
                        logger.info(f"[_execute_crossover_trade]: Re-Confirmed crossover for {symbol}. Current MA9: {ma_9:.6f}, MA21: {ma_21:.6f}")
                        direction = "BUY"
                        target_type = mt5.ORDER_TYPE_BUY
                        positions = mt5.positions_get(symbol=symbol)
                        if positions:
                            if any(pos.type == target_type for pos in positions):
                                logger.info(f"[_execute_crossover_trade]: Open {direction} position already exists, skipping.")
                                return None
                            else:
                                close_all_positions(symbol)
                                logger.info(f"[_execute_crossover_trade]: Opposite position closed, proceeding with {direction}.")
                                order_placed = _place_order(symbol, target_type)
                        else:
                            order_placed = _place_order(symbol, target_type)
                    else:
                        logger.info(f"[_execute_crossover_trade]: Crossover not confirmed for {symbol}. Current MA9: {ma_9:.6f}, MA21: {ma_21:.6f}")
                elif ma_9 < ma_21 and prev_9_ma >= prev_21_ma:

                    # for refying the direction and order type
                    time.sleep(10)  # Sleep for 10 seconds to ensure the crossover is confirmed
                    symbol_data = get_symbol_data(symbol, TIMEFRAME, NUM_CANDLES)                    
                    ma_9 = calculate_ma(symbol_data, 9)
                    ma_21 = calculate_ma(symbol_data, 21)
                    if ma_9 < ma_21 and prev_9_ma >= prev_21_ma:
                        logger.info(f"[_execute_crossover_trade]: Re-Confirmed crossover for {symbol}. Current MA9: {ma_9:.6f}, MA21: {ma_21:.6f}")
                        direction = "SELL"
                        target_type = mt5.ORDER_TYPE_SELL
                        positions = mt5.positions_get(symbol=symbol)
                        if positions:
                            if any(pos.type == target_type for pos in positions):
                                logger.info(f"[_execute_crossover_trade]: Open {direction} position already exists, skipping.")
                                return None
                            else:
                                close_all_positions(symbol)
                                logger.info(f"[_execute_crossover_trade]: Opposite position closed, proceeding with {direction}.")
                                order_placed = _place_order(symbol, target_type)
                        else:
                            order_placed = _place_order(symbol, target_type)
                    else:
                        logger.info(f"[_execute_crossover_trade]: Crossover not confirmed for {symbol}. Current MA9: {ma_9:.6f}, MA21: {ma_21:.6f}")
                else:
                    logger.info(f"[_execute_crossover_trade]: No crossover detected for {symbol}. Current MA9: {ma_9:.6f}, MA21: {ma_21:.6f}")
            else:
                logger.warning(f"[main]: No previous data available for symbol: {symbol}")
            if order_placed:
                mongo_client.push(doc={"symbol": symbol, "ema9": ma_9, "ema21": ma_21, "direction": direction, "created_at": datetime.now(pytz.timezone("Asia/Kolkata")).strftime("%Y-%m-%d %H:%M:%S")}, collection_name="crossover_detected")
            prev_9_ma = ma_9
            prev_21_ma = ma_21
    else:
        logger.warning("[main]: No symbols retrieved.")


def handle_trailing_sl(position):
    # Support both a collection of positions and a single TradePosition (TradePosition is a namedtuple)
    if not hasattr(position, "ticket") and isinstance(position, (list, tuple)):
        for pos in position:
            handle_trailing_sl(pos)
        return

    symbol = position.symbol
    open_price = position.price_open
    is_buy = position.type == mt5.POSITION_TYPE_BUY
    current_profit = position.profit

    symbol_info = mt5.symbol_info(symbol)
    if symbol_info is None:
        logger.error(f"[handle_trailing_sl]: Failed to get symbol info for {symbol}")
        return

    point = symbol_info.point
    digits = symbol_info.digits
    current_sl_rounded = round(position.sl, digits)

    logger.info(f"[handle_trailing_sl]: Current profit for {symbol} | sl: {current_sl_rounded:.{digits}f} | profit: {current_profit:.2f}")

    # (profit_threshold, points_to_lock)
    STEPS = [
        (90, 800),                 # for 0.1 lot size, 800 pips = 80 dollars
        # (80, 700),                 # for 0.1 lot size, 700 pips = 70 dollars
        # (70, 600),                 # for 0.1 lot size, 600 pips = 60 dollars
        # (60, 5000),                 # for 0.1 lot size, 5000 pips = 50 dollars
        (50, 400),                  # for 0.1 lot size, 400 pips = 40 dollars
        # (40, 300),                  # for 0.1 lot size, 300 pips = 30 dollars
        # (30, 150),                  # for 0.1 lot size, 150 pips = 15 dollars
        (30, 50),                  # for 0.1 lot size, 50 pips = 5 dollars
    ]
    
    points_to_lock = None
    for threshold, lock_pts in STEPS:
        if current_profit > threshold:
            points_to_lock = lock_pts
            break

    if points_to_lock is None:
        return

    # Round the entire price calculation to symbol digits
    if is_buy:
        new_sl = round(open_price + (points_to_lock * point), digits)
        if current_profit > 100:
            symbol_data = get_symbol_data(symbol, TIMEFRAME, NUM_CANDLES)
            ma_21 = calculate_ma(symbol_data, 21)
            new_sl = ma_21
        should_update = (current_sl_rounded == 0.0 or new_sl > current_sl_rounded)
    else:
        new_sl = round(open_price - (points_to_lock * point), digits)
        if current_profit > 100:
            symbol_data = get_symbol_data(symbol, TIMEFRAME, NUM_CANDLES)
            ma_21 = calculate_ma(symbol_data, 21)
            new_sl = ma_21
        should_update = (current_sl_rounded == 0.0 or new_sl < current_sl_rounded)

    if not should_update:
        return

    modify_request = {
        "action":   mt5.TRADE_ACTION_SLTP,
        "symbol":   symbol,
        "position": position.ticket,
        "sl":       new_sl,
        "tp":       position.tp,
    }

    result = mt5.order_send(modify_request)
    if result is None:
        logger.error(f"[handle_trailing_sl]: Failed to modify SL for {symbol} | result is None | error: {mt5.last_error()}")
    elif result.retcode == mt5.TRADE_RETCODE_NO_CHANGES:
        # Already at this SL, ignore harmless no-change code
        pass
    elif result.retcode != mt5.TRADE_RETCODE_DONE:
        logger.error(f"[handle_trailing_sl]: Failed to modify SL for {symbol} | retcode: {result.retcode} | error: {mt5.last_error()}")
    else:
        logger.info(f"[handle_trailing_sl]: SL modified for {symbol} | ticket: {position.ticket} | locked: {points_to_lock} pts | new SL: {new_sl:.{digits}f}")


if __name__ == "__main__":
    if not connect_mt5():
        logger.error("[main]: Failed to connect to MT5. Exiting.")
        exit(1)

    try:
        symbol = mt5_symbol.GBPUSD
        prevent_sleep()
        # _place_order(symbol, mt5.ORDER_TYPE_BUY)
        while True:
            
            global_stock_analyzer(symbol)
            positions = mt5.positions_get(symbol=symbol)
            if positions:
                for pos in positions: 
                    handle_trailing_sl(pos)  # Assuming only one position for simplicity
            logger.info("[main]: Sleeping for 300 seconds before next analysis.")
            logger.info("[main]:-------------------------------------------------------------------------------------------------")
            time.sleep(300)  # Sleep for 5 seconds before next analysis
    except Exception as e:
        logger.exception(f"[main]: Exception occurred: {e}")
    finally:
        allow_sleep()
        mt5.shutdown()
        logger.info("[main]: MT5 shutdown complete")
