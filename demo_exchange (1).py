"""سوق التجربة: منصة تداول تعليمية برصيد وهمي. لا تتصل بأي حساب أو محفظة حقيقية."""
import json
import random
import time

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from plotly.subplots import make_subplots

FEE = 0.001
START = 10_000.0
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


# ---------- الحساب ----------
def fresh():
    return {"cash": START, "positions": {}, "orders": [], "history": [], "equity": []}


def log(acc, kind, symbol, qty, price, pnl=None):
    acc["history"].insert(0, {"الوقت": time.strftime("%m-%d %H:%M:%S"), "العملية": kind, "العملة": symbol,
                              "الكمية": round(qty, 6), "السعر": round(price, 4),
                              "الربح": None if pnl is None else round(pnl, 2)})


def buy(acc, symbol, price, usd, stop=0.0, take=0.0, trail=0.0):
    cost = usd * (1 + FEE)
    if usd <= 0 or cost > acc["cash"]:
        return "الرصيد لا يكفي"
    old = acc["positions"].get(symbol, {"qty": 0.0, "cost": 0.0})
    acc["positions"][symbol] = {"qty": old["qty"] + usd / price, "cost": old["cost"] + cost,
                                "stop": stop, "take": take, "trail": trail, "peak": price}
    acc["cash"] -= cost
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
    log(acc, reason, symbol, qty, price, pnl)


def process(acc, symbol, price):
    """الأوامر المعلقة ووقف الخسارة والوقف المتحرك وجني الربح."""
    for o in [o for o in acc["orders"] if o["symbol"] == symbol and price <= o["limit"]]:
        acc["orders"].remove(o)
        error = buy(acc, symbol, price, o["usd"], o["stop"], o["take"], o["trail"])
        st.toast(f"أمر {symbol}: {error or 'تم التنفيذ'}")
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


# ---------- الواجهة ----------
st.set_page_config(page_title="سوق التجربة", page_icon="📊", layout="wide")
st.markdown("""<style>
[data-testid=stMain]{direction:rtl}
[data-testid=stPlotlyChart],[data-testid=stDataFrame]{direction:ltr}
.block-container{padding:2.5rem 1rem 4rem}
h1{font-size:1.7rem!important}
[data-testid=stMetric]{background:#8881;border:1px solid #8883;border-radius:12px;padding:10px}
[data-testid=stMetricValue]{font-size:1.35rem;direction:ltr}
</style>""", unsafe_allow_html=True)

if "acc" not in st.session_state:
    st.session_state.acc = fresh()

st.title("📊 سوق التجربة")
st.caption("⚠️ منصة تعليمية: الرصيد وهمي، ولا يوجد إيداع أو سحب أو تداول حقيقي.")
c1, c2 = st.columns(2)
symbol = c1.selectbox("العملة", list(COINS), format_func=lambda s: f"{s} · {COINS[s][0]}")
interval = c2.selectbox("إطار الشمعة", ["1m", "5m", "15m", "1h", "4h", "1d"], index=1)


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
    invested = sum(p["qty"] * prices[s] for s, p in acc["positions"].items())
    equity = acc["cash"] + invested
    acc["equity"] = (acc["equity"] + [[time.time(), equity]])[-500:]

    m1, m2, m3 = st.columns(3)
    m1.metric("قيمة المحفظة", f"${equity:,.2f}", f"{(equity / START - 1) * 100:+.2f}%")
    m2.metric("الرصيد المتاح", f"${acc['cash']:,.2f}")
    change = (price / chart.close.iloc[0] - 1) * 100
    m3.metric(f"سعر {symbol}", fmt(price), f"{change:+.2f}% خلال الرسم")
    st.caption("🟢 أسعار Binance العامة" if live else "🟠 تعذر الاتصال: الأسعار وهمية (محاكاة)")

    trade, market, wallet, stats, learn = st.tabs(["📈 تداول", "🌍 السوق", "💼 محفظتي", "📊 إحصائيات", "🎓 تعلّم"])

    with trade:
        shown = st.multiselect("المؤشرات", ["MA20", "MA50", "Bollinger"], default=["MA20", "MA50"])
        fig = make_subplots(rows=3, cols=1, shared_xaxes=True, row_heights=[0.62, 0.18, 0.2], vertical_spacing=0.03)
        fig.add_trace(go.Candlestick(x=chart.time, open=chart.open, high=chart.high, low=chart.low,
                                     close=chart.close, name=symbol), row=1, col=1)
        for n in (20, 50):
            if f"MA{n}" in shown:
                fig.add_trace(go.Scatter(x=chart.time, y=chart.close.rolling(n).mean(), name=f"MA{n}",
                                         line={"width": 1}), row=1, col=1)
        if "Bollinger" in shown:
            mid, dev = chart.close.rolling(20).mean(), chart.close.rolling(20).std()
            for band in (mid + 2 * dev, mid - 2 * dev):
                fig.add_trace(go.Scatter(x=chart.time, y=band, name="BB", showlegend=False,
                                         line={"width": 1, "dash": "dot", "color": "gray"}), row=1, col=1)
        colors = ["#26a69a" if c >= o else "#ef5350" for o, c in zip(chart.open, chart.close)]
        fig.add_trace(go.Bar(x=chart.time, y=chart.volume, marker_color=colors, name="الحجم"), row=2, col=1)
        fig.add_trace(go.Scatter(x=chart.time, y=rsi(chart.close), name="RSI", line={"color": "#ab47bc"}),
                      row=3, col=1)
        for level in (30, 70):
            fig.add_hline(y=level, line_dash="dot", line_color="gray", row=3, col=1)
        fig.update_layout(height=520, template="plotly_dark", xaxis_rangeslider_visible=False, showlegend=False,
                          margin={"l": 0, "r": 0, "t": 10, "b": 0}, uirevision=symbol + interval, dragmode="pan")
        st.plotly_chart(fig, key="chart", config={"displayModeBar": False})

        with st.form("order"):
            kind = st.radio("نوع الأمر", ["فوري", "محدد (شراء عند سعر أقل)"], horizontal=True)
            usd = st.number_input("المبلغ ($)", min_value=10.0, value=100.0, step=50.0)
            limit = st.number_input("السعر المحدد (للأمر المحدد)", min_value=0.0, format="%.4f")
            a, b, c = st.columns(3)
            stop_pct = a.number_input("وقف خسارة %", 0.0, 90.0, 0.0)
            take_pct = b.number_input("جني ربح %", 0.0, 500.0, 0.0)
            trail = c.number_input("وقف متحرك %", 0.0, 90.0, 0.0)
            if st.form_submit_button("🟢 شراء", type="primary", width="stretch"):
                limited = kind.startswith("محدد")
                entry = limit if limited else price
                if entry <= 0:
                    st.error("اكتب السعر المحدد")
                else:
                    stop = entry * (1 - stop_pct / 100) if stop_pct else 0.0
                    take = entry * (1 + take_pct / 100) if take_pct else 0.0
                    if limited:
                        acc["orders"].append({"symbol": symbol, "usd": usd, "limit": limit,
                                              "stop": stop, "take": take, "trail": trail})
                        st.success("تم تسجيل الأمر")
                    else:
                        error = buy(acc, symbol, price, usd, stop, take, trail)
                        st.error(error) if error else st.success("تم الشراء")

    with market:
        try:
            overview = live_overview()
            rows = [{"العملة": s, "السعر": p, "24 ساعة %": ch} for s, (p, ch) in overview.items()]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        except (requests.RequestException, ValueError, KeyError, TypeError):
            st.info("جدول السوق يظهر عند توفر الاتصال بالأسعار الحقيقية.")

    with wallet:
        if not acc["positions"]:
            st.info("لا تملك أي عملة بعد. ابدأ من تبويب التداول.")
        for s, p in list(acc["positions"].items()):
            value = p["qty"] * prices.get(s, 0)
            pnl = value - p["cost"]
            with st.container(border=True):
                st.write(f"**{s}** · {p['qty']:.6f} · ${value:,.2f} · {'🟢' if pnl >= 0 else '🔴'} ${pnl:+,.2f}")
                for col, part in zip(st.columns(3), (25, 50, 100)):
                    if col.button(f"بيع {part}%", key=f"sell_{s}_{part}", width="stretch"):
                        sell(acc, s, prices[s], part / 100)
                        st.rerun(scope="fragment")
        for i, o in enumerate(acc["orders"]):
            row, btn = st.columns([3, 1])
            row.write(f"⏳ {o['symbol']} بمبلغ ${o['usd']:,.0f} عند {fmt(o['limit'])}")
            if btn.button("إلغاء", key=f"cancel_{i}"):
                acc["orders"].pop(i)
                st.rerun(scope="fragment")
        if acc["positions"]:
            pie = go.Figure(go.Pie(labels=["نقد", *acc["positions"]], hole=0.55,
                                   values=[acc["cash"], *(p["qty"] * prices.get(s, 0)
                                                          for s, p in acc["positions"].items())]))
            pie.update_layout(height=300, template="plotly_dark", margin={"l": 0, "r": 0, "t": 10, "b": 0})
            st.plotly_chart(pie, key="pie")

    with stats:
        closed = [h["الربح"] for h in acc["history"] if h["الربح"] is not None]
        a, b, c = st.columns(3)
        a.metric("الربح المحقق", f"${sum(closed):+,.2f}")
        b.metric("صفقات مغلقة", len(closed))
        c.metric("نسبة الرابحة", f"{sum(x > 0 for x in closed) / len(closed):.0%}" if closed else "—")
        line = go.Figure(go.Scatter(x=pd.to_datetime([t for t, _ in acc["equity"]], unit="s"),
                                    y=[v for _, v in acc["equity"]], fill="tozeroy"))
        low = min(v for _, v in acc["equity"])
        high = max(v for _, v in acc["equity"])
        line.update_layout(height=260, template="plotly_dark", margin={"l": 0, "r": 0, "t": 10, "b": 0},
                           yaxis_range=[low - 10, high + 10])
        st.plotly_chart(line, key="equity")
        if acc["history"]:
            history = pd.DataFrame(acc["history"])
            st.dataframe(history, hide_index=True, width="stretch")
            st.download_button("تنزيل السجل CSV", history.to_csv(index=False).encode("utf-8-sig"), "history.csv")

    with learn:
        st.markdown("""
- **الشمعة:** تعرض سعر الافتتاح والإغلاق وأعلى وأدنى سعر في فترتها.
- **MA:** متوسط السعر لآخر 20 أو 50 شمعة، يوضح الاتجاه.
- **RSI:** فوق 70 يعني صعوداً قوياً مؤخراً، وتحت 30 هبوطاً قوياً. ليس إشارة مضمونة.
- **وقف الخسارة:** يبيع تلقائياً إذا نزل السعر بالنسبة التي تحددها.
- **الوقف المتحرك:** يرتفع مع السعر ويبيع إذا تراجع من قمته.

الأوامر تنفذ فقط والصفحة مفتوحة. هذه المنصة ليست نصيحة مالية.
""")


platform()

with st.expander("⚙️ الحساب: حفظ واسترجاع وتصفير"):
    st.caption("تحديث الصفحة يصفّر الحساب. نزّل نسخة لتسترجعها لاحقاً.")
    st.download_button("💾 تنزيل حسابي", json.dumps(st.session_state.acc, ensure_ascii=False), "account.json")
    upload = st.file_uploader("استرجاع حساب", type="json")
    if upload and st.button("استرجاع"):
        try:
            loaded = json.loads(upload.getvalue())
            assert set(fresh()) <= set(loaded) and isinstance(loaded["cash"], (int, float))
            st.session_state.acc = loaded
            st.rerun()
        except (ValueError, AssertionError, TypeError):
            st.error("الملف غير صالح")
    if st.button("تصفير الحساب التجريبي"):
        st.session_state.acc = fresh()
        st.rerun()
