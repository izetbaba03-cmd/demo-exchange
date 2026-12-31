"""سوق التجربة: منصة تداول تجريبية (رصيد وهمي). لا تتصل بأي حساب أو محفظة.

التشغيل:
    pip install "streamlit>=1.37" plotly pandas requests
    streamlit run demo_exchange.py
"""
import random
import time

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

FEE = 0.001
START = 10_000.0
SYMBOLS = {"BTC": 60000, "ETH": 3000, "SOL": 150, "BNB": 600}  # القيم للمحاكاة فقط
API = "https://data-api.binance.vision/api/v3/klines"


def fresh():
    return {"cash": START, "positions": {}, "orders": [], "history": []}


@st.cache_data(ttl=5, show_spinner=False)
def live_candles(symbol, interval):
    r = requests.get(API, params={"symbol": symbol + "USDT", "interval": interval, "limit": 150}, timeout=5)
    r.raise_for_status()
    df = pd.DataFrame([row[:5] for row in r.json()], columns=["time", "open", "high", "low", "close"])
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    return df.astype({c: float for c in ["open", "high", "low", "close"]})


def fake_candles(symbol):
    """سوق وهمي يستخدم إذا تعذر الاتصال."""
    key = "fake_" + symbol
    rows = st.session_state.setdefault(key, [])
    price = rows[-1][4] if rows else SYMBOLS[symbol]
    for _ in range(1 if rows else 150):
        close = price * (1 + random.gauss(0, 0.002))
        rows.append([time.time() + len(rows), price, max(price, close) * 1.001, min(price, close) * 0.999, close])
        price = close
    del rows[:-150]
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close"])
    df["time"] = pd.to_datetime(df["time"], unit="s")
    return df


def candles(symbol, interval):
    # لا نخلط السعر الحقيقي بالوهمي بعد نجاح الاتصال، حتى لا تنفذ أوامر بسعر خاطئ
    try:
        df = live_candles(symbol, interval)
        st.session_state.was_live = True
        return df, True
    except (requests.RequestException, ValueError):
        if st.session_state.get("was_live"):
            return None, False
        return fake_candles(symbol), False


def buy(acc, symbol, price, usd, stop=0.0, take=0.0):
    cost = usd * (1 + FEE)
    if usd <= 0 or cost > acc["cash"]:
        return "الرصيد لا يكفي أو المبلغ غير صحيح"
    pos = acc["positions"].get(symbol, {"qty": 0.0, "cost": 0.0})
    pos = {"qty": pos["qty"] + usd / price, "cost": pos["cost"] + cost, "stop": stop, "take": take}
    acc["positions"][symbol] = pos
    acc["cash"] -= cost
    log(acc, "شراء", symbol, usd / price, price)


def sell(acc, symbol, price, fraction=1.0, reason="بيع"):
    pos = acc["positions"].get(symbol)
    if not pos:
        return "لا تملك هذه العملة"
    qty = pos["qty"] * fraction
    pnl = qty * price * (1 - FEE) - pos["cost"] * fraction
    acc["cash"] += qty * price * (1 - FEE)
    if fraction >= 0.999:
        del acc["positions"][symbol]
    else:
        pos["qty"] -= qty
        pos["cost"] *= 1 - fraction
    log(acc, reason, symbol, qty, price, pnl)


def log(acc, kind, symbol, qty, price, pnl=None):
    acc["history"].insert(0, {"الوقت": time.strftime("%Y-%m-%d %H:%M:%S"), "العملية": kind, "العملة": symbol,
                              "الكمية": round(qty, 8), "السعر": round(price, 2),
                              "الربح/الخسارة": None if pnl is None else round(pnl, 2)})


def process(acc, symbol, price):
    """تنفيذ الأوامر المعلقة ووقف الخسارة وجني الربح (فقط والصفحة مفتوحة)."""
    for o in [o for o in acc["orders"] if o["symbol"] == symbol and price <= o["limit"]]:
        acc["orders"].remove(o)
        error = buy(acc, symbol, price, o["usd"], o["stop"], o["take"])
        if error:
            st.toast(f"ألغي أمر {symbol}: {error}")
    pos = acc["positions"].get(symbol)
    if pos and pos["stop"] and price <= pos["stop"]:
        sell(acc, symbol, price, reason="وقف خسارة")
    elif pos and pos["take"] and price >= pos["take"]:
        sell(acc, symbol, price, reason="جني ربح")


st.set_page_config(page_title="سوق التجربة", page_icon="📊", layout="wide")
st.markdown("<style>[data-testid=stMain]{direction:rtl}[data-testid=stPlotlyChart]{direction:ltr}</style>", unsafe_allow_html=True)
if "acc" not in st.session_state:
    st.session_state.acc = fresh()  # حساب مستقل لكل زائر، يبدأ من جديد عند تحديث الصفحة
acc = st.session_state.acc

st.title("📊 سوق التجربة")
st.warning("حساب تجريبي: الرصيد وهمي ولا يوجد إيداع أو سحب أو تداول حقيقي.")
left, right = st.columns(2)
symbol = left.selectbox("العملة", list(SYMBOLS))
interval = right.selectbox("إطار الشمعة", ["1m", "5m", "1h", "1d"])


@st.fragment(run_every=5)
def market():
    prices = {}
    watched = {symbol, *acc["positions"], *(o["symbol"] for o in acc["orders"])}
    for s in watched:
        df, live = candles(s, interval)
        if df is None:
            st.error("انقطع الاتصال بمصدر الأسعار، التداول متوقف مؤقتاً.")
            return
        prices[s] = float(df["close"].iloc[-1])
        process(acc, s, prices[s])
        if s == symbol:
            chart, is_live = df, live

    equity = acc["cash"] + sum(p["qty"] * prices[s] for s, p in acc["positions"].items())
    a, b, c = st.columns(3)
    a.metric("قيمة المحفظة", f"${equity:,.2f}", f"{(equity / START - 1) * 100:+.2f}%")
    b.metric("الرصيد المتاح", f"${acc['cash']:,.2f}")
    price = prices[symbol]
    c.metric(f"سعر {symbol}", f"${price:,.2f}")
    st.caption("أسعار Binance العامة" if is_live else "⚠️ تعذر الاتصال: الأسعار الآن وهمية (محاكاة)")

    fig = go.Figure(go.Candlestick(x=chart.time, open=chart.open, high=chart.high,
                                   low=chart.low, close=chart.close, name=symbol))
    for n in (20, 50):
        fig.add_scatter(x=chart.time, y=chart.close.rolling(n).mean(), name=f"MA{n}", line={"width": 1})
    fig.update_layout(height=420, template="plotly_dark", xaxis_rangeslider_visible=False,
                      margin={"l": 0, "r": 0, "t": 10, "b": 0}, uirevision=symbol + interval)
    st.plotly_chart(fig, key="chart")

    with st.form("order"):
        kind = st.radio("نوع الأمر", ["سوق (فوري)", "محدد (اشترِ عند سعر أقل)"], horizontal=True)
        usd = st.number_input("المبلغ ($)", min_value=10.0, value=100.0, step=10.0)
        x, y, z = st.columns(3)
        limit = x.number_input("السعر المحدد", min_value=0.0, help="للأمر المحدد فقط")
        stop = y.number_input("وقف الخسارة (سعر)", min_value=0.0)
        take = z.number_input("جني الربح (سعر)", min_value=0.0)
        if st.form_submit_button("شراء", type="primary"):
            entry = limit if kind.startswith("محدد") else price
            if entry <= 0 or (stop and stop >= entry) or (take and take <= entry):
                st.error("تأكد من الأسعار: الوقف أقل من سعر الدخول، والهدف أعلى منه.")
            elif kind.startswith("محدد"):
                acc["orders"].append({"symbol": symbol, "usd": usd, "limit": limit, "stop": stop, "take": take})
                st.success("تم تسجيل الأمر")
            else:
                error = buy(acc, symbol, price, usd, stop, take)
                st.error(error) if error else st.success("تم الشراء")

    st.subheader("مراكزك")
    for s, p in list(acc["positions"].items()):
        value = p["qty"] * prices[s]
        row, btn = st.columns([4, 1])
        row.write(f"**{s}** · {p['qty']:.6f} · ${value:,.2f} · ربح/خسارة: ${value - p['cost']:+,.2f}")
        if btn.button("بيع الكل", key="sell_" + s):
            sell(acc, s, prices[s])
            st.rerun(scope="fragment")
    for i, o in enumerate(acc["orders"]):
        row, btn = st.columns([4, 1])
        row.write(f"أمر معلق: {o['symbol']} بمبلغ ${o['usd']:,.0f} عند ${o['limit']:,.2f}")
        if btn.button("إلغاء", key=f"cancel_{i}"):
            acc["orders"].pop(i)
            st.rerun(scope="fragment")

    st.subheader("السجل")
    if acc["history"]:
        history = pd.DataFrame(acc["history"])
        st.dataframe(history, hide_index=True)
        st.download_button("تنزيل CSV", history.to_csv(index=False).encode("utf-8-sig"), "history.csv")


market()

if st.button("تصفير الحساب التجريبي"):
    st.session_state.acc = fresh()
    st.rerun()
