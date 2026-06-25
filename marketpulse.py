import os
import time
import json
import subprocess
import concurrent.futures
from datetime import datetime
from flask import Flask, jsonify, render_template, request
import yfinance as yf
import requests
from bs4 import BeautifulSoup

app = Flask(__name__)

_cache = {}
_cache_ts = {}
CACHE_TTL = 3600  # 1 time

def cache_get(key, ttl=None):
    effective_ttl = ttl if ttl is not None else CACHE_TTL
    if key in _cache and time.time() - _cache_ts.get(key, 0) < effective_ttl:
        return _cache[key]
    return None

def cache_set(key, value):
    _cache[key] = value
    _cache_ts[key] = time.time()

SYMBOLS = {
    "us": {
        "S&P 500":     "^GSPC",
        "Nasdaq 100":  "^IXIC",
        "Dow Jones":   "^DJI",
        "Russell 2000":"^RUT",
        "VIX":         "^VIX",
    },
    "eu": {
        "Euro Stoxx 50": "^STOXX50E",
        "DAX":           "^GDAXI",
        "FTSE 100":      "^FTSE",
        "CAC 40":        "^FCHI",
    },
    "asia": {
        "Nikkei 225":  "^N225",
        "Hang Seng":   "^HSI",
        "Shanghai":    "000001.SS",
        "KOSPI":       "^KS11",
    },
    "commodities": {
        "Guld":        "GC=F",
        "Sølv":        "SI=F",
        "WTI Råolie":  "CL=F",
        "Brent":       "BZ=F",
        "Naturgas":    "NG=F",
        "Kobber":      "HG=F",
    },
    "forex": {
        "EUR/USD":  "EURUSD=X",
        "GBP/USD":  "GBPUSD=X",
        "USD/JPY":  "USDJPY=X",
        "USD/CHF":  "USDCHF=X",
        "AUD/USD":  "AUDUSD=X",
        "DXY":      "DX-Y.NYB",
    },
    "bonds": {
        "US 2Y":  "^IRX",
        "US 10Y": "^TNX",
        "US 30Y": "^TYX",
    },
    "futures": {
        "S&P 500 Future":  "ES=F",
        "Nasdaq Future":   "NQ=F",
        "Dow Future":      "YM=F",
        "Russell Future":  "RTY=F",
    },
    "indicators": {
        "Halvledere (SMH)":        "SMH",
        "High Yield (HYG)":        "HYG",
        "Lange Obligationer (TLT)":"TLT",
        "Skibstrafik (BDRY)":      "BDRY",
        "Guld ETF (GLD)":          "GLD",
        "TIPS Inflation (TIP)":    "TIP",
    },
    "sectors": {
        "Teknologi":        "XLK",
        "Energi":           "XLE",
        "Finans":           "XLF",
        "Sundhed":          "XLV",
        "Industri":         "XLI",
        "Forbrug (vækst)":  "XLY",
        "Forbrug (defensiv)":"XLP",
        "Forsyning":        "XLU",
        "Ejendomme":        "XLRE",
        "Materialer":       "XLB",
        "Kommunikation":    "XLC",
    },
}


def fetch_ticker(ticker: str):
    try:
        t = yf.Ticker(ticker)
        df = t.history(period="5d")
        if df.empty or len(df) < 2:
            return None
        df = df.dropna(subset=["Close"])
        if len(df) < 2:
            return None
        cur  = float(df["Close"].iloc[-1])
        prev = float(df["Close"].iloc[-2])
        wk   = float(df["Close"].iloc[0])
        chg  = cur - prev
        pct  = (chg / prev) * 100
        wpct = ((cur - wk) / wk) * 100
        return {
            "price":      round(cur, 4),
            "change":     round(chg, 4),
            "change_pct": round(pct, 2),
            "week_pct":   round(wpct, 2),
            "direction":  "up" if chg > 0 else ("down" if chg < 0 else "flat"),
            "history":    [round(float(x), 4) for x in df["Close"].tail(5).tolist()],
            "ticker":     ticker,
        }
    except Exception as e:
        print(f"  ✗ {ticker}: {e}")
        return None


def fetch_all_markets() -> dict:
    cached = cache_get("markets")
    if cached:
        return cached

    items = []
    for cat, syms in SYMBOLS.items():
        for name, ticker in syms.items():
            items.append((cat, name, ticker))

    result = {cat: {} for cat in SYMBOLS}

    def _fetch(item):
        cat, name, ticker = item
        return cat, name, fetch_ticker(ticker)

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        for cat, name, data in ex.map(_fetch, items):
            if data:
                result[cat][name] = data

    cache_set("markets", result)
    return result


def fetch_crypto() -> dict:
    cached = cache_get("crypto")
    if cached:
        return cached
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/coins/markets",
            params={
                "vs_currency": "usd",
                "order": "market_cap_desc",
                "per_page": 12,
                "page": 1,
                "sparkline": False,
                "price_change_percentage": "24h,7d",
            },
            timeout=15,
        )
        result = {}
        for c in r.json():
            result[c["symbol"].upper()] = {
                "name":       c["name"],
                "price":      c["current_price"],
                "change_pct": round(c.get("price_change_percentage_24h") or 0, 2),
                "week_pct":   round(c.get("price_change_percentage_7d_in_currency") or 0, 2),
                "market_cap": c["market_cap"],
                "volume":     c["total_volume"],
                "direction":  "up" if (c.get("price_change_percentage_24h") or 0) > 0 else "down",
                "image":      c["image"],
                "rank":       c["market_cap_rank"],
            }
        cache_set("crypto", result)
        return result
    except Exception as e:
        print(f"Crypto error: {e}")
        return {}


def fetch_fear_greed() -> dict:
    cached = cache_get("fg")
    if cached:
        return cached
    try:
        data = requests.get("https://api.alternative.me/fng/?limit=2", timeout=10).json()["data"]
        result = {
            "today":     {"value": int(data[0]["value"]), "label": data[0]["value_classification"]},
            "yesterday": {"value": int(data[1]["value"]), "label": data[1]["value_classification"]} if len(data) > 1 else None,
        }
        cache_set("fg", result)
        return result
    except:
        return {"today": {"value": 50, "label": "Neutral"}, "yesterday": None}


def fetch_gold_detail():
    """Detailed gold data: MAs, RSI, 3-month history"""
    cached = cache_get("gold_detail")
    if cached:
        return cached
    try:
        t  = yf.Ticker("GC=F")
        df = t.history(period="3mo")
        if df.empty or len(df) < 10:
            return {}
        df   = df.dropna(subset=["Close"])
        cl   = df["Close"]
        cur  = float(cl.iloc[-1])
        prev = float(cl.iloc[-2])
        wk   = float(cl.iloc[-5]) if len(cl) >= 5 else float(cl.iloc[0])
        mo   = float(cl.iloc[-20]) if len(cl) >= 20 else float(cl.iloc[0])
        ma20 = float(cl.rolling(20).mean().iloc[-1])
        ma50 = float(cl.rolling(min(50,len(cl))).mean().iloc[-1])
        # RSI-14
        d    = cl.diff()
        gain = d.where(d > 0, 0).rolling(14).mean()
        loss = (-d.where(d < 0, 0)).rolling(14).mean()
        rsi  = float(100 - 100/(1 + gain.iloc[-1]/loss.iloc[-1])) if loss.iloc[-1] else 50
        # 52-week
        df1y = t.history(period="1y")
        ath  = float(df1y["Close"].max()) if not df1y.empty else cur
        result = {
            "price": round(cur,2), "change_pct": round((cur/prev-1)*100,2),
            "week_pct": round((cur/wk-1)*100,2), "month_pct": round((cur/mo-1)*100,2),
            "ma20": round(ma20,2), "ma50": round(ma50,2),
            "rsi": round(rsi,1), "ath_52w": round(ath,2),
            "from_ath": round((cur/ath-1)*100,1),
            "above_ma20": cur > ma20, "above_ma50": cur > ma50,
        }
        cache_set("gold_detail", result)
        return result
    except Exception as e:
        print(f"Gold detail error: {e}")
        return {}


def generate_gold_analysis(markets, gold_detail, calendar):
    """Full gold intelligence: drivers ranked by impact + projections"""
    def mget(cat, name):
        return (markets.get(cat,{}).get(name) or {})

    drivers   = []
    bull_sc   = 0
    bear_sc   = 0

    def add_driver(d, sc):
        nonlocal bull_sc, bear_sc
        drivers.append(d)
        if sc > 0: bull_sc += sc
        elif sc < 0: bear_sc += abs(sc)

    # ── 1. US 10Y renter (viktigst) ───────────────────────────
    t10 = mget("bonds","US 10Y")
    if t10:
        v = t10.get("price",0) or 0
        wp = t10.get("week_pct",0) or 0
        if   wp < -3: sig,imp,sc="green","▲▲"  , 2; txt="Renter falder kraftigt — stærkt bullish for guld. Realt afkast på obligationer kollapser."
        elif wp < -1: sig,imp,sc="green","▲"   , 1; txt="Renter falder let — positivt for guld."
        elif wp >  3: sig,imp,sc="red"  ,"▼▼"  ,-2; txt="Renter stiger kraftigt — guld under pres. Obligationer konkurrerer."
        elif wp >  1: sig,imp,sc="yellow","▼"  ,-1; txt="Renter stiger — moderat negativt for guld."
        else:         sig,imp,sc="neutral","→" , 0; txt="Renter stabile — neutral effekt på guld."
        add_driver({"rank":1,"name":"US 10Y Rente","sub":"Den vigtigste enkeltfaktor for guld","val":f"{v:.2f}%","chg":wp,"sig":sig,"imp":imp,"txt":txt,"icon":"📋","why":"Guld giver intet afkast. Når obligationsrenter stiger, foretrækker institutioner obligationer. Faldende renter = guld vinder."}, sc)

    # ── 2. Dollar (DXY) ───────────────────────────────────────
    dxy = mget("forex","DXY")
    if dxy:
        v = dxy.get("price",0) or 0
        wp = dxy.get("week_pct",0) or 0
        if   wp >  1.5: sig,imp,sc="red",   "▼▼",-2; txt="Dollar styrkes markant — direkte pres på guld. Guld handles i USD."
        elif wp >  0.5: sig,imp,sc="yellow","▼" ,-1; txt="Dollar let stærkere — moderat negativt."
        elif wp < -1.5: sig,imp,sc="green", "▲▲", 2; txt="Dollar svækkes kraftigt — løfter guld. Svag dollar = billigere guld i andre valutaer = mere efterspørgsel."
        elif wp < -0.5: sig,imp,sc="green", "▲" , 1; txt="Dollar svækkes let — positivt for guld."
        else:           sig,imp,sc="neutral","→", 0; txt="Dollar stabil — neutral effekt."
        add_driver({"rank":2,"name":"Dollar (DXY)","sub":"Invers korrelation ~-0.8","val":f"{v:.2f}","chg":wp,"sig":sig,"imp":imp,"txt":txt,"icon":"💵","why":"Guld og dollar bevæger sig typisk modsat. 80% af verdens guld-handler er i USD — svag dollar øger efterspørgsel fra resten af verden."}, sc)

    # ── 3. Real renter (TIPS proxy) ───────────────────────────
    tip = mget("indicators","TIPS Inflation (TIP)")
    t10_price = t10.get("price",0) if t10 else 0
    if tip:
        wp = tip.get("week_pct",0) or 0
        # TIP stiger = inflation expectations stiger = bullish guld
        if   wp >  1: sig,imp,sc="green", "▲▲", 2; txt=f"Inflationsforventninger stiger ({wp:.1f}%) — guld som inflationshedge efterspørges."
        elif wp >  0: sig,imp,sc="green", "▲" , 1; txt="Inflationsforventninger let stigende — svagt positivt."
        elif wp < -1: sig,imp,sc="red",   "▼▼",-2; txt="Inflationsforventninger falder — reducerer guldens inflationshedge-efterspørgsel."
        else:         sig,imp,sc="neutral","→", 0; txt="Inflationsforventninger stabile."
        add_driver({"rank":3,"name":"Realrenter / Inflation","sub":"TIPS ETF — inflationsforventninger","val":f"${tip.get('price',0):.2f}","chg":wp,"sig":sig,"imp":imp,"txt":txt,"icon":"📊","why":"Guld er den ultimative inflationshedge. Stiger inflationsforventningerne, køber institutioner guld for at beskytte købekraft."}, sc)

    # ── 4. Markedsfrygt (VIX) ────────────────────────────────
    vix = mget("us","VIX")
    if vix:
        v = vix.get("price",20) or 20
        wp = vix.get("week_pct",0) or 0
        if   v > 28: sig,imp,sc="green", "▲▲", 2; txt=f"VIX meget høj ({v:.1f}) — panik-køb af guld som safe haven. Institutions hedger kraftigt."
        elif v > 22: sig,imp,sc="green", "▲" , 1; txt=f"VIX forhøjet ({v:.1f}) — øget safe haven efterspørgsel."
        elif v < 14: sig,imp,sc="red",   "▼" ,-1; txt=f"VIX meget lav ({v:.1f}) — ingen frygt, ingen safe haven efterspørgsel til guld."
        else:        sig,imp,sc="neutral","→", 0; txt=f"VIX normal ({v:.1f}) — moderat safe haven efterspørgsel."
        add_driver({"rank":4,"name":"Markedsfrygt (VIX)","sub":"Safe haven efterspørgsel","val":f"{v:.1f}","chg":wp,"sig":sig,"imp":imp,"txt":txt,"icon":"⚡","why":"I kriser og panik er guld det første investorer køber. VIX over 25 er historisk forbundet med store guldstigninger."}, sc)

    # ── 5. GLD ETF flows ─────────────────────────────────────
    gld = mget("indicators","Guld ETF (GLD)")
    if gld:
        wp = gld.get("week_pct",0) or 0
        if   wp >  2: sig,imp,sc="green", "▲▲", 2; txt=f"GLD ETF op {wp:.1f}% — institutioner køber guld aktivt. Stærkt inflow signal."
        elif wp >  0.5: sig,imp,sc="green","▲", 1; txt="GLD ETF stiger — institutioner øger guld-eksponering."
        elif wp < -2: sig,imp,sc="red",   "▼▼",-2; txt=f"GLD ETF ned {abs(wp):.1f}% — institutioner sælger guld. Outflow signal."
        elif wp < -0.5: sig,imp,sc="yellow","▼",-1; txt="GLD ETF falder — let reduktion af institutionel guld."
        else:           sig,imp,sc="neutral","→",0; txt="GLD stabil — ingen klar institutionel aktivitet."
        add_driver({"rank":5,"name":"Guld ETF (GLD)","sub":"Institutionel efterspørgsel","val":f"${gld.get('price',0):.2f}","chg":wp,"sig":sig,"imp":imp,"txt":txt,"icon":"🏦","why":"GLD er verdens største guld ETF med over $60 mia. Stigninger afspejler direkte institutionelle ind-og udstrømninger fra guld."}, sc)

    # ── 6. Olie / inflation proxy ─────────────────────────────
    oil = mget("commodities","WTI Råolie")
    if oil:
        wp = oil.get("week_pct",0) or 0
        v  = oil.get("price",0) or 0
        if   wp >  4: sig,imp,sc="green", "▲" , 1; txt=f"Olie stiger kraftigt ({wp:.1f}%) — inflationspres øger guld som hedge."
        elif wp < -4: sig,imp,sc="red",   "▼" ,-1; txt=f"Olie falder kraftigt ({wp:.1f}%) — deflationært, reducerer inflations-efterspørgsel."
        else:         sig,imp,sc="neutral","→", 0; txt="Olie stabil — moderat inflationseffekt."
        add_driver({"rank":6,"name":"Råolie (WTI)","sub":"Inflationshedge proxy","val":f"${v:.1f}","chg":wp,"sig":sig,"imp":imp,"txt":txt,"icon":"🛢️","why":"Olie er den primære inflationsdrivende råvare. Stiger olien, stiger inflation, og guld følger typisk med."}, sc)

    # ── 7. Kobber vs Guld ratio ───────────────────────────────
    copper = mget("commodities","Kobber")
    gold   = mget("commodities","Guld")
    if copper and gold:
        diff = round((copper.get("week_pct",0) or 0)-(gold.get("week_pct",0) or 0),2)
        if   diff < -3: sig,imp,sc="green", "▲▲", 2; txt="Guld outperformer kobber kraftigt — recession-frygt driver safe haven efterspørgsel."
        elif diff < -1: sig,imp,sc="green", "▲" , 1; txt="Guld outperformer kobber — forsigtig rotation mod sikkerhed."
        elif diff >  3: sig,imp,sc="red",   "▼▼",-2; txt="Kobber outperformer guld markant — risk-on, investorer tror på vækst ikke frygt."
        elif diff >  1: sig,imp,sc="yellow","▼" ,-1; txt="Kobber outperformer let — markedet favoriserer vækst over sikkerhed."
        else:           sig,imp,sc="neutral","→", 0; txt="Ingen klar rotation mellem kobber og guld."
        add_driver({"rank":7,"name":"Kobber vs. Guld","sub":"Vækst vs. safe haven rotation","val":f"{diff:+.1f}% rel.","chg":diff,"sig":sig,"imp":imp,"txt":txt,"icon":"⚖️","why":"Kobber = industriel vækst. Guld = frygt. Outperformer guld kobber, er det recession-frygt. Omvendt er det optimisme."}, sc)

    # ── Teknisk analyse ───────────────────────────────────────
    rsi      = gold_detail.get("rsi",50) or 50
    a_ma20   = gold_detail.get("above_ma20",True)
    a_ma50   = gold_detail.get("above_ma50",True)
    ma20     = gold_detail.get("ma20",0)
    ma50     = gold_detail.get("ma50",0)
    mo_pct   = gold_detail.get("month_pct",0) or 0
    from_ath = gold_detail.get("from_ath",0) or 0

    if rsi > 75:   tech_sig="overkøbt";  tech_note=f"RSI {rsi:.0f} — teknisk overkøbt. Øget risiko for kortsigtede korrektioner."
    elif rsi < 30: tech_sig="oversolgt"; tech_note=f"RSI {rsi:.0f} — teknisk oversolgt. Potentiale for rebound."; bull_sc+=1
    else:          tech_sig="neutral";   tech_note=f"RSI {rsi:.0f} — neutral zone, intet ekstremt signal."

    if a_ma20 and a_ma50: ma_note="Over både MA20 og MA50 — strukturel optrend intakt. Sælgerne er ikke i kontrol."; bull_sc+=1
    elif not a_ma20:       ma_note="Under MA20 — kortsigtet momentum er bearish."; bear_sc+=1
    else:                  ma_note="Over MA50 men under MA20 — kortsigtede sælgere aktive, men strukturen holder."

    # ── Projection ────────────────────────────────────────────
    net = bull_sc - bear_sc
    t10_day  = (mget("bonds","US 10Y") or {}).get("change_pct",0) or 0
    dxy_day  = (mget("forex","DXY")    or {}).get("change_pct",0) or 0
    day_sc   = 0
    day_fac  = []
    if t10_day < -0.5: day_sc+=1; day_fac.append("10Y renter falder i dag")
    if t10_day >  0.5: day_sc-=1; day_fac.append("10Y renter stiger i dag")
    if dxy_day < -0.3: day_sc+=1; day_fac.append("Dollar svækkes i dag")
    if dxy_day >  0.3: day_sc-=1; day_fac.append("Dollar styrkes i dag")
    if rsi > 72:       day_sc-=1; day_fac.append("Teknisk overkøbt (RSI)")

    day_dir  = "up" if day_sc>0 else "down" if day_sc<0 else "flat"
    day_lbl  = "Opad ▲" if day_sc>0 else "Nedad ▼" if day_sc<0 else "Sideværts →"
    day_conf = "Moderat" if abs(day_sc)>=2 else "Lav"

    if   net>=3:  wk_dir,wk_lbl,wk_conf,wk_txt="up",  "Opad ▲▲",  "Høj",    "Flertallet af guld-driverne er bullish. Forvent positiv uge."
    elif net>=1:  wk_dir,wk_lbl,wk_conf,wk_txt="up",  "Let opad ▲","Moderat","Flere bullish end bearish faktorer. Svagt positivt bias."
    elif net<=-3: wk_dir,wk_lbl,wk_conf,wk_txt="down","Nedad ▼▼",  "Høj",    "Flertallet af faktorer er negative for guld denne uge."
    elif net<=-1: wk_dir,wk_lbl,wk_conf,wk_txt="down","Let nedad ▼","Moderat","Svagt bearish bias. Undgå at tilføje eksponering."
    else:         wk_dir,wk_lbl,wk_conf,wk_txt="flat","Neutral →", "Lav",    "Balancerede signaler. Guld kan gå begge veje."

    if a_ma50 and net>=0: mo_dir,mo_lbl,mo_conf,mo_txt="up",  "Positiv trend ▲","Moderat","Strukturel optrend intakt. Makro understøtter guld."
    elif not a_ma50:      mo_dir,mo_lbl,mo_conf,mo_txt="down","Under pres ▼",   "Moderat","Under MA50 — forsigtig på månedsbasis."
    else:                 mo_dir,mo_lbl,mo_conf,mo_txt="flat","Konsolidering →","Lav",    "Guld konsoliderer. Afvent klarere retning."

    # ── Relevante events ──────────────────────────────────────
    kws = ["fed","fomc","cpi","inflation","rate","gdp","nfp","non-farm","pce","powell","jobs","employment"]
    gold_events = [e for e in (calendar or [])
                   if e.get("impact")=="High" and e.get("country")=="USD"
                   and any(k in e.get("title","").lower() for k in kws)][:6]

    return {
        "drivers":   drivers,
        "technical": {"rsi":rsi,"rsi_sig":tech_sig,"rsi_note":tech_note,"ma_note":ma_note,
                      "ma20":ma20,"ma50":ma50,"above_ma20":a_ma20,"above_ma50":a_ma50,"from_ath":from_ath},
        "projection":{"day": {"dir":day_dir,"label":day_lbl,"conf":day_conf,"factors":day_fac},
                      "week":{"dir":wk_dir,"label":wk_lbl,"conf":wk_conf,"text":wk_txt},
                      "month":{"dir":mo_dir,"label":mo_lbl,"conf":mo_conf,"text":mo_txt}},
        "events":    gold_events,
        "bull_sc":   bull_sc, "bear_sc": bear_sc, "net": net,
    }


def fetch_gold_intraday():
    """1h intraday candles + bid/ask + futures curve for the 4h forecast strip"""
    cached = cache_get("gold_intraday")
    if cached:
        return cached
    try:
        import pandas as pd

        # ── 1h candles (last 2 days) ─────────────────────────
        df = yf.download("GC=F", period="2d", interval="1h", progress=False)
        if df.empty:
            return {}
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Close"])

        cur = float(df["Close"].iloc[-1])

        # Last 7 hourly candles for the strip chart
        recent = df.tail(7)
        candles = []
        for idx, row in recent.iterrows():
            o = float(row["Open"])
            h = float(row["High"])
            l = float(row["Low"])
            c = float(row["Close"])
            v = float(row.get("Volume", 0) or 0)
            ts = idx.strftime("%H:%M") if hasattr(idx, "strftime") else str(idx)
            candles.append({"time": ts, "open": round(o,2), "high": round(h,2),
                            "low": round(l,2), "close": round(c,2),
                            "volume": int(v), "dir": "up" if c >= o else "down"})

        # ── VWAP (today's session, up to 10 bars) ────────────
        vwap = None
        try:
            sess = df.tail(10)
            if "Volume" in sess.columns and float(sess["Volume"].sum()) > 0:
                tp = (sess["High"] + sess["Low"] + sess["Close"]) / 3
                vwap = float((tp * sess["Volume"]).sum() / sess["Volume"].sum())
        except Exception:
            pass

        # ── Price change over last 1/2/4h ────────────────────
        def pct_since(n):
            if len(df) > n:
                return round((cur / float(df["Close"].iloc[-n-1]) - 1) * 100, 3)
            return None

        # ── Volume trend (recent 2h vs prior 2h) ─────────────
        vols = [c["volume"] for c in candles if c["volume"] > 0]
        if len(vols) >= 4:
            recent_vol = sum(vols[-2:])
            prior_vol  = sum(vols[-4:-2])
            if prior_vol > 0:
                vol_ratio = round(recent_vol / prior_vol, 2)
                vol_trend = "increasing" if vol_ratio > 1.15 else "decreasing" if vol_ratio < 0.85 else "stable"
            else:
                vol_ratio, vol_trend = 1.0, "stable"
        else:
            vol_ratio, vol_trend = 1.0, "stable"

        # ── Momentum: last 3 candle dirs ─────────────────────
        dirs = [c["dir"] for c in candles[-4:]]
        up_c = dirs.count("up")
        momentum = "bullish" if up_c >= 3 else "bearish" if up_c <= 1 else "mixed"

        # ── Bid/Ask from ticker info ──────────────────────────
        bid = ask = spread = spread_pct = None
        try:
            info = yf.Ticker("GC=F").info
            b = info.get("bid") or 0
            a = info.get("ask") or 0
            if b > 100 and a > 100:
                bid, ask = round(float(b), 2), round(float(a), 2)
                spread = round(ask - bid, 2)
                spread_pct = round(spread / bid * 100, 3)
        except Exception:
            pass

        # ── Intraday DXY trend (last 3 bars) ─────────────────
        dxy_dir = "flat"
        try:
            ddf = yf.download("DX-Y.NYB", period="1d", interval="1h", progress=False)
            if isinstance(ddf.columns, pd.MultiIndex):
                ddf.columns = ddf.columns.get_level_values(0)
            if len(ddf) >= 3:
                d_now  = float(ddf["Close"].iloc[-1])
                d_prev = float(ddf["Close"].iloc[-3])
                d_chg  = d_now - d_prev
                dxy_dir = "up" if d_chg > 0.05 else "down" if d_chg < -0.05 else "flat"
        except Exception:
            pass

        # ── Futures curve (spot vs 2 deferred contracts) ──────
        curve = {}
        for sym, lbl in [("GC=F","Front"), ("GCQ25.CMX","Aug 25"), ("GCZ25.CMX","Dec 25")]:
            try:
                fi = yf.Ticker(sym).fast_info
                p = getattr(fi, "last_price", None) or getattr(fi, "previous_close", None)
                if p and float(p) > 100:
                    curve[lbl] = round(float(p), 2)
            except Exception:
                pass
        if len(curve) >= 2:
            vals = list(curve.values())
            if vals[-1] > vals[0]:
                curve["shape"] = "contango"
                curve["shape_note"] = "Contango — futures handles til præmie. Normalt marked, ingen akut panik."
            else:
                curve["shape"] = "backwardation"
                curve["shape_note"] = "Backwardation — spot handles over futures. Stærk umiddelbar efterspørgsel."
        else:
            curve["shape"] = "unknown"
            curve["shape_note"] = "Futuresdata ikke tilgængeligt."

        result = {
            "candles":     candles,
            "current":     round(cur, 2),
            "vwap":        round(vwap, 2) if vwap else None,
            "above_vwap":  (cur > vwap) if vwap else None,
            "bid":         bid, "ask": ask,
            "spread":      spread, "spread_pct": spread_pct,
            "vol_trend":   vol_trend, "vol_ratio": vol_ratio,
            "momentum":    momentum,
            "dxy_intraday":dxy_dir,
            "pct_1h":      pct_since(1),
            "pct_2h":      pct_since(2),
            "pct_4h":      pct_since(4),
            "futures_curve": curve,
        }
        cache_set("gold_intraday", result)
        return result
    except Exception as e:
        print(f"Gold intraday error: {e}")
        return {}


def fetch_gold_session_analysis():
    """
    45 dages historik på 1h-candles → session-afkast per dag
    (Asien / London / USA) → kryds-korrelationer + betingede sandsynligheder.
    """
    cached = cache_get("gold_sessions")
    if cached:
        return cached
    try:
        import pandas as pd
        from datetime import datetime, timezone, timedelta

        df = yf.download("GC=F", period="60d", interval="1h", progress=False)
        if df.empty or len(df) < 80:
            return {}
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df.dropna(subset=["Close"])
        df.index = pd.to_datetime(df.index, utc=True)

        # ── Session definitions (UTC hour) ───────────────────
        # Asia   : 01–07  (Shanghai 09–15, Tokyo 00–06 UTC)
        # London : 07–13  (LSE 08–14 BST = 07–13 UTC)
        # US     : 13–20  (COMEX 08–15 ET = 13–20 UTC)
        def hour_to_sess(h):
            if  1 <= h <  7: return "asia"
            if  7 <= h < 13: return "london"
            if 13 <= h < 20: return "us"
            return None

        df["sess"] = df.index.hour.map(hour_to_sess)
        df["day"]  = df.index.date

        # ── Daily session returns ────────────────────────────
        daily = {}          # {date_str: {sess: ret_pct}}
        for date, grp in df.groupby("day"):
            day_dict = {}
            for sess in ["asia", "london", "us"]:
                s = grp[grp["sess"] == sess].sort_index()
                if len(s) >= 2:
                    o = float(s["Close"].iloc[0])
                    c = float(s["Close"].iloc[-1])
                    if o > 0:
                        day_dict[sess] = round((c/o - 1)*100, 4)
            if len(day_dict) >= 2:
                daily[str(date)] = day_dict

        # ── Build aligned lists ──────────────────────────────
        triples = []  # (asia, london, us) where all three exist
        pairs_al = [] # (asia, london)
        pairs_lu = [] # (london, us)
        for d in sorted(daily):
            s = daily[d]
            if "asia" in s and "london" in s:
                pairs_al.append((s["asia"], s["london"]))
            if "london" in s and "us" in s:
                pairs_lu.append((s["london"], s["us"]))
            if all(k in s for k in ["asia","london","us"]):
                triples.append((s["asia"], s["london"], s["us"]))

        # ── Pearson correlation ──────────────────────────────
        def pearson(xs, ys):
            n = len(xs)
            if n < 5: return None
            ma = sum(xs)/n; mb = sum(ys)/n
            num = sum((x-ma)*(y-mb) for x,y in zip(xs,ys))
            den = (sum((x-ma)**2 for x in xs) * sum((y-mb)**2 for y in ys)) ** .5
            return round(num/den, 3) if den > 0 else None

        al_c = pearson([a for a,_ in pairs_al], [b for _,b in pairs_al])
        lu_c = pearson([a for a,_ in pairs_lu], [b for _,b in pairs_lu])
        au_c = pearson([a for a,_,u in triples],[u for _,_,u in triples]) if triples else None

        # ── Follow-through probability ───────────────────────
        def follow_pct(pairs, thr=0.05):
            """% of days lead and follow move in same direction (both > thr)"""
            counts = {"same":0,"opp":0}
            for a, b in pairs:
                if abs(a) > thr:
                    if (a>0)==(b>0): counts["same"] += 1
                    else:            counts["opp"]  += 1
            total = counts["same"]+counts["opp"]
            return round(counts["same"]/total*100, 1) if total >= 5 else None

        al_follow = follow_pct(pairs_al)
        lu_follow = follow_pct(pairs_lu)

        # ── Average per session ──────────────────────────────
        def avg(lst): return round(sum(lst)/len(lst),4) if lst else None

        all_a = [s["asia"]   for s in daily.values() if "asia"   in s]
        all_l = [s["london"] for s in daily.values() if "london" in s]
        all_u = [s["us"]     for s in daily.values() if "us"     in s]

        # ── Conditional signal: given TODAY's sessions, predict next ──
        now_utc = datetime.now(timezone.utc)
        cur_h   = now_utc.hour
        cur_sess = hour_to_sess(cur_h) or "after_hours"
        today   = str(now_utc.date())
        yest    = str((now_utc - timedelta(days=1)).date())

        today_sess = daily.get(today, {})
        yest_sess  = daily.get(yest,  {})

        # Conditional prediction for the NEXT session
        cond = None
        next_sess_name = None

        if cur_sess == "us":
            # predict nothing (last session of day)
            next_sess_name = "Intet — US er seneste session i dag"
        elif cur_sess == "london" and "asia" in today_sess:
            # predict US based on Asia+London-so-far
            a_today = today_sess["asia"]
            direction = "up" if a_today > 0 else "down"
            relevant  = [(l,u) for (a,l,u) in triples if (a>0)==(a_today>0)]
            next_sess_name = "US session"
            if len(relevant) >= 5:
                avg_u   = avg([u for _,u in relevant])
                pos_pct = round(sum(1 for _,u in relevant if u>0)/len(relevant)*100, 1)
                cond = {
                    "next":    "us",
                    "basis":   f"Asien var {'+' if a_today>0 else ''}{a_today:.2f}% i dag",
                    "sample":  len(relevant),
                    "pos_pct": pos_pct,
                    "avg_ret": avg_u,
                    "signal":  "bullish" if pos_pct >= 60 else "bearish" if pos_pct <= 40 else "neutral",
                    "txt": f"Ud fra {len(relevant)} historiske dage hvor Asien gik {direction}: "
                           f"US fulgte op {pos_pct}% af gange med gennemsnitlig afkast {avg_u:+.3f}%"
                }
        elif cur_sess == "asia":
            # predict London based on Asia-so-far (if Asia session almost done: h>=5)
            if cur_h >= 4 and "asia" in today_sess:
                a_today = today_sess["asia"]
                direction = "up" if a_today > 0 else "down"
                relevant  = [(a,l) for a,l in pairs_al if (a>0)==(a_today>0)]
                next_sess_name = "London session"
                if len(relevant) >= 5:
                    avg_l   = avg([l for _,l in relevant])
                    pos_pct = round(sum(1 for _,l in relevant if l>0)/len(relevant)*100, 1)
                    cond = {
                        "next":    "london",
                        "basis":   f"Asien {'+' if a_today>0 else ''}{a_today:.2f}% i dag",
                        "sample":  len(relevant),
                        "pos_pct": pos_pct,
                        "avg_ret": avg_l,
                        "signal":  "bullish" if pos_pct >= 60 else "bearish" if pos_pct <= 40 else "neutral",
                        "txt": f"Ud fra {len(relevant)} historiske dage hvor Asien gik {direction}: "
                               f"London fulgte op {pos_pct}% af gange med gennemsnitlig afkast {avg_l:+.3f}%"
                    }
            elif cur_h < 4:
                # Very early Asia — look at yesterday's US to predict today's Asia
                if "us" in yest_sess:
                    u_yest = yest_sess["us"]
                    direction = "up" if u_yest > 0 else "down"
                    relevant  = [(u,a) for (a2,l2,u) in triples
                                       for (a,l,_) in [(a2,l2,u)]
                                       if False]  # too complex, skip
                next_sess_name = "Asien åbner snart"

        # ── All cross-session pairs (same-day + next-day) ────────
        sorted_dates = sorted(daily.keys())
        us_asia_nd    = []   # US(day N)     → Asia(day N+1)
        us_london_nd  = []   # US(day N)     → London(day N+1)
        us_us_nd      = []   # US(day N)     → US(day N+1)   ← momentum/reversal
        london_asia_nd= []   # London(day N) → Asia(day N+1)
        london_london_nd=[]  # London(day N) → London(day N+1)
        asia_us_same  = [(a, u) for a, l, u in triples]  # Asia → US same day
        for i in range(len(sorted_dates) - 1):
            d1 = daily[sorted_dates[i]]
            d2 = daily[sorted_dates[i+1]]
            if "us"     in d1 and "asia"   in d2: us_asia_nd.append((d1["us"],     d2["asia"]))
            if "us"     in d1 and "london" in d2: us_london_nd.append((d1["us"],   d2["london"]))
            if "us"     in d1 and "us"     in d2: us_us_nd.append((d1["us"],       d2["us"]))
            if "london" in d1 and "asia"   in d2: london_asia_nd.append((d1["london"],d2["asia"]))
            if "london" in d1 and "london" in d2: london_london_nd.append((d1["london"],d2["london"]))

        ua_corr  = pearson([a for a,_ in us_asia_nd],   [b for _,b in us_asia_nd])
        ul_corr  = pearson([a for a,_ in us_london_nd], [b for _,b in us_london_nd])
        ua_follow = follow_pct(us_asia_nd)
        ul_follow = follow_pct(us_london_nd)

        # ── Generic conditional forecast helper ───────────────
        SESS_NAME = {"asia":"Asien","london":"London","us":"USA"}
        SESS_FLAG = {"asia":"🌏","london":"🇬🇧","us":"🇺🇸"}
        SESS_RANGE= {"asia":"01-07 UTC","london":"07-13 UTC","us":"13-20 UTC"}
        SESS_ORDER= ["asia","london","us"]
        SESS_START= {"asia":1,"london":7,"us":13}

        def cond_forecast(pred_ret, pairs, from_lbl, to_lbl, thr=0.05):
            if pred_ret is None or not pairs: return None
            rel = [(p,f) for p,f in pairs if abs(p)>thr and (p>0)==(pred_ret>0)]
            if len(rel) < 5: return None
            fs  = [f for _,f in rel]
            pos = round(sum(1 for f in fs if f>0)/len(fs)*100, 1)
            ar  = round(sum(fs)/len(fs), 3)
            sig = "up" if pos>=57 else "down" if pos<=43 else "neutral"
            dir_lbl = "op" if pred_ret>0 else "ned"
            return {"signal":sig, "pos_pct":pos, "avg_ret":ar, "sample":len(rel),
                    "basis":f"{from_lbl} {pred_ret:+.2f}% → {to_lbl} op {pos:.0f}% af gange historisk ({len(rel)} dage), gns {ar:+.3f}%"}

        # ── Build next_sessions: the 2 upcoming sessions right now ─
        cur_idx = SESS_ORDER.index(cur_sess) if cur_sess in SESS_ORDER else None
        next_sessions = []

        # Determine which session just completed (best predictor)
        def last_completed_ret():
            # Walk back from cur_sess to find the most recent finished session
            if cur_sess in SESS_ORDER:
                for step in [1,2]:
                    prev = SESS_ORDER[(SESS_ORDER.index(cur_sess)-step) % 3]
                    ret = today_sess.get(prev) or yest_sess.get(prev)
                    if ret is not None:
                        return prev, ret
            # after_hours: last was US
            return "us", today_sess.get("us") or yest_sess.get("us")

        prev_sess, prev_ret = last_completed_ret()

        if cur_idx is not None or cur_sess == "after_hours":
            base_idx = cur_idx if cur_idx is not None else 2  # after_hours → treat as after US
            for step in range(1, 3):
                ns_idx  = (base_idx + step) % 3
                ns      = SESS_ORDER[ns_idx]
                ns_start= SESS_START[ns]
                is_today= ns_start > cur_h if cur_sess != "after_hours" else False
                day_lbl = "I dag" if is_today else "I morgen"

                # Pick the right historical pairs based on predictor→target
                fc = None
                if   prev_sess=="us"     and ns=="asia":   fc = cond_forecast(prev_ret, us_asia_nd,    "US",     "Asien næste dag")
                elif prev_sess=="us"     and ns=="london": fc = cond_forecast(prev_ret, us_london_nd,  "US",     "London næste dag")
                elif prev_sess=="us"     and ns=="us":     fc = cond_forecast(prev_ret, us_us_nd,       "US",     "US næste dag")
                elif prev_sess=="london" and ns=="us":     fc = cond_forecast(prev_ret, pairs_lu,       "London", "US")
                elif prev_sess=="london" and ns=="london": fc = cond_forecast(prev_ret, london_london_nd,"London","London næste dag")
                elif prev_sess=="london" and ns=="asia":   fc = cond_forecast(prev_ret, london_asia_nd, "London", "Asien næste dag")
                elif prev_sess=="asia"   and ns=="london": fc = cond_forecast(prev_ret, pairs_al,       "Asien",  "London")
                elif prev_sess=="asia"   and ns=="us":     fc = cond_forecast(prev_ret, asia_us_same,   "Asien",  "USA")

                next_sessions.append({
                    "session":   ns,
                    "day_label": day_lbl,
                    "time_utc":  SESS_RANGE[ns],
                    "flag":      SESS_FLAG[ns],
                    "name":      SESS_NAME[ns],
                    **(fc or {"signal":"neutral","pos_pct":None,"avg_ret":None,"sample":0,
                               "basis":"Ikke nok historiske data til en sikker prognose."})
                })

        # Keep backward-compat 'tomorrow' alias
        tmrw = {s["session"]: s for s in next_sessions}

        # ── Last 5 days session chain for display ─────────────
        recent_chain = []
        for d in sorted(daily.keys())[-5:]:
            s = daily[d]
            recent_chain.append({
                "date":   d,
                "asia":   s.get("asia"),
                "london": s.get("london"),
                "us":     s.get("us"),
            })

        result = {
            "sample_days":    len(triples),
            "current_sess":   cur_sess,
            "next_sess":      next_sess_name,
            "today":          today_sess,
            "yesterday":      yest_sess,
            "recent_chain":   recent_chain,
            "correlations":   {"asia_london": al_c, "london_us": lu_c, "asia_us": au_c,
                               "us_asia_nextday": ua_corr, "us_london_nextday": ul_corr},
            "follow_pct":     {"asia_leads_london": al_follow, "london_leads_us": lu_follow,
                               "us_leads_asia_next": ua_follow, "us_leads_london_next": ul_follow},
            "avg_returns":    {"asia": avg(all_a), "london": avg(all_l), "us": avg(all_u)},
            "next_sessions":  next_sessions,
            "tomorrow":       tmrw,
            "conditional":    cond,
        }
        cache_set("gold_sessions", result)
        return result

    except Exception as e:
        print(f"Gold session analysis error: {e}")
        return {}


def generate_gold_4h_forecast(intraday, sessions=None):
    """Score-based 4h outlook from intraday signals + session chain patterns"""
    if not intraday:
        return {}
    score = 0
    signals = []

    # 1. Momentum
    mom = intraday.get("momentum","mixed")
    if   mom == "bullish": score += 2; signals.append({"icon":"🕯️","sig":"green", "txt":"Timemomentumet er bullish — flest grønne stearinlys de seneste timer."})
    elif mom == "bearish": score -= 2; signals.append({"icon":"🕯️","sig":"red",   "txt":"Timemomentumet er bearish — overvægt af røde timer."})
    else:                               signals.append({"icon":"🕯️","sig":"yellow","txt":"Blandet timemomentum — ingen klar retning på 1h-candles."})

    # 2. VWAP position
    av = intraday.get("above_vwap")
    if av is True:  score += 1; signals.append({"icon":"📊","sig":"green", "txt":"Pris over VWAP — købers side af markedet er aktiv."})
    elif av is False:score -= 1; signals.append({"icon":"📊","sig":"red",  "txt":"Pris under VWAP — sælgerne kontrollerer session-gennemsnittet."})

    # 3. Volume
    vt = intraday.get("vol_trend","stable")
    vr = intraday.get("vol_ratio",1.0) or 1.0
    if   vt == "increasing": score += 1; signals.append({"icon":"📦","sig":"green", "txt":f"Volumen stigende ({vr:.0%} vs. tidligere) — bevægelsen er understøttet."})
    elif vt == "decreasing": score -= 1; signals.append({"icon":"📦","sig":"yellow","txt":f"Volumen faldende ({vr:.0%} vs. tidligere) — momentum kan aftage."})
    else:                                 signals.append({"icon":"📦","sig":"neutral","txt":"Volumen stabil — normal handel, ingen spike."})

    # 4. Dollar intradag
    dxy = intraday.get("dxy_intraday","flat")
    if   dxy == "down": score += 1; signals.append({"icon":"💵","sig":"green", "txt":"Dollar svækkes intradag — positivt for guld i de næste timer."})
    elif dxy == "up":   score -= 1; signals.append({"icon":"💵","sig":"red",   "txt":"Dollar styrkes intradag — modvind for guld de næste timer."})
    else:                             signals.append({"icon":"💵","sig":"neutral","txt":"Dollar flad intradag — neutral valutaeffekt."})

    # 5. Futures curve
    shape = intraday.get("futures_curve",{}).get("shape","unknown")
    if   shape == "backwardation": score += 1; signals.append({"icon":"📈","sig":"green", "txt":"Backwardation i futures — spot-efterspørgsel overstiger fremtidig. Bullish kortsigtet."})
    elif shape == "contango":                   signals.append({"icon":"📈","sig":"neutral","txt":"Contango i futures — normalt marked, intet presignalement fra futures-kurven."})

    # 6. Bid/ask spread
    sp_pct = intraday.get("spread_pct")
    if sp_pct is not None:
        if   sp_pct < 0.01: signals.append({"icon":"📋","sig":"green", "txt":f"Spredet er meget smalt ({sp_pct:.3f}%) — høj likviditet, market makers sikre."})
        elif sp_pct > 0.05: score -= 1; signals.append({"icon":"📋","sig":"red",   "txt":f"Spredet er bredt ({sp_pct:.3f}%) — reduceret likviditet, usikkerhed i markedet."})
        else:                            signals.append({"icon":"📋","sig":"neutral","txt":f"Normalt spread ({sp_pct:.3f}%) — god markedslikviditet."})

    # 7. Session chain conditional signal
    if sessions:
        cond = sessions.get("conditional")
        if cond and cond.get("signal") and cond.get("sample",0) >= 5:
            sig  = cond["signal"]
            pct  = cond["pos_pct"]
            nxt  = cond.get("next","")
            base = cond.get("basis","")
            smp  = cond["sample"]
            avg  = cond["avg_ret"]
            if   sig == "bullish":
                score += 2
                signals.append({"icon":"🌏","sig":"green",
                    "txt":f"Session-mønster: {base} → {nxt} fulgte op {pct:.0f}% af gange historisk ({smp} dage). Forventet afkast: {avg:+.3f}%"})
            elif sig == "bearish":
                score -= 2
                signals.append({"icon":"🌏","sig":"red",
                    "txt":f"Session-mønster: {base} → {nxt} faldt {100-pct:.0f}% af gange historisk ({smp} dage). Forventet afkast: {avg:+.3f}%"})
            else:
                signals.append({"icon":"🌏","sig":"neutral",
                    "txt":f"Session-mønster: {base} → {nxt} 50/50 historisk ({smp} dage, {pct:.0f}% op). Intet klart bias."})

        # Today's completed sessions as extra context
        today = sessions.get("today",{})
        cur   = sessions.get("current_sess","")
        if cur == "us" and "asia" in today and "london" in today:
            a_r = today["asia"]; l_r = today["london"]
            if a_r > 0.1 and l_r > 0.1:
                score += 1
                signals.append({"icon":"🔗","sig":"green",
                    "txt":f"Kæde: Asien +{a_r:.2f}% → London +{l_r:.2f}% i dag. Begge sessions bullish — understøtter fortsat opside."})
            elif a_r < -0.1 and l_r < -0.1:
                score -= 1
                signals.append({"icon":"🔗","sig":"red",
                    "txt":f"Kæde: Asien {a_r:.2f}% → London {l_r:.2f}% i dag. Begge sessions negative — øger pres mod US."})
        elif cur == "london" and "asia" in today:
            a_r = today["asia"]
            fl  = sessions.get("follow_pct",{}).get("asia_leads_london")
            if a_r > 0.1 and fl and fl >= 60:
                score += 1
                signals.append({"icon":"🔗","sig":"green",
                    "txt":f"Asien var op {a_r:.2f}% i dag. Historisk følger London op {fl:.0f}% af gange efter en positiv Asia-session."})
            elif a_r < -0.1 and fl and fl >= 60:
                score -= 1
                signals.append({"icon":"🔗","sig":"red",
                    "txt":f"Asien var ned {a_r:.2f}% i dag. Historisk følger London ned {fl:.0f}% af gange efter en negativ Asia-session."})

    # Verdict
    if   score >= 3:  dir_lbl="Opad næste 4t ▲▲";  dir="up";   conf="Høj";    summary="Flertallet af korttids-signaler peger opad. Momentum, volumen og/eller dollar understøtter et ryk opad."
    elif score >= 1:  dir_lbl="Let opad næste 4t ▲"; dir="up";   conf="Moderat";summary="Svagt bullish bias de næste 4 timer. Ingen stor bevægelse forventet, men retningen er positiv."
    elif score <= -3: dir_lbl="Nedad næste 4t ▼▼";  dir="down"; conf="Høj";    summary="Flertallet af korttids-signaler peger nedad. Forvent pres i de næste timers handel."
    elif score <= -1: dir_lbl="Let nedad næste 4t ▼";dir="down"; conf="Moderat";summary="Svagt bearish bias. Sælgerne har let overtag intradag."
    else:             dir_lbl="Sideværts næste 4t →";dir="flat"; conf="Lav";    summary="Balancerede intradag-signaler. Guld handler sandsynligvis i et snævert interval."

    return {
        "score": score, "dir": dir, "dir_lbl": dir_lbl,
        "conf": conf, "summary": summary,
        "signals": signals,
    }


def fetch_economic_calendar():
    cached = cache_get("calendar")
    if cached:
        return cached
    try:
        r = requests.get(
            "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
            timeout=10, headers={"User-Agent": "Mozilla/5.0"}
        )
        events = r.json()
        filtered = [e for e in events if
                    e.get("impact") in ("High", "Medium") and
                    e.get("country") in ("USD", "EUR", "GBP", "JPY", "CNY")]
        filtered.sort(key=lambda x: x.get("date", ""))
        cache_set("calendar", filtered)
        return filtered
    except Exception as e:
        print(f"Calendar error: {e}")
        return []


def fetch_btc_dominance():
    cached = cache_get("btc_dom")
    if cached:
        return cached
    try:
        r = requests.get("https://api.coingecko.com/api/v3/global", timeout=10)
        d = r.json()["data"]
        result = {
            "btc":        round(d["market_cap_percentage"].get("btc", 0), 1),
            "eth":        round(d["market_cap_percentage"].get("eth", 0), 1),
            "total_mcap": d["total_market_cap"].get("usd", 0),
            "change_24h": round(d.get("market_cap_change_percentage_24h_usd", 0), 2),
        }
        cache_set("btc_dom", result)
        return result
    except Exception as e:
        print(f"BTC dominance error: {e}")
        return {}


def _calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    deltas = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    gains  = [d if d > 0 else 0 for d in deltas]
    losses = [-d if d < 0 else 0 for d in deltas]
    avg_g  = sum(gains[-period:]) / period
    avg_l  = sum(losses[-period:]) / period
    if avg_l == 0:
        return 100.0
    return round(100 - (100 / (1 + avg_g / avg_l)), 1)


def fetch_crypto_intraday():
    """1H candles for BTC og ETH inkl. RSI, volumen og 24H trend (15 min cache)."""
    cached = cache_get("crypto_intraday", ttl=900)
    if cached:
        return cached
    result = {}
    for symbol, yticker in [("BTC", "BTC-USD"), ("ETH", "ETH-USD")]:
        try:
            t  = yf.Ticker(yticker)
            df = t.history(period="5d", interval="1h")
            if df.empty or len(df) < 10:
                continue
            df     = df.dropna(subset=["Close"])
            closes  = [float(x) for x in df["Close"].tolist()]
            opens   = [float(x) for x in df["Open"].tolist()]
            volumes = [float(x) for x in df["Volume"].tolist()]
            cur     = closes[-1]

            pct_4h  = round((cur / closes[-5]  - 1) * 100, 3) if len(closes) >= 5  else None
            pct_1h  = round((cur / closes[-2]  - 1) * 100, 3) if len(closes) >= 2  else None
            pct_24h = round((cur / closes[-25] - 1) * 100, 3) if len(closes) >= 25 else None

            # 1H momentum (sidste 4 candles)
            dirs     = ["up" if closes[i] >= opens[i] else "down" for i in range(-4, 0)]
            up_count = dirs.count("up")
            momentum = "bullish" if up_count >= 3 else "bearish" if up_count <= 1 else "mixed"

            # RSI (14-periods)
            rsi = _calc_rsi(closes, period=14)

            # Volumen trend: sidst 4H vs gennemsnit af de foregaaende 20H
            vol_recent = sum(volumes[-4:]) / 4 if len(volumes) >= 4 else None
            vol_avg    = sum(volumes[-24:-4]) / 20 if len(volumes) >= 24 else None
            if vol_recent and vol_avg and vol_avg > 0:
                vol_ratio = round(vol_recent / vol_avg, 2)
                vol_trend = "high" if vol_ratio > 1.3 else "low" if vol_ratio < 0.7 else "normal"
            else:
                vol_ratio, vol_trend = None, "normal"

            result[symbol] = {
                "cur":       round(cur, 2),
                "pct_4h":   pct_4h,
                "pct_1h":   pct_1h,
                "pct_24h":  pct_24h,
                "momentum": momentum,
                "rsi":      rsi,
                "vol_trend": vol_trend,
                "vol_ratio": vol_ratio,
            }
        except Exception as e:
            print(f"Crypto intraday {symbol} error: {e}")
    if result:
        cache_set("crypto_intraday", result)
    return result


def generate_crypto_4h_direction(crypto_intraday, fg, btc_dom):
    """
    Score-baseret 4H retning for BTC og ETH.
    Returns: {"BTC": {"dir": "up"/"down"/"neutral", "score": N, "pct_4h": x, "signals": [...]},
              "ETH": {...}}
    """
    fg_val     = (fg.get("today") or {}).get("value", 50) or 50
    dom_change = btc_dom.get("change_24h", 0) or 0

    result = {}
    btc_data = crypto_intraday.get("BTC", {})
    eth_data = crypto_intraday.get("ETH", {})

    for symbol in ["BTC", "ETH"]:
        data = btc_data if symbol == "BTC" else eth_data
        if not data:
            result[symbol] = {"dir": "neutral", "score": 0, "pct_4h": None, "signals": []}
            continue

        score    = 0
        signals  = []
        pct_4h   = data.get("pct_4h")
        pct_24h  = data.get("pct_24h")
        momentum = data.get("momentum", "mixed")
        rsi      = data.get("rsi")
        vol_trend = data.get("vol_trend", "normal")
        vol_ratio = data.get("vol_ratio")

        # 1. 4H prisaendring (vigtigst)
        if pct_4h is not None:
            if   pct_4h >  1.5: score += 3; signals.append({"sig": "green",   "txt": f"4H op {pct_4h:+.2f}% - staerk optrend"})
            elif pct_4h >  0.3: score += 1; signals.append({"sig": "green",   "txt": f"4H op {pct_4h:+.2f}% - svag optrend"})
            elif pct_4h < -1.5: score -= 3; signals.append({"sig": "red",     "txt": f"4H ned {pct_4h:.2f}% - staerk nedtrend"})
            elif pct_4h < -0.3: score -= 1; signals.append({"sig": "red",     "txt": f"4H ned {pct_4h:.2f}% - svag nedtrend"})
            else:                            signals.append({"sig": "neutral",  "txt": f"4H flad ({pct_4h:+.2f}%) - ingen klar retning"})

        # 2. 1H timemomentum
        if   momentum == "bullish": score += 1; signals.append({"sig": "green", "txt": "1H momentum bullish - overvaeegt groenne candles"})
        elif momentum == "bearish": score -= 1; signals.append({"sig": "red",   "txt": "1H momentum bearish - overvaeegt roede candles"})

        # 3. RSI
        if rsi is not None:
            if   rsi < 30: score += 1; signals.append({"sig": "green", "txt": f"RSI {rsi} - oversolgt, potentiel optur"})
            elif rsi > 70: score -= 1; signals.append({"sig": "red",   "txt": f"RSI {rsi} - overkoebt, potentiel nedtur"})
            else:                      signals.append({"sig": "neutral", "txt": f"RSI {rsi} - neutral zone"})

        # 4. Volumen bekraefter retning
        if vol_trend != "normal" and pct_4h is not None:
            vol_lbl = f"vol {vol_ratio:.1f}x" if vol_ratio else "hoejtvolumen"
            if vol_trend == "high":
                if pct_4h > 0.3:   score += 1; signals.append({"sig": "green", "txt": f"Stigende volumen ({vol_lbl}) bekraefter optrend"})
                elif pct_4h < -0.3: score -= 1; signals.append({"sig": "red",   "txt": f"Stigende volumen ({vol_lbl}) bekraefter nedtrend"})
            elif vol_trend == "low" and abs(pct_4h or 0) > 0.3:
                signals.append({"sig": "neutral", "txt": f"Svag volumen ({vol_lbl}) - bevaegelse ikke bekraeftet"})

        # 5. 24H trend bekraeftelses-signal
        if pct_24h is not None:
            if   pct_24h >  2.0: score += 1; signals.append({"sig": "green", "txt": f"24H trend op {pct_24h:+.2f}% - bredere optrend"})
            elif pct_24h < -2.0: score -= 1; signals.append({"sig": "red",   "txt": f"24H trend ned {pct_24h:.2f}% - bredere nedtrend"})

        # 6. Fear & Greed (kun contrarian naar pris er flad - ikke naar trend allerede er klar)
        if pct_4h is not None and abs(pct_4h) < 0.5:
            if   fg_val < 20: score += 1; signals.append({"sig": "green", "txt": f"Ekstrem frygt ({fg_val}) + flad pris - contrarian-buy"})
            elif fg_val > 80: score -= 1; signals.append({"sig": "red",   "txt": f"Ekstrem graadighed ({fg_val}) + flad pris - contrarian-sell"})
        elif fg_val < 20 or fg_val > 80:
            signals.append({"sig": "neutral", "txt": f"F&G {fg_val} - ignoreret (stærk trend dominerer)"})

        # 7. BTC dominans (for ETH: invers)
        if symbol == "BTC":
            if   dom_change >  0.5: score += 1; signals.append({"sig": "green", "txt": f"BTC dominans stiger ({dom_change:+.2f}%) - kapital ind i BTC"})
            elif dom_change < -0.5: score -= 1; signals.append({"sig": "red",   "txt": f"BTC dominans falder ({dom_change:.2f}%) - kapital ud af BTC"})
        else:
            if   dom_change < -0.5: score += 1; signals.append({"sig": "green", "txt": f"BTC dominans falder ({dom_change:.2f}%) - altcoins (ETH) styrkes relativt"})
            elif dom_change >  0.5: score -= 1; signals.append({"sig": "red",   "txt": f"BTC dominans stiger ({dom_change:+.2f}%) - kapital fra ETH til BTC"})

        # 8. ETH vs BTC relativ styrke
        if symbol == "ETH" and btc_data.get("pct_4h") is not None and pct_4h is not None:
            rel = round(pct_4h - btc_data["pct_4h"], 2)
            if   rel >  0.5: score += 1; signals.append({"sig": "green", "txt": f"ETH outperformer BTC med {rel:+.2f}% over 4H"})
            elif rel < -0.5: score -= 1; signals.append({"sig": "red",   "txt": f"ETH underperformer BTC med {rel:.2f}% over 4H"})

        # Afgoerelse
        if   score >= 2:  direction = "up"
        elif score <= -2: direction = "down"
        else:             direction = "neutral"

        result[symbol] = {
            "dir":     direction,
            "score":   score,
            "pct_4h":  pct_4h,
            "pct_24h": pct_24h,
            "rsi":     rsi,
            "vol_trend": vol_trend,
            "signals": signals,
        }

    return result


def fetch_insider_trades():
    cached = cache_get("insider")
    if cached:
        return cached
    try:
        url = (
            "http://openinsider.com/screener?s=&o=&pl=5&ph=&ll=&lh=&fd=7&fdr=&td=0"
            "&tdr=&fdlv=&fdlh=&ddt=1&ddl=&ddh=&xs=1&vl=500&vh=&ocl=&och="
            "&sic1=-1&sicl=100&sich=9999&grp=0&nfl=&nfh=&nil=&nih=&nol=&noh="
            "&v2l=&v2h=&oc2l=&oc2h=&sortcol=0&cnt=20&page=1"
        )
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        soup = BeautifulSoup(r.text, "html.parser")
        trades = []
        table = soup.find("table", {"class": "tinytable"})
        if table:
            for row in table.find_all("tr")[1:21]:
                cols = row.find_all("td")
                if len(cols) >= 12:
                    ttype = cols[8].text.strip()
                    trades.append({
                        "date":    cols[1].text.strip(),
                        "ticker":  cols[3].text.strip(),
                        "company": cols[4].text.strip()[:35],
                        "insider": cols[5].text.strip()[:25],
                        "title":   cols[6].text.strip()[:20],
                        "type":    ttype,
                        "price":   cols[9].text.strip(),
                        "qty":     cols[10].text.strip(),
                        "value":   cols[11].text.strip(),
                        "is_buy":  "P" in ttype or "Buy" in ttype,
                    })
        cache_set("insider", trades)
        return trades
    except Exception as e:
        print(f"Insider error: {e}")
        return []


def generate_analysis(markets: dict, crypto: dict, fg: dict) -> dict:
    signals = []
    buy_assets = []
    sell_assets = []

    def mget(cat, name):
        return markets.get(cat, {}).get(name, {})

    vix_val = (mget("us", "VIX") or {}).get("price", 20) or 20
    if vix_val > 30:
        signals.append({"icon": "⚠️", "text": f"VIX meget høj ({vix_val:.1f}) — markedet priser høj risiko ind", "type": "bearish"})
    elif vix_val > 20:
        signals.append({"icon": "📊", "text": f"VIX forhøjet ({vix_val:.1f}) — usikkerhed er til stede", "type": "neutral"})
    else:
        signals.append({"icon": "✅", "text": f"VIX lav ({vix_val:.1f}) — institutioner hedger ikke, roligt marked", "type": "bullish"})

    sp = mget("us", "S&P 500")
    if sp:
        wpct = sp.get("week_pct", 0)
        if wpct > 2:
            signals.append({"icon": "📈", "text": f"S&P 500 stærk uge (+{wpct:.1f}%) — momentum er bullish", "type": "bullish"})
            buy_assets.append("S&P 500 (SPY/VOO)")
        elif wpct < -2:
            signals.append({"icon": "📉", "text": f"S&P 500 svag uge ({wpct:.1f}%) — sælgere har kontrollen", "type": "bearish"})
            sell_assets.append("Aktieeksponering (reducer)")

    gold = mget("commodities", "Guld")
    if gold:
        wpct = gold.get("week_pct", 0)
        if wpct > 1.5:
            signals.append({"icon": "🥇", "text": f"Guld op +{wpct:.1f}% — institutioner søger safe haven, risk-off", "type": "risk-off"})
            buy_assets.append("Guld (GLD/IAU)")
        elif wpct < -1.5:
            signals.append({"icon": "🥇", "text": f"Guld svagt ({wpct:.1f}%) — risk-on dominerer, kapital ud af safe haven", "type": "bullish"})

    oil = mget("commodities", "WTI Råolie")
    if oil:
        wpct = oil.get("week_pct", 0)
        if wpct > 3:
            signals.append({"icon": "🛢️", "text": f"Olie +{wpct:.1f}% — energisektoren attraktiv, overvej XLE/OXY", "type": "bullish"})
            buy_assets.append("Energi ETF (XLE)")
        elif wpct < -3:
            signals.append({"icon": "🛢️", "text": f"Olie svagt ({wpct:.1f}%) — deflationært pres, reducer energi", "type": "bearish"})

    dxy = mget("forex", "DXY")
    if dxy:
        wpct = dxy.get("week_pct", 0)
        if wpct > 1:
            signals.append({"icon": "💵", "text": f"Dollar styrkes (+{wpct:.1f}%) — pres på EM, råvarer og guld", "type": "mixed"})
        elif wpct < -1:
            signals.append({"icon": "💵", "text": f"Dollar svækkes ({wpct:.1f}%) — guld & råvarer begunstiget", "type": "bullish"})
            buy_assets.append("Råvarer/Guld (svag dollar)")

    t10 = mget("bonds", "US 10Y")
    if t10:
        price = t10.get("price", 0)
        wpct  = t10.get("week_pct", 0)
        if wpct > 5:
            signals.append({"icon": "📋", "text": f"10Y rente stiger kraftigt ({price:.2f}%) — pres på aktie-valuering", "type": "bearish"})
        elif wpct < -5:
            signals.append({"icon": "📋", "text": f"10Y rente falder ({price:.2f}%) — positivt for aktier og vækst", "type": "bullish"})
            buy_assets.append("Vækstaktier / Nasdaq")

    fg_val = (fg.get("today") or {}).get("value", 50)
    if fg_val < 25:
        signals.append({"icon": "😱", "text": f"Ekstrem frygt ({fg_val}) — historisk er dette en god købsmulighed", "type": "contrarian-buy"})
        buy_assets.append("Bred markedseksponering (QQQ/SPY)")
    elif fg_val > 75:
        signals.append({"icon": "🤑", "text": f"Ekstrem grådighed ({fg_val}) — overvej at tage profit og reducere risiko", "type": "caution"})
        sell_assets.append("Reducer aktieeksponering (profit-taking)")

    btc = crypto.get("BTC", {})
    if btc:
        wpct = btc.get("week_pct", 0)
        if wpct > 10:
            signals.append({"icon": "₿", "text": f"Bitcoin +{wpct:.1f}% uge — crypto momentum stærkt, risk-on", "type": "bullish"})
            buy_assets.append("Bitcoin / Crypto (BTC/ETH)")
        elif wpct < -10:
            signals.append({"icon": "₿", "text": f"Bitcoin {wpct:.1f}% — crypto under salgspres", "type": "bearish"})

    nasdaq = mget("eu", "DAX")
    if nasdaq and nasdaq.get("week_pct", 0) > 2:
        buy_assets.append("Europa (DAX/EWG)")

    # Yield curve
    t2_price  = (mget("bonds", "US 2Y")  or {}).get("price", 0) or 0
    t10_price = (mget("bonds", "US 10Y") or {}).get("price", 0) or 0
    t30_price = (mget("bonds", "US 30Y") or {}).get("price", 0) or 0
    spread_2_10 = round(t10_price - t2_price, 2) if t2_price and t10_price else None
    if spread_2_10 is not None:
        if spread_2_10 < 0:
            signals.append({"icon": "🔴", "text": f"Rentekurven INVERTERET (spread: {spread_2_10:.2f}%) — 2Y ({t2_price:.2f}%) > 10Y ({t10_price:.2f}%). Dette er historisk det stærkeste recession-signal.", "type": "bearish"})
        elif spread_2_10 < 0.3:
            signals.append({"icon": "🟡", "text": f"Rentekurven meget flad (spread: {spread_2_10:.2f}%) — markedet er usikker på fremtidig vækst.", "type": "neutral"})
        else:
            signals.append({"icon": "🟢", "text": f"Rentekurven normal (spread: +{spread_2_10:.2f}%) — 10Y ({t10_price:.2f}%) over 2Y ({t2_price:.2f}%). Sundt tegn.", "type": "bullish"})

    bull  = sum(1 for s in signals if s["type"] in ("bullish", "contrarian-buy"))
    bear  = sum(1 for s in signals if s["type"] in ("bearish", "caution"))
    score = bull - bear

    sp_day = (mget("us", "S&P 500") or {}).get("change_pct", 0) or 0
    sp_week = (mget("us", "S&P 500") or {}).get("week_pct", 0) or 0
    gold_week = (mget("commodities", "Guld") or {}).get("week_pct", 0) or 0
    btc_week = (crypto.get("BTC") or {}).get("week_pct", 0) or 0

    if score >= 2:
        overall = "BULLISH"
        recommendation = (
            "Markedet ser fornuftigt ud lige nu. De fleste signaler peger opad, og de store professionelle investorer "
            "er ikke i panik-mode. Det betyder ikke at du skal kaste alt i markedet, men det er ikke et tidspunkt "
            "hvor du behøver at sidde på hænderne. Hold øje med dine eksisterende positioner og overvej om du "
            "mangler eksponering mod de aktiver der klarer sig bedst denne uge."
        )
        summary = (
            f"S&P 500 er {'steget' if sp_week > 0 else 'faldet'} {abs(sp_week):.1f}% denne uge. "
            f"Guld er {'op' if gold_week > 0 else 'ned'} {abs(gold_week):.1f}%. "
            f"Bitcoin {'stiger' if btc_week > 0 else 'falder'} {abs(btc_week):.1f}% på ugebasis. "
            f"Frygts-indekset viser {fg_val} — {'investorerne er nervøse, hvilket historisk er et godt tegn for contrarian-investorer' if fg_val < 40 else 'markedet er relativt roligt'}."
        )
    elif score <= -2:
        overall = "BEARISH"
        recommendation = (
            "Der er røde flag i markedet nu. De professionelle investorer reducerer risiko, og flere signaler "
            "peger nedad. Det er ikke nødvendigvis panik — men det er et tidspunkt hvor du bør tænke dig om. "
            "Overvej om du har for meget eksponering mod risikofyldte aktiver, og om det giver mening at "
            "have lidt mere cash eller guld som beskyttelse."
        )
        summary = (
            f"S&P 500 er {'steget' if sp_week > 0 else 'faldet'} {abs(sp_week):.1f}% denne uge. "
            f"Guld er {'op' if gold_week > 0 else 'ned'} {abs(gold_week):.1f}% — {'investorer søger sikkerhed' if gold_week > 0 else 'selv safe haven aktiver er under pres'}. "
            f"Bitcoin {'stiger' if btc_week > 0 else 'falder'} {abs(btc_week):.1f}% på ugebasis. "
            f"Frygt-indekset er på {fg_val} — {'ekstrem frygt i markedet' if fg_val < 25 else 'forhøjet nervøsitet blandt investorer'}."
        )
    else:
        overall = "NEUTRAL"
        recommendation = (
            "Markedet sender blandede signaler — der er hverken stærke grunde til at købe aggressivt "
            "eller til at sælge ud. Det bedste du kan gøre er at holde din nuværende strategi og undgå "
            "at reagere impulsivt på daglige udsving. Vent på et klarere signal inden du foretager "
            "større ændringer i din portefølje."
        )
        summary = (
            f"S&P 500 er {'steget' if sp_week > 0 else 'faldet'} {abs(sp_week):.1f}% denne uge — hverken imponerende eller alarmerende. "
            f"Guld er {'op' if gold_week > 0 else 'ned'} {abs(gold_week):.1f}%. "
            f"Bitcoin {'stiger' if btc_week > 0 else 'falder'} {abs(btc_week):.1f}% på ugebasis. "
            f"Frygt-indekset viser {fg_val} ({fg.get('today', {}).get('label', 'Neutral')}) — markedet er afventende."
        )

    return {
        "overall":        overall,
        "recommendation": recommendation,
        "summary":        summary,
        "signals":        signals,
        "buy_assets":     list(dict.fromkeys(buy_assets)),
        "sell_assets":    list(dict.fromkeys(sell_assets)),
        "bull_count":     bull,
        "bear_count":     bear,
        "score":          score,
        "yield_curve": {
            "t2":       round(t2_price, 2),
            "t10":      round(t10_price, 2),
            "t30":      round(t30_price, 2),
            "spread":   spread_2_10,
            "inverted": spread_2_10 < 0 if spread_2_10 is not None else False,
        },
    }


def generate_indicators(markets):
    """Early warning indicator signals — leading economic indicators"""
    indicators = []
    total_sc = 0
    max_sc   = 0

    def mget(cat, name):
        return (markets.get(cat, {}).get(name) or {})

    def sig_from_wpct(wpct, th_red, th_yellow, th_green_y, th_green, invert=False):
        v = -wpct if invert else wpct
        if v >= th_green:   return ("green",  "Positivt",  2)
        if v >= th_green_y: return ("green",  "OK",        1)
        if v >= th_yellow:  return ("neutral","Neutral",   0)
        if v >= th_red:     return ("yellow", "Forsigtig",-1)
        return                     ("red",    "Advarsel", -2)

    def add(ind, sc):
        nonlocal total_sc, max_sc
        indicators.append(ind)
        total_sc += sc
        max_sc   += 2

    # ── 1. Kobber ──────────────────────────────────────────────────
    copper = mget("commodities", "Kobber")
    if copper:
        wpct = copper.get("week_pct", 0) or 0
        sig, lbl, sc = sig_from_wpct(wpct, -4, -1.5, 0, 2)
        expl = (
            f"Kobber faldt {abs(wpct):.1f}% — svækkende global industriefterspørgsel. Institutioner sælger cykliske aktier."
            if wpct < -3 else
            f"Kobber let svagt ({wpct:.1f}%) — mild advarsel om aftagende aktivitet."
            if wpct < -1 else
            f"Kobber stiger ({wpct:.1f}%) — stærk industriefterspørgsel, positivt for global vækst og cykliske aktier."
            if wpct > 2 else
            "Kobber er stabilt. Ingen klar retning på industriefterspørgsel endnu."
        )
        add({"id":"copper","name":"Kobber","subtitle":"Dr. Copper · global industriefterspørgsel",
             "price": copper.get("price",0), "change_pct": copper.get("change_pct",0),
             "week_pct":wpct,"signal":sig,"label":lbl,"explanation":expl,"icon":"🏭"}, sc)

    # ── 2. Kobber/Guld ratio ────────────────────────────────────────
    gold   = mget("commodities", "Guld")
    silver = mget("commodities", "Sølv")
    if copper and gold:
        diff = round((copper.get("week_pct",0) or 0) - (gold.get("week_pct",0) or 0), 2)
        sig, lbl, sc = sig_from_wpct(diff, -4, -1, 1, 3)
        expl = (
            "Kobber underperformer guld kraftigt — institutioner roterer til safe haven. Recession-frygt øges."
            if diff < -3 else
            "Guld klarer sig bedre end kobber — forsigtig rotation mod sikkerhed, optimismen daler."
            if diff < 0 else
            f"Kobber (+{diff:.1f}% rel.) outperformer guld — risk-on, optimisme om global vækst dominerer."
        )
        add({"id":"cu_au","name":"Kobber vs. Guld","subtitle":"Vækstoptimisme vs. safe haven",
             "price": None,"change_pct":diff,"week_pct":diff,
             "signal":sig,"label":lbl,"explanation":expl,"icon":"⚖️","value_str":f"{diff:+.1f}% rel."}, sc)

    # ── 3. Guld/Sølv ratio ─────────────────────────────────────────
    if gold and silver:
        gp = gold.get("price",1) or 1
        sp2 = silver.get("price",1) or 1
        ratio = round(gp / sp2, 1)
        if   ratio > 90: sig,lbl,sc = "red",   "Advarsel",  -2; expl=f"Ratio meget høj ({ratio:.0f}) — sølv (industrimetal) ekstremt svagt vs guld. Industriel recession-frygt."
        elif ratio > 80: sig,lbl,sc = "yellow", "Forsigtig", -1; expl=f"Ratio forhøjet ({ratio:.0f}) — markedet favoriserer guld/sikkerhed over industrimetaller."
        elif ratio > 65: sig,lbl,sc = "neutral","Neutral",    0; expl=f"Ratio normal ({ratio:.0f}) — normal balance mellem industri og sikkerhed."
        else:            sig,lbl,sc = "green",  "Positivt",   1; expl=f"Ratio lav ({ratio:.0f}) — sølv stærkt, industriefterspørgsel god."
        add({"id":"au_ag","name":"Guld/Sølv Ratio","subtitle":"Safe haven vs. industrimetal",
             "price":None,"change_pct":0,"week_pct":0,
             "signal":sig,"label":lbl,"explanation":expl,"icon":"🥇","value_str":f"{ratio:.0f}"}, sc)

    # ── 4. Halvledere (SMH) ────────────────────────────────────────
    smh = mget("indicators", "Halvledere (SMH)")
    if smh:
        wpct = smh.get("week_pct",0) or 0
        sig, lbl, sc = sig_from_wpct(wpct, -5, -2, 0, 3)
        expl = (
            f"Halvledere ned {abs(wpct):.1f}% — tech-industrien bremser op. Institutioner sælger chip-eksponering."
            if wpct < -4 else
            f"Halvledere svagt ({wpct:.1f}%) — forsigtig rotation ud af chip-sektoren."
            if wpct < -1 else
            f"Halvledere stærke ({wpct:.1f}%) — AI og tech-demand høj. Bullish for Nasdaq og vækstaktier."
            if wpct > 2 else
            "Halvledere stable. Ingen klart signal fra tech og AI-demand."
        )
        add({"id":"smh","name":"Halvledere","subtitle":"SMH · AI & chip-efterspørgsel",
             "price":smh.get("price",0),"change_pct":smh.get("change_pct",0),
             "week_pct":wpct,"signal":sig,"label":lbl,"explanation":expl,"icon":"💾"}, sc)

    # ── 5. High Yield kreditmarked (HYG) ───────────────────────────
    hyg = mget("indicators", "High Yield (HYG)")
    if hyg:
        wpct = hyg.get("week_pct",0) or 0
        sig, lbl, sc = sig_from_wpct(wpct, -3, -1, 0, 1.5)
        expl = (
            f"HYG ned {abs(wpct):.1f}% — kreditmarkederne strammer. Institutioner frygter defaults og sælger junk bonds. Earlywarning."
            if wpct < -2 else
            f"HYG let svagt ({wpct:.1f}%) — mild stress i kreditmarkedet, hold øje."
            if wpct < -0.5 else
            f"HYG op {wpct:.1f}% — kreditmarkedet er sundt, ingen stress tegn, godt for aktier."
            if wpct > 1 else
            "High yield obligationer stabile. Kreditmarkedet normalt."
        )
        add({"id":"hyg","name":"Junk Bonds (HYG)","subtitle":"Kreditstress · risiko for defaults",
             "price":hyg.get("price",0),"change_pct":hyg.get("change_pct",0),
             "week_pct":wpct,"signal":sig,"label":lbl,"explanation":expl,"icon":"💳"}, sc)

    # ── 6. Skibstrafik (BDRY) ──────────────────────────────────────
    bdry = mget("indicators", "Skibstrafik (BDRY)")
    if bdry:
        wpct = bdry.get("week_pct",0) or 0
        sig, lbl, sc = sig_from_wpct(wpct, -8, -3, 0, 4)
        expl = (
            f"Skibstrafik ned {abs(wpct):.1f}% — global handel bremser kraftigt. Et af de tidligste recession-signaler."
            if wpct < -6 else
            f"Skibstrafik svagt ({wpct:.1f}%) — global handel er aftagende, råvareefterspørgsel falder."
            if wpct < -2 else
            f"Skibstrafik stærk ({wpct:.1f}%) — global efterspørgsel på råvarer og gods stiger. Positivt."
            if wpct > 4 else
            "Skibstrafik stabil. Global handel bevæger sig normalt."
        )
        add({"id":"bdry","name":"Skibstrafik","subtitle":"BDRY · Baltic Dry Index proxy",
             "price":bdry.get("price",0),"change_pct":bdry.get("change_pct",0),
             "week_pct":wpct,"signal":sig,"label":lbl,"explanation":expl,"icon":"🚢"}, sc)

    # ── 7. Flight to Safety (TLT) ──────────────────────────────────
    tlt = mget("indicators", "Lange Obligationer (TLT)")
    if tlt:
        wpct = tlt.get("week_pct",0) or 0
        # TLT rising = flight to safety = risk-off = bearish signal
        sig, lbl, sc = sig_from_wpct(wpct, 3, 1, -1, -3, invert=True)
        expl = (
            f"TLT op {wpct:.1f}% — institutioner søger sikkerhed i obligationer massivt. Stærkt bearish signal for risiko-aktiver."
            if wpct > 3 else
            f"Let stigning i obligationsefterspørgsel ({wpct:.1f}%) — forsigtig rotation mod sikkerhed."
            if wpct > 1 else
            f"TLT ned {abs(wpct):.1f}% — kapital roterer fra obligationer til aktier. Bullish for risiko-aktiver."
            if wpct < -2 else
            "Lange obligationer stabile. Ingen extrem flight to safety."
        )
        add({"id":"tlt","name":"Flight to Safety","subtitle":"TLT · lange US statsobligationer",
             "price":tlt.get("price",0),"change_pct":tlt.get("change_pct",0),
             "week_pct":wpct,"signal":sig,"label":lbl,"explanation":expl,"icon":"🛡️"}, sc)

    # ── 8. Rentekurven (Yield Curve) ───────────────────────────────
    t2  = (mget("bonds","US 2Y")  or {}).get("price",0) or 0
    t10 = (mget("bonds","US 10Y") or {}).get("price",0) or 0
    if t2 and t10:
        spread = round(t10 - t2, 2)
        if   spread < -0.5: sig,lbl,sc="red",   "Inverteret",  -2; expl=f"Rentekurven kraftigt inverteret ({spread:.2f}%) — historisk stærkeste recession-signal. Slår typisk igennem 12-18 mdr. efter."
        elif spread < 0:    sig,lbl,sc="yellow", "Let inverteret",-1; expl=f"Let inverteret ({spread:.2f}%) — 2Y rente over 10Y. Mild advarsel."
        elif spread < 0.5:  sig,lbl,sc="neutral","Flad",         0; expl=f"Rentekurven meget flad ({spread:.2f}%) — normaliserer sig, men ingen klar vækstforventning."
        else:               sig,lbl,sc="green",  "Normal",       1; expl=f"Rentekurven sund (+{spread:.2f}%) — 10Y over 2Y. Markedet forventer fremtidig vækst."
        add({"id":"yc","name":"Rentekurven","subtitle":"US 10Y minus 2Y — recession-barometer",
             "price":None,"change_pct":spread,"week_pct":0,
             "signal":sig,"label":lbl,"explanation":expl,"icon":"📈","value_str":f"{spread:+.2f}%"}, sc)

    # ── 9. VIX ────────────────────────────────────────────────────
    vix = mget("us","VIX")
    if vix:
        v = vix.get("price",20) or 20
        if   v > 30: sig,lbl,sc="red",   "Extrem frygt",-2; expl=f"VIX {v:.1f} — markedet priser extrem usikkerhed. Institutioner hedger aggressivt med put-optioner."
        elif v > 22: sig,lbl,sc="yellow","Forhøjet",    -1; expl=f"VIX {v:.1f} — over historisk gennemsnit (~20). Usikkerhed til stede, hold øje."
        elif v < 14: sig,lbl,sc="green", "Roligt",       1; expl=f"VIX {v:.1f} — meget lavt. Institutioner hedger ikke. Godebetingelser for bull market."
        else:        sig,lbl,sc="neutral","Normal",       0; expl=f"VIX {v:.1f} — inden for normalt range. Ingen alarmer."
        add({"id":"vix","name":"VIX","subtitle":"Markedsangst · hedge-barometer",
             "price":v,"change_pct":vix.get("change_pct",0),"week_pct":vix.get("week_pct",0),
             "signal":sig,"label":lbl,"explanation":expl,"icon":"⚡","value_str":f"{v:.1f}"}, sc)

    # ── 10. Small vs Large cap (risk appetite) ────────────────────
    rut = mget("us","Russell 2000")
    sp500 = mget("us","S&P 500")
    if rut and sp500:
        diff = round((rut.get("week_pct",0) or 0) - (sp500.get("week_pct",0) or 0), 2)
        if   diff >  1.5: sig,lbl,sc="green", "Risk-On",  2; expl=f"Småaktier outperformer (+{diff:.1f}% rel.) — klassisk risk-on. Investorer tager risiko, bullish stemning."
        elif diff >  0:   sig,lbl,sc="neutral","Let Risk-On",0; expl="Småaktier marginalt stærkere. Svagt risk-on signal."
        elif diff > -1.5: sig,lbl,sc="yellow","Risk-Off", -1; expl=f"Storkap outperformer ({diff:.1f}% rel.) — forsigtig rotation mod kvalitetsaktier."
        else:             sig,lbl,sc="red",   "Risk-Off", -2; expl=f"Storkap outperformer kraftigt ({diff:.1f}% rel.) — flight to quality. Institutioner søger stabilitet."
        add({"id":"rut_sp","name":"Lille vs. Stor Kap","subtitle":"Russell 2000 vs. S&P 500",
             "price":None,"change_pct":diff,"week_pct":diff,
             "signal":sig,"label":lbl,"explanation":expl,"icon":"🏢","value_str":f"{diff:+.1f}% rel."}, sc)

    # ── 11. Råolie ───────────────────────────────────────────────
    oil = mget("commodities","WTI Råolie")
    if oil:
        wpct = oil.get("week_pct",0) or 0
        if   wpct < -5: sig,lbl,sc="red",   "Advarsel",  -1; expl=f"Olie ned {abs(wpct):.1f}% — kraftigt fald signalerer svækkende global efterspørgsel."
        elif wpct < -2: sig,lbl,sc="yellow","Svagt",      0; expl=f"Olie svagt ({wpct:.1f}%) — mild nedgang i energiefterspørgsel."
        elif wpct >  5: sig,lbl,sc="yellow","Inflationspres",0; expl=f"Olie stiger kraftigt ({wpct:.1f}%) — kan give inflationspres, dyrere produktion."
        else:           sig,lbl,sc="neutral","Stabilt",    0; expl="Olieprisen stabil. Ingen dramatisk ændring i energiefterspørgsel."
        add({"id":"oil","name":"Råolie (WTI)","subtitle":"Energiefterspørgsel · inflationsbarometer",
             "price":oil.get("price",0),"change_pct":oil.get("change_pct",0),
             "week_pct":wpct,"signal":sig,"label":lbl,"explanation":expl,"icon":"🛢️"}, sc)

    # ── Health score 0–100 ────────────────────────────────────────
    health = round(((total_sc + max_sc) / max(2 * max_sc, 1)) * 100) if max_sc else 50

    return {"indicators": indicators, "health_score": health,
            "total_score": total_sc, "max_score": max_sc}


TENNIS_STATE   = "tennis_state.json"
TENNIS_CONTROL = "tennis_control.json"
_tennis_proc   = None  # background subprocess handle


def _load_json(path, default=None):
    if not os.path.exists(path):
        return default or {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default or {}


def _save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


@app.route("/")
def index():
    return render_template("marketpulse.html")


@app.route("/tennis")
def tennis():
    return render_template("tennis.html")


@app.route("/api/tennis")
def api_tennis():
    state = _load_json(TENNIS_STATE, {
        "status": "stopped", "updated": "—",
        "config": {}, "markets": [], "positions": [],
        "trades": [], "pnl": {"open": 0, "closed": 0, "total": 0},
        "stats": {"scans": 0, "placed": 0, "wins": 0, "losses": 0},
        "errors": [],
    })
    return jsonify(state)


@app.route("/api/tennis/control", methods=["POST"])
def api_tennis_control():
    global _tennis_proc
    data = request.get_json(force=True) or {}
    action = data.get("action")

    if action == "start":
        # Only start if not already running
        if _tennis_proc is None or _tennis_proc.poll() is not None:
            _tennis_proc = subprocess.Popen(
                ["python", "tennis_bot.py"],
                cwd=os.path.dirname(os.path.abspath(__file__)),
            )
        return jsonify({"ok": True, "pid": _tennis_proc.pid})

    if action == "stop":
        _save_json(TENNIS_CONTROL, {"action": "stop"})
        return jsonify({"ok": True})

    return jsonify({"ok": False, "error": "unknown action"}), 400


@app.route("/api/bot-status")
def api_bot_status():
    """Crypto bot dashboard — balance, open position, trade history."""
    import hmac as _hmac, hashlib as _hs, re as _re
    BINANCE_KEY    = "S4c2ctGpLqKruXJLGul09q6b4nnLjXV0LWgbPR7SQl4L67bZY9seOUxkSDEatpYI"
    BINANCE_SECRET = "jH1AxIDNLITdvWPamkuU7zkq8mwgzPMj5Bpa9AXY6lwIf3D2Sm2d3WBxxSIbXxoj"
    LOG_FILE = r"C:\Users\mfynb\Downloads\EABitcoin\trader20min\trades_crypto.log"

    # --- Binance balance ---
    try:
        ts     = int(time.time() * 1000)
        params = f"timestamp={ts}"
        sig    = _hmac.new(BINANCE_SECRET.encode(), params.encode(), _hs.sha256).hexdigest()
        r = requests.get(
            "https://testnet.binance.vision/api/v3/account",
            params={"timestamp": ts, "signature": sig},
            headers={"X-MBX-APIKEY": BINANCE_KEY},
            timeout=10,
        )
        bal = {b["asset"]: float(b["free"]) for b in r.json().get("balances", [])}
        btc_bal  = bal.get("BTC", 0)
        eth_bal  = bal.get("ETH", 0)
        usdt_bal = bal.get("USDT", 0)
        btc_price = float(requests.get("https://api.binance.com/api/v3/ticker/price", params={"symbol": "BTCUSDT"}, timeout=5).json()["price"])
        eth_price = float(requests.get("https://api.binance.com/api/v3/ticker/price", params={"symbol": "ETHUSDT"}, timeout=5).json()["price"])
        total_pnl = round(usdt_bal - 10000 + (btc_bal - 1) * btc_price + (eth_bal - 1) * eth_price, 2)
        btc_pos   = round(btc_bal - 1.0, 5)
        eth_pos   = round(eth_bal - 1.0, 5)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    # --- Open position fra log ---
    open_pos = None
    try:
        lines = open(LOG_FILE, encoding="utf-8").readlines()
        for line in reversed(lines):
            if "ENTER" in line and ("BTCUSDT" in line or "ETHUSDT" in line):
                m_sym   = _re.search(r"LONG\s+(\w+)", line)
                m_entry = _re.search(r"@\s+([\d.]+)", line)
                m_tp    = _re.search(r"TP=([\d.]+)", line)
                m_sl    = _re.search(r"SL=([\d.]+)", line)
                m_qty   = _re.search(r"qty=([\d.]+)", line)
                if m_sym and m_entry:
                    sym    = m_sym.group(1)
                    entry  = float(m_entry.group(1))
                    tp     = float(m_tp.group(1)) if m_tp else None
                    sl     = float(m_sl.group(1)) if m_sl else None
                    qty    = float(m_qty.group(1)) if m_qty else 0
                    price  = btc_price if "BTC" in sym else eth_price
                    pnl_open = round((price - entry) * qty, 2)
                    open_pos = {"symbol": sym, "entry": entry, "price": price, "tp": tp, "sl": sl, "qty": qty, "pnl": pnl_open, "pct": round((price/entry - 1)*100, 2)}
                break
    except Exception:
        pass

    # Tjek om positionen faktisk er lukket
    if open_pos:
        try:
            last_exit = None
            last_enter_ts = None
            for line in reversed(lines):
                if "EXIT" in line and open_pos["symbol"] in line and last_exit is None:
                    last_exit = line[:19]
                if "ENTER" in line and open_pos["symbol"] in line and last_enter_ts is None:
                    last_enter_ts = line[:19]
                if last_exit and last_enter_ts:
                    break
            if last_exit and last_enter_ts and last_exit > last_enter_ts:
                open_pos = None
        except Exception:
            pass

    # --- Trade historik ---
    trades = []
    try:
        cum = 0.0
        for line in open(LOG_FILE, encoding="utf-8"):
            if ("BTCUSDT" in line or "ETHUSDT" in line) and "PnL=" in line and "EXIT" in line:
                m = _re.search(r"PnL=\$(-?[\d.]+)", line)
                if not m:
                    continue
                v   = float(m.group(1))
                cum = round(cum + v, 2)
                m_r = _re.search(r"EXIT\s+(\S+)\s+(\w+)", line)
                trades.append({
                    "ts":     line[:19],
                    "reason": m_r.group(1) if m_r else "?",
                    "symbol": m_r.group(2) if m_r else "?",
                    "pnl":    round(v, 2),
                    "cum":    cum,
                    "win":    v >= 0,
                })
    except Exception:
        pass

    wins   = sum(1 for t in trades if t["win"])
    losses = len(trades) - wins

    return jsonify({
        "total_pnl":  total_pnl,
        "usdt":       round(usdt_bal, 2),
        "btc_price":  round(btc_price, 2),
        "eth_price":  round(eth_price, 2),
        "btc_pos":    btc_pos,
        "eth_pos":    eth_pos,
        "open_pos":   open_pos,
        "trades":     trades,
        "wins":       wins,
        "losses":     losses,
        "win_rate":   round(wins / len(trades) * 100, 1) if trades else 0,
        "updated":    datetime.now().strftime("%d. %b %Y kl. %H:%M"),
    })


@app.route("/api/crypto-direction")
def api_crypto_direction():
    """Letvaegtigt endpoint til crypto bot -- bruger cache, henter kun det nodvendige."""
    fg      = fetch_fear_greed()
    btc_dom = fetch_btc_dominance()
    ci      = fetch_crypto_intraday()
    c4h     = generate_crypto_4h_direction(ci, fg, btc_dom)
    return jsonify({
        "crypto_4h": c4h,
        "fear_greed": fg,
        "btc_dominance": btc_dom,
        "updated": datetime.now().strftime("%d. %b %Y kl. %H:%M"),
    })


@app.route("/api/data")
def api_data():
    markets          = fetch_all_markets()
    crypto           = fetch_crypto()
    fg               = fetch_fear_greed()
    insider          = fetch_insider_trades()
    calendar         = fetch_economic_calendar()
    btc_dom          = fetch_btc_dominance()
    gold_detail      = fetch_gold_detail()
    gold_intraday    = fetch_gold_intraday()
    gold_sessions    = fetch_gold_session_analysis()
    crypto_intraday  = fetch_crypto_intraday()
    analysis         = generate_analysis(markets, crypto, fg)
    early_warn       = generate_indicators(markets)
    gold_intel       = generate_gold_analysis(markets, gold_detail, calendar)
    gold_4h          = generate_gold_4h_forecast(gold_intraday, gold_sessions)
    crypto_4h        = generate_crypto_4h_direction(crypto_intraday, fg, btc_dom)
    return jsonify({
        "gold_intel":       gold_intel,
        "gold_detail":      gold_detail,
        "gold_intraday":    gold_intraday,
        "gold_sessions":    gold_sessions,
        "gold_4h":          gold_4h,
        "early_warnings":   early_warn,
        "markets":          markets,
        "crypto":           crypto,
        "crypto_intraday":  crypto_intraday,
        "crypto_4h":        crypto_4h,
        "fear_greed":       fg,
        "insider_trades":   insider,
        "calendar":         calendar,
        "btc_dominance":    btc_dom,
        "analysis":         analysis,
        "updated":          datetime.now().strftime("%d. %b %Y kl. %H:%M"),
    })


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    print("\nMarketPulse starter...")
    print(f"Abn: http://localhost:{port}\n")
    app.run(debug=False, host="0.0.0.0", port=port, threaded=True)
