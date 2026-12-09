import json
import time
import threading
import websocket
import urllib.request
import uuid
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'mexc_proto'))
import PushDataV3ApiWrapper_pb2

EXCHANGES = {
    "BINANCE": {
        "url": "wss://stream.binance.com:9443/stream"
    }
}

class LiveEngine:
    def __init__(self):
        self.data = defaultdict(dict)
        self.trades = defaultdict(list)
        self.running = True
        self.lock = threading.RLock()
        self.selected_exchange = "MEXC"
        self.selected_index = 0

        # V33: lightweight signal memory
        self.signal_memory = defaultdict(list)
        self.signal_last_record = {}

    def on_message(self, exchange, ws, message):
        try:
            if exchange == "MEXC" and isinstance(message, bytes):
                packet = PushDataV3ApiWrapper_pb2.PushDataV3ApiWrapper()
                packet.ParseFromString(message)

                if packet.WhichOneof("body") == "publicAggreDeals":
                    symbol = packet.symbol

                    for trade in packet.publicAggreDeals.deals:
                        price = float(trade.price)
                        quantity = float(trade.quantity)

                        side = {
                            1: "BUY",
                            2: "SELL"
                        }.get(trade.tradeType, "UNKNOWN")

                        self.save(
                            exchange,
                            symbol,
                            price,
                            quantity=quantity,
                            side=side,
                            quote_volume=price * quantity,
                            trade_time=trade.time,
                            trade_id=trade.tradeId
                        )
                return

            msg = json.loads(message)

            if exchange == "BINANCE":
                if "data" in msg:
                    msg = msg["data"]

                if msg.get("e") != "trade":
                    return

                price = float(msg["p"])
                quantity = float(msg["q"])
                symbol = msg["s"]
                side = "SELL" if msg["m"] else "BUY"

                self.save(
                    exchange, symbol, price,
                    quantity=quantity,
                    side=side,
                    quote_volume=price * quantity,
                    trade_id=msg.get("t")
                )
                return

            elif exchange == "BYBIT":
                if not msg.get("topic", "").startswith("publicTrade."):
                    return

                for trade in msg.get("data", []):
                    price = float(trade["p"])
                    quantity = float(trade["v"])

                    self.save(
                        exchange, trade["s"], price,
                        quantity=quantity,
                        side=trade["S"].upper(),
                        quote_volume=price * quantity,
                        trade_time=trade.get("T"),
                        trade_id=trade.get("i")
                    )
                return

            elif exchange == "OKX":
                if msg.get("arg", {}).get("channel") != "trades":
                    return

                for trade in msg.get("data", []):
                    price = float(trade["px"])
                    quantity = float(trade["sz"])

                    self.save(
                        exchange, trade["instId"], price,
                        quantity=quantity,
                        side=trade["side"].upper(),
                        quote_volume=price * quantity,
                        trade_time=trade.get("ts"),
                        trade_id=trade.get("tradeId")
                    )
                return

            elif exchange == "KUCOIN":
                if msg.get("type") != "message":
                    return

                topic = msg.get("topic", "")
                if not topic.startswith("/market/match:"):
                    return

                data = msg.get("data", {})
                symbol = topic.split(":")[-1]
                price = float(data.get("price", 0))
                quantity = float(data.get("size", 0))

                if price <= 0 or quantity <= 0:
                    return

                self.save(
                    exchange, symbol, price,
                    quantity=quantity,
                    side=data.get("side", "UNKNOWN").upper(),
                    quote_volume=price * quantity,
                    trade_time=data.get("time"),
                    trade_id=data.get("sequence")
                )
                return

            elif exchange == "GATE.IO":
                if msg.get("channel") != "spot.trades":
                    return

                if msg.get("event") != "update":
                    return

                result = msg.get("result", [])

                if isinstance(result, dict):
                    result = [result]

                for trade in result:
                    price = float(trade.get("price", 0))
                    quantity = float(trade.get("amount", 0))
                    symbol = trade.get("currency_pair")

                    if not symbol or price <= 0 or quantity <= 0:
                        continue

                    self.save(
                        exchange, symbol, price,
                        quantity=quantity,
                        side=trade.get("side", "UNKNOWN").upper(),
                        quote_volume=price * quantity,
                        trade_time=trade.get("create_time_ms"),
                        trade_id=trade.get("id")
                    )
                return

        except Exception as error:
            print(exchange, "DATA ERROR:", str(error)[:150])

    def save(self, exchange, symbol, price, **extra):
        if not symbol or price <= 0:
            return

        now = time.time()

        with self.lock:
            self.data[exchange][symbol] = {
                "price": price,
                "updated": now,
                **extra
            }

            if extra.get("side") in ("BUY", "SELL"):
                quantity = float(extra.get("quantity", 0))
                quote = float(extra.get("quote_volume", 0))

                if quantity > 0 and quote > 0:
                    history = self.trades[(exchange, symbol)]

                    history.append({
                        "time": now,
                        "price": float(price),
                        "quantity": quantity,
                        "quote": quote,
                        "side": extra["side"],
                        "trade_id": extra.get("trade_id")
                    })

                    cutoff = now - 60
                    history[:] = [
                        t for t in history
                        if t["time"] >= cutoff
                    ]

                    if len(history) > 1200:
                        del history[:-1200]

        self.evaluate_signal_performance(exchange, symbol, price, now)

    def evaluate_signal_performance(self, exchange, symbol, price, now):
        if price <= 0:
            return

        key = f"{exchange}:{symbol}"
        horizons = {"1m": 60, "5m": 300, "15m": 900}

        with self.lock:
            for record in self.signal_memory.get(key, []):
                elapsed = now - record["time"]
                evaluations = record.setdefault("evaluations", {})

                for name, seconds in horizons.items():
                    if elapsed >= seconds and name not in evaluations:
                        change = (price / record["price"] - 1) * 100

                        evaluations[name] = {
                            "return_pct": round(change, 3),
                            "success": change > 0,
                            "checked_at": now
                        }

    def signal_performance_summary(self):
        horizons = ("1m", "5m", "15m")
        results = {
            name: {"total": 0, "wins": 0, "average_return": 0}
            for name in horizons
        }

        with self.lock:
            for records in self.signal_memory.values():
                for record in records:
                    for name in horizons:
                        result = record.get("evaluations", {}).get(name)
                        if result is not None:
                            item = results[name]
                            item["total"] += 1
                            item["wins"] += int(result["success"])
                            item["average_return"] += result["return_pct"]

        for item in results.values():
            total = item["total"]
            if total:
                item["win_rate"] = round(item["wins"] / total * 100, 2)
                item["average_return"] = round(
                    item["average_return"] / total, 3
                )
            else:
                item["win_rate"] = 0

        return results

    def on_open(self, exchange, ws):
        print(exchange, "CONNECTED")

        subscriptions = {
            "BYBIT": {
                "op": "subscribe",
                "args": ["publicTrade.BTCUSDT", "publicTrade.ETHUSDT"]
            },
            "OKX": {
                "op": "subscribe",
                "args": [
                    {"channel": "trades", "instId": "BTC-USDT"},
                    {"channel": "trades", "instId": "ETH-USDT"}
                ]
            },
            "GATE.IO": {
                "time": int(time.time()),
                "channel": "spot.trades",
                "event": "subscribe",
                "payload": ["BTC_USDT", "ETH_USDT"]
            },
            "MEXC": {
                "method": "SUBSCRIPTION",
                "params": [
                    "spot@public.aggre.deals.v3.api.pb@100ms@BTCUSDT",
                    "spot@public.aggre.deals.v3.api.pb@100ms@ETHUSDT"
                ]
            }
        }

        if exchange in subscriptions:
            ws.send(json.dumps(subscriptions[exchange]))

    def run_kucoin(self):
        delay = 5

        while self.running:
            try:
                request = urllib.request.Request(
                    "https://api.kucoin.com/api/v1/bullet-public",
                    data=b"",
                    headers={"Content-Type": "application/json"},
                    method="POST"
                )

                with urllib.request.urlopen(request, timeout=15) as response:
                    result = json.loads(response.read().decode())

                if result.get("code") != "200000":
                    raise RuntimeError("KuCoin token request failed")

                token_data = result["data"]
                server = token_data["instanceServers"][0]
                endpoint = server["endpoint"]
                token = token_data["token"]
                ping_interval = server.get("pingInterval", 18000) / 1000

                connect_id = uuid.uuid4().hex
                url = (
                    endpoint + "?token=" + token
                    + "&connectId=" + connect_id
                )

                def on_open(ws):
                    print("KUCOIN CONNECTED")
                    ws.send(json.dumps({
                        "id": str(int(time.time() * 1000)),
                        "type": "subscribe",
                        "topic": "/market/match:BTC-USDT,ETH-USDT",
                        "privateChannel": False,
                        "response": True
                    }))

                    def heartbeat():
                        while self.running:
                            try:
                                time.sleep(max(5, ping_interval * 0.6))
                                ws.send(json.dumps({
                                    "id": str(int(time.time() * 1000)),
                                    "type": "ping"
                                }))
                            except Exception:
                                break

                    threading.Thread(target=heartbeat, daemon=True).start()

                ws = websocket.WebSocketApp(
                    url,
                    on_open=on_open,
                    on_message=lambda ws, msg: self.on_message("KUCOIN", ws, msg),
                    on_error=lambda ws, err: print("KUCOIN ERROR:", err),
                    on_close=lambda ws, code, msg: print("KUCOIN DISCONNECTED")
                )

                ws.run_forever()
            except Exception as error:
                print("KUCOIN CONNECTION ERROR:", error)

            if self.running:
                time.sleep(delay)
                delay = min(delay + 5, 30)


    def stop(self):
        self.running = False
        with self.lock:
            sockets = list(getattr(self, "binance_sockets", []))
        for ws in sockets:
            try:
                ws.close()
            except Exception:
                pass

    def _run_binance_batch(self, url):
        delay = 5

        while self.running:
            ws = None
            try:
                ws = websocket.WebSocketApp(
                    url,
                    on_open=lambda ws: print("BINANCE STREAM CONNECTED"),
                    on_message=lambda ws, msg: self.on_message("BINANCE", ws, msg),
                    on_error=lambda ws, err: print("BINANCE ERROR:", str(err)[:120]),
                    on_close=lambda ws, code, msg: print("BINANCE STREAM DISCONNECTED")
                )

                with self.lock:
                    if not hasattr(self, "binance_sockets"):
                        self.binance_sockets = []
                    self.binance_sockets.append(ws)

                ws.run_forever(ping_interval=20, ping_timeout=10)
                delay = 5

            except Exception as error:
                print("BINANCE STREAM ERROR:", str(error)[:150])

            finally:
                if ws is not None:
                    with self.lock:
                        sockets = getattr(self, "binance_sockets", [])
                        if ws in sockets:
                            sockets.remove(ws)

            if self.running:
                time.sleep(delay)
                delay = min(delay + 5, 30)

    def run_binance(self):
        delay = 5

        while self.running:
            try:
                request = urllib.request.Request(
                    "https://api.binance.com/api/v3/exchangeInfo",
                    headers={"User-Agent": "CryptoPumpHunterPro/1.0"}
                )

                with urllib.request.urlopen(request, timeout=25) as response:
                    info = json.loads(response.read().decode("utf-8"))

                excluded = ("UP", "DOWN", "BULL", "BEAR", "2L", "2S", "3L", "3S")
                symbols = []

                for item in info.get("symbols", []):
                    if item.get("status") != "TRADING":
                        continue
                    if item.get("quoteAsset") != "USDT":
                        continue
                    if not item.get("isSpotTradingAllowed", True):
                        continue

                    base = item.get("baseAsset", "").upper()
                    if not base or base.endswith(excluded):
                        continue

                    symbol = item.get("symbol", "").lower()
                    if symbol:
                        symbols.append(symbol)

                symbols = sorted(set(symbols))

                if not symbols:
                    raise RuntimeError("No active USDT spot markets received")

                batch_size = 100
                batches = [
                    symbols[i:i + batch_size]
                    for i in range(0, len(symbols), batch_size)
                ]

                print("=" * 45)
                print("CRYPTO PUMP HUNTER PRO")
                print("EXCHANGE: BINANCE SPOT")
                print("ACTIVE USDT MARKETS:", len(symbols))
                print("WEBSOCKET CONNECTIONS:", len(batches))
                print("=" * 45)

                with self.lock:
                    self.binance_sockets = []

                for batch in batches:
                    if not self.running:
                        break

                    streams = "/".join(
                        symbol + "@trade" for symbol in batch
                    )
                    url = (
                        "wss://stream.binance.com:9443/stream?streams="
                        + streams
                    )

                    threading.Thread(
                        target=self._run_binance_batch,
                        args=(url,),
                        daemon=True
                    ).start()

                    time.sleep(0.15)

                while self.running:
                    time.sleep(1)

                return

            except Exception as error:
                print("BINANCE MARKET ERROR:", str(error)[:180])
                if self.running:
                    time.sleep(delay)
                    delay = min(delay + 5, 30)

    def run_exchange(self, exchange, config):
        if exchange == "BINANCE":
            self.run_binance()

    def start(self):
        print("=" * 55)
        print("CRYPTO PUMP HUNTER V30")
        print("SIX EXCHANGE MONITOR")
        print("UP/DOWN: SELECT COIN | Q: EXIT")
        print("=" * 55)

        for exchange, config in EXCHANGES.items():
            thread = threading.Thread(
                target=self.run_exchange,
                args=(exchange, config),
                daemon=True
            )
            thread.start()

        try:
            while self.running:
                self.scan_all_exchanges()
                self.show_screen()
                time.sleep(5)

        except KeyboardInterrupt:
            self.running = False
            print("\nV30 STOPPED")

    def scan_all_exchanges(self):
        results = []

        with self.lock:
            snapshot = {
                exchange: list(symbols.keys())
                for exchange, symbols in self.data.items()
            }

        for exchange, symbols in snapshot.items():
            for symbol in symbols:
                try:
                    result = self.analyze_pump_score(exchange, symbol)

                    if isinstance(result, dict):
                        score = float(result.get("score", 0))
                        level = result.get("level", "UNKNOWN")
                    elif isinstance(result, (tuple, list)) and result:
                        score = float(result[0])
                        level = str(result[1]) if len(result) > 1 else "UNKNOWN"
                    elif isinstance(result, (int, float)):
                        score = float(result)
                        level = "SIGNAL"
                    else:
                        continue

                    if score >= 35:
                        results.append({
                            "exchange": exchange,
                            "symbol": symbol,
                            "score": score,
                            "level": level
                        })

                except Exception as error:
                    print("SCAN ERROR:", exchange, symbol, error)

        results.sort(key=lambda item: item["score"], reverse=True)

        print("\n========== TOP EXCHANGE SIGNALS ==========")
        if results:
            for item in results[:5]:
                print(
                    item["exchange"], "|", item["symbol"],
                    "| SCORE:", item["score"], "/100 |", item["level"]
                )
        else:
            print("No qualifying signals yet.")
        print("==========================================")

    def analyze_trades(self, exchange, symbol):

        with self.lock:
            history = list(self.trades.get((exchange, symbol), []))

        buys = sum(t["quote"] for t in history if t["side"] == "BUY")
        sells = sum(t["quote"] for t in history if t["side"] == "SELL")
        total = buys + sells

        if total <= 0:
            return None

        percent = buys / total * 100
        signal = "NEUTRAL"

        if total >= 10000 and percent >= 65:
            signal = "BUY PRESSURE"
        elif total >= 10000 and percent <= 35:
            signal = "SELL PRESSURE"

        return {
            "buy": buys,
            "sell": sells,
            "percent": percent,
            "total": total,
            "signal": signal
        }

    def analyze_buy_spike(self, exchange, symbol):
        now = time.time()

        with self.lock:
            history = list(self.trades.get((exchange, symbol), []))

        recent = [
            t for t in history
            if now - 10 <= t["time"] <= now
            and t["side"] == "BUY"
        ]

        previous = [
            t for t in history
            if now - 60 <= t["time"] < now - 10
            and t["side"] == "BUY"
        ]

        recent_buy = sum(t["quote"] for t in recent)
        previous_buy = sum(t["quote"] for t in previous)

        baseline = previous_buy / 5
        ratio = recent_buy / baseline if baseline > 0 else (
            3.0 if recent_buy >= 2000 else 0.0
        )

        signal = "NORMAL"

        if recent_buy >= 2000 and len(recent) >= 3:
            if baseline == 0 or ratio >= 2.5:
                signal = "BUY VOLUME SPIKE"

        return {
            "recent_buy": recent_buy,
            "previous_buy": previous_buy,
            "recent_count": len(recent),
            "ratio": ratio,
            "signal": signal
        }

    def analyze_price_momentum(self, exchange, symbol):
        now = time.time()

        with self.lock:
            history = list(self.trades.get((exchange, symbol), []))

        if len(history) < 2:
            return None

        latest = max(history, key=lambda t: t["time"])
        latest_price = latest["price"]

        if latest_price <= 0:
            return None

        changes = {}

        for seconds in (10, 30, 60):
            window = [
                t for t in history
                if now - seconds <= t["time"] <= now
            ]

            if len(window) < 2:
                changes[str(seconds) + "s"] = None
                continue

            first = min(window, key=lambda t: t["time"])
            first_price = first["price"]

            if first_price > 0:
                changes[str(seconds) + "s"] = round(
                    (latest_price / first_price - 1) * 100, 4
                )
            else:
                changes[str(seconds) + "s"] = None

        valid = [v for v in changes.values() if v is not None]

        signal = "INSUFFICIENT DATA"

        if valid:
            if valid[0] > 0:
                signal = "UPWARD MOMENTUM"
            elif valid[0] < 0:
                signal = "DOWNWARD MOMENTUM"
            else:
                signal = "FLAT"

        return {
            "price": latest_price,
            "changes": changes,
            "signal": signal
        }

    def analyze_whales(self, exchange, symbol, threshold=1000):

        with self.lock:
            history = list(self.trades.get((exchange, symbol), []))

        large_buys = [
            t for t in history
            if t["quote"] >= threshold and t["side"] == "BUY"
        ]
        large_sells = [
            t for t in history
            if t["quote"] >= threshold and t["side"] == "SELL"
        ]

        buy_volume = sum(t["quote"] for t in large_buys)
        sell_volume = sum(t["quote"] for t in large_sells)
        largest = max(history, key=lambda t: t["quote"], default=None)

        signal = "NO LARGE TRADES"
        if buy_volume > sell_volume and buy_volume > 0:
            signal = "LARGE BUY ACTIVITY"
        elif sell_volume > buy_volume and sell_volume > 0:
            signal = "LARGE SELL ACTIVITY"

        return {
            "buy_count": len(large_buys),
            "sell_count": len(large_sells),
            "buy_volume": buy_volume,
            "sell_volume": sell_volume,
            "largest": largest,
            "signal": signal
        }

    def record_signal(self, exchange, symbol, score, price):
        key = f"{exchange}:{symbol}"
        now = time.time()

        last = self.signal_last_record.get(key, 0)

        if now - last < 300:
            return False

        self.signal_memory[key].append({
            "time": now,
            "score": score,
            "price": price
        })

        # Keep memory lightweight
        self.signal_memory[key] = self.signal_memory[key][-20:]
        self.signal_last_record[key] = now

        return True

    def analyze_pump_score(self, exchange, symbol):
        trades = self.analyze_trades(exchange, symbol)
        whales = self.analyze_whales(exchange, symbol)
        spike = self.analyze_buy_spike(exchange, symbol)
        momentum = self.analyze_price_momentum(exchange, symbol)

        if not trades or trades["total"] < 5000:
            return {"score": 0, "level": "LOW ACTIVITY"}

        score = 0
        percent = trades["percent"]
        total = trades["total"]

        score += min(30, max(0, (percent - 50) * 0.6))

        if total >= 50000:
            score += 20
        elif total >= 25000:
            score += 15
        elif total >= 10000:
            score += 10
        elif total >= 5000:
            score += 5

        if whales:
            buy = whales["buy_volume"]
            sell = whales["sell_volume"]

            if buy > sell and buy > 0:
                score += 20
            elif sell > buy and sell > 0:
                score -= 15

        if spike:
            if spike["signal"] == "BUY VOLUME SPIKE":
                score += 30
            elif spike["recent_buy"] >= 1000 and spike["ratio"] >= 1.5:
                score += 10

        if momentum:
            changes = momentum.get("changes", {})
            change = next(
                (changes.get(period) for period in ("10s", "30s", "60s")
                 if changes.get(period) is not None),
                None
            )

            if change is not None:
                if change >= 0.5:
                    score += 15
                elif change > 0.15:
                    score += 10
                elif change <= -0.5:
                    score -= 10
                elif change < -0.15:
                    score -= 5

        score = max(0, min(100, round(score)))

        if score >= 75:
            level = "STRONG SETUP"
        elif score >= 55:
            level = "WATCHLIST"
        elif score >= 35:
            level = "WEAK"
        else:
            level = "LOW ACTIVITY"

        latest = self.data.get(exchange, {}).get(symbol, {})
        signal_price = latest.get("price", 0)

        if signal_price > 0:
            self.record_signal(
                exchange, symbol, score, signal_price
            )

        return {
            "score": score,
            "level": level,
            "price_momentum": momentum
        }

    def show_screen(self):
        with self.lock:
            print("\n" + "=" * 55)
            print("EXCHANGE:", self.selected_exchange)
            print("COINS (LATEST PRICE)")
            print("-" * 55)

            coins = list(self.data[self.selected_exchange].items())

            if not coins:
                print("WAITING FOR LIVE DATA...")
                return

            coins.sort(key=lambda item: item[0])

            for index, (symbol, info) in enumerate(coins):
                marker = ">>" if index == self.selected_index else "  "
                age = int(time.time() - info["updated"])
                print(
                    marker, symbol,
                    "|", info["price"],
                    "|", age, "sec ago"
                )
                result = self.analyze_trades(
                    self.selected_exchange, symbol
                )
                if result:
                    print(
                        "BUY:", round(result["buy"], 2),
                        "| SELL:", round(result["sell"], 2),
                        "| BUY%:", round(result["percent"], 1),
                        "|", result["signal"]
                    )

                whale = self.analyze_whales(
                    self.selected_exchange, symbol
                )
                if whale:
                    largest = whale["largest"]
                    largest_text = (
                        f'{largest["quote"]:.2f} USDT ({largest["side"]})'
                        if largest else "N/A"
                    )
                    print(
                        "LARGE BUYS:", whale["buy_count"],
                        "| BUY VOL:", round(whale["buy_volume"], 2), "USDT"
                    )
                    print(
                        "LARGE SELLS:", whale["sell_count"],
                        "| SELL VOL:", round(whale["sell_volume"], 2), "USDT"
                    )
                    print("BIGGEST TRADE:", largest_text)
                    print("WHALE ACTIVITY:", whale["signal"])

                spike = self.analyze_buy_spike(
                    self.selected_exchange, symbol
                )
                if spike:
                    print(
                        "BUY LAST 10 SEC:",
                        round(spike["recent_buy"], 2), "USDT"
                    )
                    print(
                        "PREVIOUS 50 SEC:",
                        round(spike["previous_buy"], 2), "USDT"
                    )
                    print(
                        "BUY INCREASE:",
                        round(spike["ratio"], 2), "x"
                    )
                    print("PUMP ALERT:", spike["signal"])
                    pump = self.analyze_pump_score(self.selected_exchange, symbol)
                    if pump:
                        print("PUMP SCORE:", pump["score"], "/ 100 |", pump["level"])

                momentum = pump.get("price_momentum")
                if momentum:
                    changes = momentum.get("changes", {})
                    print(
                        "PRICE MOMENTUM:",
                        momentum.get("signal"),
                        "| 10s:", changes.get("10s"),
                        "| 30s:", changes.get("30s"),
                        "| 60s:", changes.get("60s")
                    )

            print("-" * 55)
            print("UPDATED:", time.strftime("%H:%M:%S"))


if __name__ == "__main__":
    LiveEngine().start()
