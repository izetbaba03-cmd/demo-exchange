# demo-exchange
"""سوق التجربة: منصة تداول تعليمية برصيد وهمي. لا تتصل بأي حساب أو محفظة حقيقية."""
import json
import os
import random
import time

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

FEE = 0.001
START = 10_000.0
SAVE_PATH = "demo_account.json"
TFS = ["1m", "5m", "15m", "1h", "4h", "1d"]
# الأسعار هنا للمحاكاة فقط عند تعذر الاتصال
COINS = {"BTC": ("بيتكوين", 60000), "ETH": ("إيثيريوم", 3000), "SOL": ("سولانا", 150), "BNB": ("BNB", 600),
         "XRP": ("ريبل", 0.6), "ADA": ("كاردانو", 0.45), "DOGE": ("دوج", 0.12), "AVAX": ("أفالانش", 30)}
API = "https://data-api.binance.vision/api/v3/"


# ---------- البيانات ----------
@st.cache_data(ttl=5, show_spinner=False)
def live_candles(symbol, interval):
    r = requests.get(API + "klines", params={"symbol": symbol + "USDT", "interval": interval, "limit": 200}, timeout=5)
    r.raise_for_status()
    cols = ["time", "open", "high", "low", "close", "volume"]
    df = pd.DataFrame([row[:6] for row in r.json()], columns=cols)
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    return df.astype({c: float for c in cols[1:]})


@st.cache_data(ttl=20, show_spinner=False)
def live_overview():
    wanted = json.dumps([s + "USDT" for s in COINS], separators=(",", ":"))
    r = requests.get(API + "ticker/24hr", params={"symbols": wanted}, timeout=5)
    r.raise_for_status()
    return {t["symbol"][:-4]: (float(t["lastPrice"]), float(t["priceChangePercent"])) for t in r.json()}


@st.cache_data(ttl=3, show_spinner=False)
def live_trades(symbol):
    r = requests.get(API + "trades", params={"symbol": symbol + "USDT", "limit": 15}, timeout=5)
    r.raise_for_status()
    return [(float(t["price"]), float(t["qty"]), t["isBuyerMaker"]) for t in r.json()][::-1]


@st.cache_data(ttl=4, show_spinner=False)
def live_depth(symbol):
    r = requests.get(API + "depth", params={"symbol": symbol + "USDT", "limit": 10}, timeout=5)
    r.raise_for_status()
    d = r.json()
    return ([(float(p), float(q)) for p, q in d["asks"][:8]], [(float(p), float(q)) for p, q in d["bids"][:8]])


def fake_candles(symbol):
    rows = st.session_state.setdefault("fake_" + symbol, [])
    price = rows[-1][4] if rows else COINS[symbol][1]
    for _ in range(1 if rows else 200):
        close = price * (1 + random.gauss(0, 0.002))
        stamp = rows[-1][0] + 60 if rows else time.time() - 200 * 60
        rows.append([stamp, price, max(price, close) * 1.001, min(price, close) * 0.999, close,
                     random.uniform(10, 100)])
        price = close
    del rows[:-200]
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])
    df["time"] = pd.to_datetime(df["time"], unit="s")
    return df


def candles(symbol, interval):
    """يرجع (البيانات، هل هي حقيقية). لا نخلط الوهمي بالحقيقي بعد نجاح الاتصال."""
    try:
        df = live_candles(symbol, interval)
        st.session_state.was_live = True
        return df, True
    except (requests.RequestException, ValueError, KeyError):
        if st.session_state.get("was_live"):
            return None, False
        return fake_candles(symbol), False


def rsi(close, period=14):
    diff = close.diff()
    gain = diff.clip(lower=0).ewm(alpha=1 / period, min_periods=period).mean()
    loss = (-diff.clip(upper=0)).ewm(alpha=1 / period, min_periods=period).mean()
    return 100 - 100 / (1 + gain / loss)


def cumulative(levels):
    """عمق تراكمي كما في المنصات الحقيقية."""
    total, out = 0.0, []
    for p, q in levels:
        total += q
        out.append((p, q, total))
    return out


# ---------- الحساب ----------
def fresh():
    return {"cash": START, "positions": {}, "orders": [], "history": [], "equity": []}


def save_acc(acc):
    try:
        with open(SAVE_PATH, "w", encoding="utf-8") as f:
            json.dump(acc, f, ensure_ascii=False)
    except OSError:
        pass


def load_acc():
    try:
        with open(SAVE_PATH, encoding="utf-8") as f:
            loaded = json.load(f)
        assert set(fresh()) <= set(loaded) and isinstance(loaded["cash"], (int, float))
        return loaded
    except (OSError, ValueError, AssertionError, TypeError):
        return None


def log(acc, kind, symbol, qty, price, pnl=None):
    acc["history"].insert(0, {"الوقت": time.strftime("%m-%d %H:%M:%S"), "العملية": kind, "العملة": symbol,
                              "الكمية": round(qty, 6), "السعر": round(price, 4),
                              "الربح": None if pnl is None else round(pnl, 2)})
    save_acc(acc)


def buy(acc, symbol, price, usd, stop=0.0, take=0.0, trail=0.0):
    cost = usd * (1 + FEE)
    if usd <= 0 or cost > acc["cash"]:
        return "الرصيد لا يكفي"
    old = acc["positions"].get(symbol, {"qty": 0.0, "cost": 0.0})
    acc["positions"][symbol] = {"qty": old["qty"] + usd / price, "cost": old["cost"] + cost,
                                "stop": stop, "take": take, "trail": trail, "peak": price}
    acc["cash"] -= cost
    save_acc(acc)
    log(acc, "شراء", symbol, usd / price, price)


def sell(acc, symbol, price, fraction=1.0, reason="بيع"):
    pos = acc["positions"][symbol]
    qty = pos["qty"] * fraction
    received = qty * price * (1 - FEE)
    pnl = received - pos["cost"] * fraction
    acc["cash"] += received
    if fraction >= 0.999:
        del acc["positions"][symbol]
    else:
        pos["qty"] -= qty
        pos["cost"] *= 1 - fraction
    save_acc(acc)
    log(acc, reason, symbol, qty, price, pnl)


def process(acc, symbol, price):
    """الأوامر المعلقة ووقف الخسارة والوقف المتحرك وجني الربح."""
    for o in [o for o in acc["orders"] if o["symbol"] == symbol and price <= o["limit"]]:
        acc["orders"].remove(o)
        error = buy(acc, symbol, price, o["usd"], o["stop"], o["take"], o["trail"])
        st.toast(f"أمر {symbol}: {error or 'تم التنفيذ'}")
    save_acc(acc)
    pos = acc["positions"].get(symbol)
    if not pos:
        return
    pos["peak"] = max(pos["peak"], price)
    reason = None
    if pos["stop"] and price <= pos["stop"]:
        reason = "وقف خسارة"
    elif pos["trail"] and price <= pos["peak"] * (1 - pos["trail"] / 100):
        reason = "وقف متحرك"
    elif pos["take"] and price >= pos["take"]:
        reason = "جني ربح"
    if reason:
        sell(acc, symbol, price, reason=reason)
        st.toast(f"{reason}: {symbol}")


def fmt(price):
    return f"${price:,.2f}" if price >= 10 else f"${price:,.4f}"


def depth(symbol, price, live):
    """دفتر الأوامر: حقيقي عند توفر الاتصال، وإلا محاكاة."""
    if live:
        try:
            return live_depth(symbol)
        except (requests.RequestException, ValueError, KeyError):
            return None
    return ([(price * (1 + i * 0.0002), random.uniform(0.05, 3)) for i in range(1, 9)],
            [(price * (1 - i * 0.0002), random.uniform(0.05, 3)) for i in range(1, 9)])


def book_html(asks, bids, price):
    asks, bids = cumulative(asks), cumulative(bids)
    biggest = max(t for *_, t in asks + bids)

    def rows(levels, color, shade):
        return "".join(
            f'<div class="ob" style="background:linear-gradient(to left,{shade} {t / biggest:.0%},transparent 0)">'
            f'<span style="color:{color}">{p:,.4f}</span><span>{q:,.4f}</span><span>{t:,.2f}</span></div>'
            for p, q, t in levels)

    return ('<div class="book"><div class="ob h"><span>السعر</span><span>الكمية</span><span>التراكمي</span></div>'
            + rows(asks[::-1], "#f6465d", "#f6465d26")
            + f'<div class="mid">{fmt(price)}</div>' + rows(bids, "#2ebd85", "#2ebd8526") + "</div>")


def trades_html(trades):
    return '<div class="book tape-col"><div class="ob h"><span>الصفقات الأخيرة</span></div>' + "".join(
        f'<div class="ob" style="color:{"#f6465d" if maker else "#2ebd85"}">'
        f'<span>{fmt(p)}</span><span>{q:.4f}</span><span>{p * q:,.0f}</span></div>'
        for p, q, maker in trades) + "</div>"


# ---------- الواجهة ----------
st.set_page_config(page_title="سوق التجربة", page_icon="📊", layout="wide", initial_sidebar_state="collapsed")
st.markdown("""<style>
.stApp{background:#0b0e14;color:#e6e8ee}
header[data-testid=stHeader]{background:#0b0e14}
[data-testid=stMain]{direction:rtl}
[data-testid=stPlotlyChart],[data-testid=stDataFrame]{direction:ltr}
.block-container{padding:2.5rem .7rem 4rem;max-width:1500px}
[data-testid=stVerticalBlockBorderWrapper]{background:#131722;border-radius:8px}
.top{display:flex;flex-wrap:wrap;gap:8px 22px;align-items:center;background:#131722;border-radius:8px;padding:10px 14px}
.top b{font-size:1.05rem}.top small{display:block;color:#848e9c;font-size:.72rem}
.top .big{font-size:1.5rem;font-weight:800;direction:ltr;font-family:"JetBrains Mono",Consolas,monospace;letter-spacing:-.5px}
.tag{background:#fcd535;color:#111;border-radius:4px;padding:1px 8px;font-size:.72rem;font-weight:700}
.tape{display:flex;gap:16px;overflow-x:auto;white-space:nowrap;font-size:.8rem;padding:6px 2px;direction:ltr}
.book{background:#131722;border-radius:8px;padding:8px;font:12px/1.9 monospace;direction:rtl}
.tape-col{margin-top:8px;max-height:280px;overflow:hidden}
.ob{display:grid;grid-template-columns:1fr 1fr 1fr;text-align:center}.ob.h{color:#848e9c}
.mid{text-align:center;font-size:1.1rem;font-weight:800;padding:4px}
[data-testid=stTabs] button{font-weight:700;color:#848e9c}
[data-testid=stTabs] button[aria-selected=true]{color:#eaecef;border-bottom:2px solid #fcd535}
.st-key-buybtn button{background:#2ebd85;border:0;color:#fff;font-weight:800}
[class*=st-key-sell_] button{border-color:#f6465d;color:#f6465d}
.st-key-tf button{min-width:52px;font-weight:700}
</style>""", unsafe_allow_html=True)

saved = load_acc()
if saved is not None and "restored_once" not in st.session_state:
    st.session_state.acc = saved
    st.session_state.restored_once = True
if "acc" not in st.session_state:
    st.session_state.acc = fresh()

st.markdown('<b style="font-size:1.25rem">◆ سوق التجربة</b> <span class="tag">حساب تجريبي · رصيد وهمي</span>',
            unsafe_allow_html=True)

head = st.columns([1, 4])
symbol = head[0].selectbox("الزوج", list(COINS), format_func=lambda s: f"{s}/USDT", label_visibility="collapsed")

# شريط الأطر الزمني
st.session_state.setdefault("interval", "5m")
tf_cols = head[1].columns(len(TFS))
for i, tf in enumerate(TFS):
    if tf_cols[i].button(tf, key=f"tf_{tf}",
                         type="primary" if tf == st.session_state.interval else "secondary"):
        st.session_state.interval = tf
        st.rerun(scope="fragment")
interval = st.session_state.interval


@st.fragment(run_every=5)
def platform():
    acc = st.session_state.acc
    data, prices, live = {}, {}, False
    for s in {symbol, *acc["positions"], *(o["symbol"] for o in acc["orders"])}:
        df, is_live = candles(s, interval)
        if df is None:
            st.error("انقطع الاتصال بمصدر الأسعار، التداول متوقف مؤقتاً.")
            return
        data[s], prices[s] = df, float(df.close.iloc[-1])
        if s == symbol:
            live = is_live
        process(acc, s, prices[s])

    price, chart = prices[symbol], data[symbol]
    equity = acc["cash"] + sum(p["qty"] * prices[s] for s, p in acc["positions"].items())
    acc["equity"] = (acc["equity"] + [[time.time(), equity]])[-500:]
    save_acc(acc)

    try:
        overview = live_overview() if live else {}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        overview = {}
    change = overview.get(symbol, (0, (price / chart.close.iloc[0] - 1) * 100))[1]
    color = "#2ebd85" if change >= 0 else "#f6465d"
    st.markdown(
        f'<div class="top"><b>{symbol}/USDT</b><span class="big" style="color:{color}">{fmt(price)}</span>'
        f'<span><small>{"تغير 24 ساعة" if symbol in overview else "تغير الرسم"}</small>'
        f'<b style="color:{color};direction:ltr;display:inline-block">{change:+.2f}%</b></span>'
        f'<span><small>أعلى بالرسم</small><b>{fmt(chart.high.max())}</b></span>'
        f'<span><small>أدنى بالرسم</small><b>{fmt(chart.low.min())}</b></span>'
        f'<span><small>محفظتك</small><b>${equity:,.2f}</b></span></div>', unsafe_allow_html=True)
    if overview:
        st.markdown('<div class="tape">' + "".join(
            f'<span>{s} <b style="color:{"#2ebd85" if ch >= 0 else "#f6465d"}">{fmt(p)} {ch:+.2f}%</b></span>'
            for s, (p, ch) in overview.items()) + "</div>", unsafe_allow_html=True)
    st.caption("🟢 أسعار Binance العامة" if live else "🟠 تعذر الاتصال: الأسعار والدفتر وهمية (محاكاة)")

    chart_col, book_col, order_col = st.columns([3.2, 1.3, 1.3])

    with chart_col:
        fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.66, 0.16, 0.18], vertical_spacing=0.03)
        view = chart.tail(80)
        fig.add_trace(go.Candlestick(x=view.time, open=view.open, high=view.high, low=view.low, close=view.close,
                                     increasing_line_color="#2ebd85", decreasing_line_color="#
