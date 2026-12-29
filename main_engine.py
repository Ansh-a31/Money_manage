# from Algo.btc.btc_ma_9_21_15min import global_stock_analyzer as btc_scheduler, handle_trailing_sl as btc_trailing_sl
from Algo.btc.btc_ma_9_21_1hr import global_stock_analyzer as btc_scheduler_1hr, handle_trailing_sl as btc_trailing_sl_1hr
from Algo.xauusd.xauusd_ma_9_21_15min import global_stock_analyzer as xauusd_scheduler, handle_trailing_sl as xauusd_trailing_sl
from Algo.eth.eth_ma_9_21_1hr import global_stock_analyzer as eth_scheduler, handle_trailing_sl as eth_trailing_sl
from Algo.gbpusd.gbp_ma_9_21_1h import global_stock_analyzer as gbpusd_scheduler, handle_trailing_sl as gbpusd_trailing_sl
# from Algo.usdcad.cad_ma_9_21_15min import global_stock_analyzer as usdcad_scheduler, handle_trailing_sl as usdcad_trailing_sl
# from Algo.audusd.aud_ma_9_21_15min import global_stock_analyzer as audusd_scheduler, handle_trailing_sl as audusd_trailing_sl
# from Algo.nzdusd.nzd_ma_9_21_15min import global_stock_analyzer as nzdusd_scheduler, handle_trailing_sl as nzdusd_trailing_sl
from Algo.logger import logger
import MetaTrader5 as mt5
from Algo.credentials import login, password, server
from Algo.common.common import prevent_sleep, allow_sleep
import time
from Algo.symbol_directory import mt5_symbol

def connect_mt5() -> bool:
    if not mt5.initialize():
        logger.error(f"[connect_mt5]: MT5 init failed: {mt5.last_error()}")
        return False
    if not mt5.login(login, password, server):
        logger.error(f"[connect_mt5]: MT5 login failed: {mt5.last_error()}")
        return False
    return True


if __name__ == "__main__":
    if not connect_mt5():
        logger.error("[main engine]: Failed to connect to MT5. Exiting.")
        exit(1)

    try:
        prevent_sleep()
        while True:
            # logger.info("[main][BTC 15min]:---------------------------------------")
            # btc_scheduler(mt5_symbol.BTCUSD)
            # positions = mt5.positions_get(symbol=mt5_symbol.BTCUSD)
            # if positions:
            #     for pos in positions: 
            #         btc_trailing_sl(pos)  # Assuming only one position for simplicity
            # # logger.info("[main][BTC]: Sleeping for 5 seconds before next analysis.")
            # # python -m Algo.btc.MA_9_21_1min             for running the BTC algo separately
            # logger.info("[main]:---------------------------------------")

            # logger.info("[main][BTC 1H]:---------------------------------------")
            # btc_scheduler_1hr(mt5_symbol.BTCUSD)
            # positions = mt5.positions_get(symbol=mt5_symbol.BTCUSD)
            # if positions:
            #     for pos in positions: 
            #         btc_trailing_sl_1hr(pos)  # Assuming only one position for simplicity
            # # logger.info("[main][BTC]: Sleeping for 5 seconds before next analysis.")
            # # python -m Algo.btc.MA_9_21_1min             for running the BTC algo separately
            # logger.info("[main]:---------------------------------------")
            

            # usdcad_scheduler(mt5_symbol.USDCAD)
            # positions = mt5.positions_get(symbol=mt5_symbol.USDCAD)
            # if positions:
            #     for pos in positions: 
            #         usdcad_trailing_sl(pos)  # Assuming only one position for simplicity

            # logger.info("[main]:---------------------------------------")

            
            
            # audusd_scheduler(mt5_symbol.AUDUSD)
            # positions = mt5.positions_get(symbol=mt5_symbol.AUDUSD)
            # if positions:
            #     for pos in positions: 
            #         audusd_trailing_sl(pos)  # Assuming only one position for simplicity

            # logger.info("[main]:---------------------------------------")


           
            # nzdusd_scheduler(mt5_symbol.NZDUSD)
            # positions = mt5.positions_get(symbol=mt5_symbol.NZDUSD)
            # if positions:
            #     for pos in positions: 
            #         nzdusd_trailing_sl(pos)  # Assuming only one position for simplicity

            # logger.info("[main]:---------------------------------------")

    
            xauusd_scheduler(mt5_symbol.XAUUSD)
            positions = mt5.positions_get(symbol=mt5_symbol.XAUUSD)
            if positions:
                for pos in positions: 
                    xauusd_trailing_sl(pos)  # Assuming only one position for simplicity
            # logger.info("[main][XAUUSD]: Sleeping for 300 seconds before next analysis.")
            # python -m Algo.xauusd.xauusd_ma_9_21_15min             for running the XAUUSD algo separately
            logger.info("[main]:----------------------------------------")


            # logger.info("[main][ETH 15min]:---------------------------------------")
            # eth_scheduler(mt5_symbol.ETHUSD)
            # positions = mt5.positions_get(symbol=mt5_symbol.ETHUSD)
            # if positions:
            #     for pos in positions: 
            #         eth_trailing_sl(pos)  # Assuming only one position for simplicity
            # # logger.info("[main][ETH]: Sleeping for 300 seconds before next analysis.")
            # # python -m Algo.eth.eth_ma_9_21_15min              for running the ETH algo separately
            # logger.info("[main]:-----------------------------------------")

            # change timeframe to 1hr 
            # gbpusd_scheduler(mt5_symbol.GBPUSD)
            # positions = mt5.positions_get(symbol=mt5_symbol.GBPUSD)
            # if positions:
            #     for pos in positions: 
            #         gbpusd_trailing_sl(pos)  # Assuming only one position for simplicity
            # # logger.info("[main][GBPUSD]: Sleeping for 300 seconds before next analysis.")
            # #  python -m Algo.gbpusd.gbp_ma_9_21_15min              for running the GBPUSD algo separately
            # logger.info("[main]:------------------------------------------")
            

            logger.info("[main]: Sleeping for 60 seconds before next analysis.")
            logger.info("[main]:-------------------------------------------------------------------------------------------------")
            logger.info("[main]:-------------------------------------------------------------------------------------------------")
            time.sleep(60)  # Sleep for 60 seconds before next analysis
    
    except Exception as e:
        logger.exception(f"[main_engine]: Exception occurred: {e}")
    finally:
        allow_sleep()
        mt5.shutdown()
        logger.info("[main]: MT5 shutdown complete")

