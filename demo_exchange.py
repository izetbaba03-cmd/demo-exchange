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
TFS = ["1m", "5m", "15m", "1h", "4h", "1d"]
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
    """يرجع (البيانات، هل هي حقيقية)."""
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
    total, out = 0.0, []
    for p, q in levels:
        total += q
        out.append((p, q, total))
    return out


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


def depth(symbol, price, live):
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

if "acc" not in st.session_state:
    st.session_state.acc = fresh()

st.markdown('<b style="font-size:1.25rem">◆ سوق التجربة</b> <span class="tag">حساب تجريبي · رصيد وهمي</span>',
            unsafe_allow_html=True)

head = st.columns([1, 4])
symbol = head[0].selectbox("الزوج", list(COINS), format_func=lambda s: f"{s}/USDT", label_visibility="collapsed")

st.session_state.setdefault("interval", "5m")
tf_cols = head[1].columns(len(TFS))
for i, tf in enumerate(TFS):
    if tf_cols[i].button(tf, key=f"tf_{tf}",
                         type="primary" if tf == st.session_state.interval else "secondary"):
        st.session_state.interval = tf
        st.rerun()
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
                                     increasing_line_color="#2ebd85", decreasing_line_color="#f6465d"), row=1, col=1)
        for n, line in ((20, "#f0a6ca"), (50, "#6c9cff")):
            fig.add_trace(go.Scatter(x=view.time, y=chart.close.rolling(n).mean().tail(80), name=f"MA{n}",
                                     line={"width": 1, "color": line}), row=1, col=1)
        colors = ["#2ebd85" if c >= o else "#f6465d" for o, c in zip(view.open, view.close)]
        fig.add_trace(go.Bar(x=view.time, y=view.volume, marker_color=colors), row=2, col=1)
        fig.add_trace(go.Scatter(x=view.time, y=rsi(chart.close).tail(80), line={"color": "#b388ff"}), row=3, col=1)
        fig.update_layout(height=470, paper_bgcolor="#131722", plot_bgcolor="#131722", font_color="#848e9c",
                          xaxis_rangeslider_visible=False, showlegend=False, dragmode="pan",
                          margin={"l": 0, "r": 0, "t": 8, "b": 0}, uirevision=symbol + interval)
        fig.update_xaxes(gridcolor="#1f2533")
        fig.update_yaxes(gridcolor="#1f2533", side="right")
        st.plotly_chart(fig, key="chart", config={"displayModeBar": False})

    with book_col:
        levels = depth(symbol, price, live)
        if levels:
            st.markdown(book_html(*levels, price), unsafe_allow_html=True)
        else:
            st.info("دفتر الأوامر غير متاح الآن")
        try:
            recent = live_trades(symbol) if live else [
                (price * random.uniform(0.999, 1.001), random.uniform(0.01, 1), random.random() < 0.5) for _ in range(12)]
            st.markdown(trades_html(recent), unsafe_allow_html=True)
        except (requests.RequestException, ValueError, KeyError):
            st.caption("الصفقات الأخيرة غير متاحة الآن")

    with order_col, st.container(border=True):
        buy_tab, sell_tab = st.tabs(["شراء", "بيع"])
        with buy_tab:
            kind = st.radio("نوع الأمر", ["سوق", "محدد"], horizontal=True, label_visibility="collapsed")
            st.caption(f"المتاح: ${acc['cash']:,.2f}")
            usd = st.number_input("المبلغ (USDT)", min_value=10.0, value=100.0, step=50.0)
            limit = 0.0
            if kind == "محدد":
                limit = st.number_input("السعر المحدد", min_value=0.0, value=round(price * 0.99, 4), format="%.4f",
                                        key="limit_" + symbol)
            with st.expander("وقف الخسارة وجني الربح"):
                stop_pct = st.number_input("وقف خسارة %", 0.0, 90.0, 0.0)
                take_pct = st.number_input("جني ربح %", 0.0, 500.0, 0.0)
                trail = st.number_input("وقف متحرك %", 0.0, 90.0, 0.0)
            if st.button(f"شراء {symbol}", key="buybtn", width="stretch"):
                entry = limit if kind == "محدد" else price
                if entry <= 0:
                    st.error("اكتب السعر المحدد")
                else:
                    stop = entry * (1 - stop_pct / 100) if stop_pct else 0.0
                    take = entry * (1 + take_pct / 100) if take_pct else 0.0
                    if kind == "محدد":
                        acc["orders"].append({"symbol": symbol, "usd": usd, "limit": limit,
                                              "stop": stop, "take": take, "trail": trail})
                        st.success("تم تسجيل الأمر")
                    else:
                        error = buy(acc, symbol, price, usd, stop, take, trail)
                        st.error(error) if error else st.success("تم الشراء")
        with sell_tab:
            held = acc["positions"].get(symbol)
            st.caption(f"تملك: {held['qty'] if held else 0:.6f} {symbol}")
            for part in (25, 50, 100):
                if st.button(f"بيع {part}% بسعر السوق", key=f"sell_{symbol}_{part}", width="stretch",
                             disabled=not held):
                    sell(acc, symbol, price, part / 100)
                    st.rerun(scope="fragment")

    positions, orders, history_tab, stats = st.tabs(
        [f"المراكز ({len(acc['positions'])})", f"الأوامر ({len(acc['orders'])})", "السجل", "الإحصائيات"])
    with positions:
        if acc["positions"]:
            st.dataframe(pd.DataFrame([
                {"العملة": s, "الكمية": round(p["qty"], 6), "القيمة": round(p["qty"] * prices[s], 2),
                 "الربح": round(p["qty"] * prices[s] - p["cost"], 2)}
                for s, p in acc["positions"].items()]), hide_index=True, width="stretch")
        else:
            st.caption("لا توجد مراكز مفتوحة")
    with orders:
        if not acc["orders"]:
            st.caption("لا توجد أوامر معلقة")
        for i, o in enumerate(acc["orders"]):
            row, btn = st.columns([3, 1])
            row.write(f"⏳ {o['symbol']} بمبلغ ${o['usd']:,.0f} عند {fmt(o['limit'])}")
            if btn.button("إلغاء", key=f"cancel_{i}"):
                acc["orders"].pop(i)
                st.rerun(scope="fragment")
    with history_tab:
        if acc["history"]:
            history = pd.DataFrame(acc["history"])
            st.dataframe(history, hide_index=True, width="stretch")
            st.download_button("تنزيل CSV", history.to_csv(index=False).encode("utf-8-sig"), "history.csv")
        else:
            st.caption("لا توجد عمليات بعد")
    with stats:
        closed = [h["الربح"] for h in acc["history"] if h["الربح"] is not None]
        a, b, c = st.columns(3)
        a.metric("الربح المحقق", f"${sum(closed):+,.2f}")
        b.metric("صفقات مغلقة", len(closed))
        c.metric("نسبة الرابحة", f"{sum(x > 0 for x in closed) / len(closed):.0%}" if closed else "—")
    st.caption("منصة تعليمية، ليست منصة تداول حقيقية ولا نصيحة مالية.")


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
