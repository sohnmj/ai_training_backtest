import json
import math
import time
from collections import defaultdict
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent / "cache"


def load_data():
    universe = json.loads((CACHE_DIR / "universe.json").read_text(encoding="utf-8"))
    indices = json.loads((CACHE_DIR / "indices.json").read_text(encoding="utf-8"))
    ohlcv = json.loads((CACHE_DIR / "ohlcv.json").read_text(encoding="utf-8"))
    financials = json.loads((CACHE_DIR / "financials.json").read_text(encoding="utf-8"))
    return universe, indices, ohlcv, financials


def percentile_ranks(values_dict, higher_is_better=True):
    """Return {code: (rank - 1) / (N - 1)} with average ranks for ties."""
    items = [(c, v) for c, v in values_dict.items() if v is not None and not math.isnan(v)]
    n = len(items)
    if n < 2:
        return {}
    items.sort(key=lambda x: x[1], reverse=not higher_is_better)
    # Most unfavorable gets rank 1 -> index 0
    res = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and items[j + 1][1] == items[i][1]:
            j += 1
        avg_rank = (i + j) / 2.0  # 0-based average rank
        score = avg_rank / (n - 1)
        for k in range(i, j + 1):
            res[items[k][0]] = score
        i = j + 1
    return res


def precompute_series(bars):
    """Precompute daily indicators for a stock's OHLCV list [[dt, o, h, l, c, v], ...]."""
    n = len(bars)
    dates = [b[0] for b in bars]
    opens = [b[1] for b in bars]
    highs = [b[2] for b in bars]
    lows = [b[3] for b in bars]
    closes = [b[4] for b in bars]
    vols = [b[5] for b in bars]
    amounts = [closes[i] * vols[i] for i in range(n)]

    # Daily returns
    rets = [None] * n
    for i in range(1, n):
        if closes[i - 1] > 0:
            rets[i] = closes[i] / closes[i - 1] - 1.0

    # Prefix sums for fast SMA
    ps_c = [0.0] * (n + 1)
    ps_v = [0.0] * (n + 1)
    ps_a = [0.0] * (n + 1)
    for i in range(n):
        ps_c[i + 1] = ps_c[i] + closes[i]
        ps_v[i + 1] = ps_v[i] + vols[i]
        ps_a[i + 1] = ps_a[i] + amounts[i]

    ma20 = [None] * n
    ma60 = [None] * n
    ma200 = [None] * n
    vol20_prev = [None] * n
    amt20 = [None] * n
    atr14 = [None] * n

    tr = [0.0] * n
    for i in range(n):
        if i == 0:
            tr[i] = highs[i] - lows[i]
        else:
            pc = closes[i - 1]
            tr[i] = max(highs[i] - lows[i], abs(highs[i] - pc), abs(lows[i] - pc))
        if i == 13:
            atr14[i] = sum(tr[:14]) / 14.0
        elif i > 13:
            atr14[i] = (atr14[i - 1] * 13.0 + tr[i]) / 14.0

        if i >= 19:
            ma20[i] = (ps_c[i + 1] - ps_c[i - 19]) / 20.0
            amt20[i] = (ps_a[i + 1] - ps_a[i - 19]) / 20.0
        if i >= 20:
            vol20_prev[i] = (ps_v[i] - ps_v[i - 20]) / 20.0  # excluding today
        if i >= 59:
            ma60[i] = (ps_c[i + 1] - ps_c[i - 59]) / 60.0
        if i >= 199:
            ma200[i] = (ps_c[i + 1] - ps_c[i - 199]) / 200.0

    # Date -> idx map
    d2i = {d: i for i, d in enumerate(dates)}

    return {
        "n": n,
        "dates": dates,
        "d2i": d2i,
        "o": opens,
        "h": highs,
        "l": lows,
        "c": closes,
        "v": vols,
        "rets": rets,
        "ma20": ma20,
        "ma60": ma60,
        "ma200": ma200,
        "vol20_prev": vol20_prev,
        "amt20": amt20,
        "atr14": atr14,
    }


def extract_fin_metrics(fin_dict, year):
    """Extract annual metrics for `year` (using `year-1` for growth/improvement)."""
    if not fin_dict:
        return None
    y = str(year)
    py = str(year - 1)

    def get(key, yr):
        row = fin_dict.get(key)
        if not row:
            return None
        return row.get(yr)

    rev = get("매출액", y)
    prev_rev = get("매출액", py)
    opm = get("영업이익률", y)
    prev_opm = get("영업이익률", py)
    debt = get("부채비율", y)
    eps = get("EPS", y)
    roe = get("ROE", y)

    if rev is None or prev_rev is None or prev_rev <= 0:
        return None
    if opm is None or prev_opm is None or debt is None or eps is None:
        return None

    return {
        "rev_growth": (rev / prev_rev) - 1.0,
        "opm": opm,
        "opm_imp": opm - prev_opm,
        "debt": debt,
        "eps": eps,
        "roe": roe,
    }


def precompute_period(universe, indices, ohlcv, financials, start_date, end_date, fin_year):
    """Precompute daily eligible stocks and raw indicator dicts for fast strategy testing."""
    idx_kospi = precompute_series(indices["KOSPI"])
    idx_kosdaq = precompute_series(indices["KOSDAQ"])
    all_dates = idx_kospi["dates"]
    # Trading days in [start_date, end_date]
    trade_days = [d for d in all_dates if start_date <= d <= end_date]

    # Stock metadata & series
    meta = {}
    series = {}
    fin_cache = {}
    for st in universe:
        code = st["code"]
        bars = ohlcv.get(code)
        if not bars or len(bars) < 250:
            continue
        meta[code] = st
        series[code] = precompute_series(bars)
        fm = extract_fin_metrics(financials.get(code), fin_year)
        if fm:
            fin_cache[code] = fm

    # Market regime per date (using T-1 close)
    # Warning 1: KOSPI close <= MA200
    # Warning 2: 20-day sample std * sqrt(252) >= 25%
    regime_cap = {}
    for d in all_dates:
        i = idx_kospi["d2i"][d]
        warn = 0
        if idx_kospi["ma200"][i] is not None and idx_kospi["c"][i] <= idx_kospi["ma200"][i]:
            warn += 1
        if i >= 20:
            r20 = [idx_kospi["rets"][k] for k in range(i - 19, i + 1) if idx_kospi["rets"][k] is not None]
            if len(r20) >= 20:
                mean_r = sum(r20) / len(r20)
                var_r = sum((x - mean_r) ** 2 for x in r20) / (len(r20) - 1)
                vol_ann = math.sqrt(var_r * 252.0)
                if vol_ann >= 0.25:
                    warn += 1
        s = 0.05 if warn == 0 else (0.10 if warn == 1 else 0.15)
        # B = 5%
        regime_cap[d] = min(1.0, 0.05 / s)

    # Precompute daily raw features on signal days (day before each trade day)
    # Signal day for trade_days[t] is the previous trading day in all_dates
    sig_days = []
    for td in trade_days:
        ki = idx_kospi["d2i"][td]
        if ki > 0:
            sig_days.append((all_dates[ki - 1], td))

    daily_raw = {}
    for sd, td in sig_days:
        ki_kp = idx_kospi["d2i"].get(sd)
        ki_kd = idx_kosdaq["d2i"].get(sd)
        if ki_kp is None or ki_kd is None or ki_kp < 120 or ki_kd < 120:
            continue
        kp_ret60 = idx_kospi["c"][ki_kp] / idx_kospi["c"][ki_kp - 60] - 1.0
        kd_ret60 = idx_kosdaq["c"][ki_kd] / idx_kosdaq["c"][ki_kd - 60] - 1.0

        # Market 120d returns for beta
        kp_r120 = [idx_kospi["rets"][k] for k in range(ki_kp - 119, ki_kp + 1)]
        kd_r120 = [idx_kosdaq["rets"][k] for k in range(ki_kd - 119, ki_kd + 1)]
        kp_m = sum(kp_r120) / 120.0
        kd_m = sum(kd_r120) / 120.0
        kp_var = sum((x - kp_m) ** 2 for x in kp_r120) / 119.0
        kd_var = sum((x - kd_m) ** 2 for x in kd_r120) / 119.0

        elig = {}
        for code, s in series.items():
            idx = s["d2i"].get(sd)
            if idx is None or idx < 249:  # at least 250 daily bars
                continue
            if s["v"][idx] <= 0 or s["amt20"][idx] is None:
                continue
            c = s["c"][idx]
            mcap_won = meta[code]["shares_est"] * c
            if mcap_won < 3000e8:  # 3,000억 원
                continue
            if s["amt20"][idx] < 50e8:  # 50억 원
                continue

            ma20 = s["ma20"][idx]
            ma60 = s["ma60"][idx]
            ma200 = s["ma200"][idx]
            ma200_20ago = s["ma200"][idx - 20]
            ma60_20ago = s["ma60"][idx - 20]
            vol20_prev = s["vol20_prev"][idx]
            if None in (ma20, ma60, ma200, ma200_20ago, ma60_20ago, vol20_prev) or vol20_prev <= 0:
                continue

            # Trend raw metrics
            disp_20_60 = ma20 / ma60 - 1.0
            disp_60_200 = ma60 / ma200 - 1.0
            slope_60 = ma60 / ma60_20ago - 1.0
            ret60 = c / s["c"][idx - 60] - 1.0
            mkt_ret60 = kp_ret60 if meta[code]["market"] == "KOSPI" else kd_ret60
            rel_str = ret60 - mkt_ret60
            vol_ratio = s["v"][idx] / vol20_prev

            # 250d high proximity (nearness to 52w high)
            high250 = max(s["h"][idx - 249 : idx + 1])
            near_high250 = c / high250 if high250 > 0 else 0.0

            # Risk raw metrics
            r60 = [s["rets"][k] for k in range(idx - 59, idx + 1) if s["rets"][k] is not None]
            if len(r60) < 60:
                continue
            down_vol = math.sqrt(sum((min(x, 0.0) ** 2) for x in r60) / len(r60))

            # 120d MDD
            peak = s["c"][idx - 119]
            mdd = 0.0
            for k in range(idx - 119, idx + 1):
                ck = s["c"][k]
                if ck > peak:
                    peak = ck
                dd = (peak - ck) / peak
                if dd > mdd:
                    mdd = dd

            # 120d Beta
            r120 = [s["rets"][k] for k in range(idx - 119, idx + 1)]
            if any(x is None for x in r120):
                continue
            sm = sum(r120) / 120.0
            if meta[code]["market"] == "KOSPI":
                m_r, m_m, m_var = kp_r120, kp_m, kp_var
            else:
                m_r, m_m, m_var = kd_r120, kd_m, kd_var
            cov = sum((r120[k] - sm) * (m_r[k] - m_m) for k in range(120)) / 119.0
            beta = cov / m_var if m_var > 0 else 1.0

            # Signals
            long_trend = (c > ma60 > ma200) and (ma200 > ma200_20ago)
            prev_c = s["c"][idx - 1]
            prev_ma20 = s["ma20"][idx - 1]
            cross_up = (prev_ma20 is not None) and (prev_c <= prev_ma20) and (c > ma20)
            # Yesterday cross-up without volume, today still > ma20
            prev2_c = s["c"][idx - 2] if idx >= 2 else None
            prev2_ma20 = s["ma20"][idx - 2] if idx >= 2 else None
            prev_vol20 = s["vol20_prev"][idx - 1] if idx >= 1 else None
            reconfirm_vol = (
                prev2_ma20 is not None
                and prev_ma20 is not None
                and prev_vol20 is not None
                and prev_vol20 > 0
                and (prev2_c <= prev2_ma20)
                and (prev_c > prev_ma20)
                and (s["v"][idx - 1] <= prev_vol20)
                and (c > ma20)
                and (vol_ratio > 1.0)
            )
            # Support bounce near 20MA (within 0~3% above ma20, bullish candle & up day)
            near_ma20_bounce = (
                (0.0 <= (c / ma20 - 1.0) <= 0.03)
                and (c > s["o"][idx])
                and (c > prev_c)
                and (s["l"][idx] <= ma20 * 1.015)
            )

            elig[code] = {
                "c": c,
                "ma60": ma60,
                "atr14": s["atr14"][idx],
                "amt20": s["amt20"][idx],
                "sector": meta[code]["sector"],
                "disp_20_60": disp_20_60,
                "disp_60_200": disp_60_200,
                "slope_60": slope_60,
                "rel_str": rel_str,
                "vol_ratio": vol_ratio,
                "near_high250": near_high250,
                "down_vol": down_vol,
                "mdd": mdd,
                "abs_beta": abs(beta),
                "beta": beta,
                "long_trend": long_trend,
                "cross_up": cross_up,
                "reconfirm_vol": reconfirm_vol,
                "near_ma20_bounce": near_ma20_bounce,
                "fin": fin_cache.get(code),
            }
        daily_raw[sd] = elig

    return {
        "sig_days": sig_days,
        "daily_raw": daily_raw,
        "series": series,
        "meta": meta,
        "regime_cap": regime_cap,
        "idx_kospi": idx_kospi,
        "idx_kosdaq": idx_kosdaq,
    }


def score_day(elig, cfg):
    """Compute quantitative scores (0~100) for eligible stocks on a signal day."""
    codes = list(elig.keys())
    if len(codes) < 5:
        return {}

    # 1. Financial 40 pts
    fin_mode = cfg.get("fin_mode", "sector")  # "sector", "hybrid", "market"
    fin_codes = [c for c in codes if elig[c]["fin"] is not None]

    def calc_fin_group(group_codes):
        if len(group_codes) < 2:
            return {}
        r_rev = percentile_ranks({c: elig[c]["fin"]["rev_growth"] for c in group_codes}, True)
        r_opm = percentile_ranks({c: elig[c]["fin"]["opm"] for c in group_codes}, True)
        r_imp = percentile_ranks({c: elig[c]["fin"]["opm_imp"] for c in group_codes}, True)
        r_deb = percentile_ranks({c: elig[c]["fin"]["debt"] for c in group_codes}, False)
        ey_pos = {c: elig[c]["fin"]["eps"] / elig[c]["c"] for c in group_codes if elig[c]["fin"]["eps"] > 0}
        r_ey = percentile_ranks(ey_pos, True) if len(ey_pos) >= 2 else {c: 1.0 for c in ey_pos}
        out = {}
        for c in group_codes:
            if c not in r_rev:
                continue
            ey_s = r_ey.get(c, 0.0) if elig[c]["fin"]["eps"] > 0 else 0.0
            out[c] = 8.0 * (r_rev[c] + r_opm[c] + r_imp[c] + r_deb[c] + ey_s)
        return out

    mkt_fin = calc_fin_group(fin_codes)
    by_sec = defaultdict(list)
    for c in fin_codes:
        by_sec[elig[c]["sector"]].append(c)
    sec_fin = {}
    for sec, gcodes in by_sec.items():
        if len(gcodes) >= 2:
            sec_fin.update(calc_fin_group(gcodes))

    fin_scores = {}
    for c in fin_codes:
        if cfg.get("require_op_profit", False) and elig[c]["fin"]["opm"] <= 0:
            continue
        if fin_mode == "sector":
            if c in sec_fin:
                fin_scores[c] = sec_fin[c]
        elif fin_mode == "market":
            if c in mkt_fin:
                fin_scores[c] = mkt_fin[c]
        elif fin_mode == "hybrid":
            # Sector >= 5 -> 50% sector + 50% market; else 100% market fallback
            sec_n = len(by_sec[elig[c]["sector"]])
            if sec_n >= 5 and c in sec_fin and c in mkt_fin:
                fin_scores[c] = 0.5 * sec_fin[c] + 0.5 * mkt_fin[c]
            elif c in mkt_fin:
                fin_scores[c] = mkt_fin[c]

    # 2. Trend 30 pts
    trend_mode = cfg.get("trend_mode", "current")
    r_d2060 = percentile_ranks({c: elig[c]["disp_20_60"] for c in codes}, True)
    r_d60200 = percentile_ranks({c: elig[c]["disp_60_200"] for c in codes}, True)
    r_slope = percentile_ranks({c: elig[c]["slope_60"] for c in codes}, True)
    r_rs = percentile_ranks({c: elig[c]["rel_str"] for c in codes}, True)
    r_vr = percentile_ranks({c: elig[c]["vol_ratio"] for c in codes}, True)
    r_nh = percentile_ranks({c: elig[c]["near_high250"] for c in codes}, True)

    # 3. Risk 30 pts
    risk_mode = cfg.get("risk_mode", "current")
    r_dv = percentile_ranks({c: elig[c]["down_vol"] for c in codes}, False)
    r_mdd = percentile_ranks({c: elig[c]["mdd"] for c in codes}, False)
    r_ab = percentile_ranks({c: elig[c]["abs_beta"] for c in codes}, False)
    r_liq = percentile_ranks({c: elig[c]["amt20"] for c in codes}, True)

    w_fin, w_tr, w_rk = cfg.get("weights", (40.0, 30.0, 30.0))

    total_scores = {}
    for c in codes:
        if cfg.get("use_score", True):
            if c not in fin_scores:
                continue
            f_s = (fin_scores[c] / 40.0) * w_fin
        else:
            f_s = 0.0

        if trend_mode == "current":
            t_raw = 10.0 * r_d2060[c] + 5.0 * r_slope[c] + 10.0 * r_rs[c] + 5.0 * r_vr[c]
        else:  # "pullback_aligned": remove 20/60 conflict & vol_ratio duplication
            t_raw = 10.0 * r_d60200[c] + 10.0 * r_rs[c] + 10.0 * r_nh[c]
        t_s = (t_raw / 30.0) * w_tr

        if risk_mode == "current":
            rk_raw = 10.0 * r_dv[c] + 10.0 * r_mdd[c] + 5.0 * r_ab[c] + 5.0 * r_liq[c]
        else:  # "pure_downside": remove |beta| penalty & liquidity duplication
            rk_raw = 15.0 * r_dv[c] + 15.0 * r_mdd[c]
        rk_s = (rk_raw / 30.0) * w_rk

        total_scores[c] = f_s + t_s + rk_s
    return total_scores


def run_strategy(pre, cfg):
    """Run Appendix 9.2 faithful backtest for a strategy config."""
    cash = 100_000_000.0
    cost_rate = 0.0015
    positions = {}  # code -> {qty, entry_price, stop_price, planned_risk, sector, pending_exit}
    series = pre["series"]
    daily_raw = pre["daily_raw"]
    sig_days = pre["sig_days"]
    regime_cap = pre["regime_cap"]

    equity_curve = []
    stock_weights = []
    buy_counts_per_day = []
    total_buys = 0
    total_wins = 0
    total_closed = 0
    sig_count_total = 0

    use_score = cfg.get("use_score", True)
    min_score = cfg.get("min_score", 65.0)
    vol_mode = cfg.get("vol_mode", "gt1_reconfirm")  # "none", "gt1_reconfirm", "gt1_only", "band"
    entry_mode = cfg.get("entry_mode", "cross_up")   # "cross_up", "cross_or_bounce"
    max_corr = cfg.get("max_corr", None)             # optional correlation check (e.g. 0.8)

    for day_idx, (sd, td) in enumerate(sig_days):
        elig = daily_raw.get(sd, {})
        # 1. Execute pending exits (from previous day close < MA60) at today's open
        for code in list(positions.keys()):
            pos = positions[code]
            s = series[code]
            ti = s["d2i"].get(td)
            if ti is None:
                continue
            if pos["pending_exit"]:
                exit_p = s["o"][ti]
                proceeds = pos["qty"] * exit_p * (1.0 - cost_rate)
                cash += proceeds
                if exit_p > pos["entry_price"] * (1.0 + 2 * cost_rate):
                    total_wins += 1
                total_closed += 1
                del positions[code]

        # 2. Generate candidates from signal day `sd`
        scores = score_day(elig, cfg) if use_score else {}
        cands = []
        for code, info in elig.items():
            if not info["long_trend"]:
                continue
            if use_score:
                sc = scores.get(code)
                if sc is None or sc < min_score:
                    continue
            else:
                sc = 100.0

            # Technical entry check
            if entry_mode == "cross_up":
                base_sig = info["cross_up"]
            else:
                base_sig = info["cross_up"] or info["near_ma20_bounce"]

            ok_sig = False
            if vol_mode == "none":
                ok_sig = base_sig
            elif vol_mode == "gt1_only":
                ok_sig = base_sig and (info["vol_ratio"] > 1.0)
            elif vol_mode == "gt1_reconfirm":
                ok_sig = (base_sig and info["vol_ratio"] > 1.0) or info["reconfirm_vol"]
            elif vol_mode == "band":
                ok_sig = base_sig and (0.8 <= info["vol_ratio"] <= 2.5)

            if ok_sig:
                cands.append((sc, info["amt20"], code))

        # Sort by score desc, amt20 desc, code asc -> top 20
        cands.sort(key=lambda x: (-x[0], -x[1], x[2]))
        cands = cands[:20]
        sig_count_total += len(cands)

        # 3. Compute start-of-day equity (at today's open for held positions)
        held_val_open = 0.0
        for code, pos in positions.items():
            s = series[code]
            ti = s["d2i"].get(td)
            p_now = s["o"][ti] if ti is not None else pos["entry_price"]
            held_val_open += pos["qty"] * p_now
        nav = cash + held_val_open

        # Market regime cap (from signal day)
        max_stock_w = regime_cap.get(sd, 1.0)

        # Current used planned risk & sector exposure
        used_risk = sum(p["planned_risk"] for p in positions.values())
        sector_val = defaultdict(float)
        for code, pos in positions.items():
            s = series[code]
            ti = s["d2i"].get(td)
            p_now = s["o"][ti] if ti is not None else pos["entry_price"]
            sector_val[pos["sector"]] += pos["qty"] * p_now

        buys_today = 0
        for sc, amt20, code in cands:
            if len(positions) >= 10:
                break
            if code in positions:
                continue
            s = series[code]
            ti = s["d2i"].get(td)
            if ti is None:
                continue
            open_p = s["o"][ti]
            info = elig[code]
            prev_c = info["c"]
            prev_ma60 = info["ma60"]
            atr = info["atr14"]
            if atr is None or atr <= 0:
                continue
            # Gap up > 3% or open <= prev MA60 -> skip
            if open_p > prev_c * 1.03 or open_p <= prev_ma60:
                continue

            # Planned risk per share = 2 * ATR
            risk_ps = 2.0 * atr
            rem_acct_risk = max(0.0, nav * 0.03 - used_risk)
            trade_risk_lim = min(nav * 0.005, rem_acct_risk)
            if trade_risk_lim < risk_ps:
                continue

            # Weight / sector / market regime / cash limits
            max_stock_amt = nav * 0.10
            max_sector_amt = max(0.0, nav * 0.30 - sector_val[info["sector"]])
            max_regime_amt = max(0.0, nav * max_stock_w - held_val_open)
            max_cash_amt = cash / (1.0 + cost_rate)

            qty_risk = int(trade_risk_lim // risk_ps)
            qty_amt = int(min(max_stock_amt, max_sector_amt, max_regime_amt, max_cash_amt) // open_p)
            qty = min(qty_risk, qty_amt)
            if qty <= 0:
                continue

            cost = qty * open_p * (1.0 + cost_rate)
            if cost > cash:
                continue

            cash -= cost
            held_val_open += qty * open_p
            sector_val[info["sector"]] += qty * open_p
            pr = qty * risk_ps
            used_risk += pr
            positions[code] = {
                "qty": qty,
                "entry_price": open_p,
                "stop_price": open_p - risk_ps,
                "planned_risk": pr,
                "sector": info["sector"],
                "pending_exit": False,
            }
            buys_today += 1
            total_buys += 1

        buy_counts_per_day.append(buys_today)

        # 4. Intraday stop-loss check & Close < MA60 exit scheduling
        for code in list(positions.keys()):
            pos = positions[code]
            s = series[code]
            ti = s["d2i"].get(td)
            if ti is None:
                continue
            op = s["o"][ti]
            lo = s["l"][ti]
            cl = s["c"][ti]
            ma60_t = s["ma60"][ti]
            sp = pos["stop_price"]

            if op <= sp:
                exit_p = op
                cash += pos["qty"] * exit_p * (1.0 - cost_rate)
                if exit_p > pos["entry_price"] * (1.0 + 2 * cost_rate):
                    total_wins += 1
                total_closed += 1
                del positions[code]
            elif lo <= sp:
                exit_p = sp
                cash += pos["qty"] * exit_p * (1.0 - cost_rate)
                if exit_p > pos["entry_price"] * (1.0 + 2 * cost_rate):
                    total_wins += 1
                total_closed += 1
                del positions[code]
            else:
                if ma60_t is not None and cl < ma60_t:
                    pos["pending_exit"] = True

        # 5. End-of-day mark-to-market
        held_val_close = 0.0
        for code, pos in positions.items():
            s = series[code]
            ti = s["d2i"].get(td)
            cl = s["c"][ti] if ti is not None else pos["entry_price"]
            held_val_close += pos["qty"] * cl
        eod_nav = cash + held_val_close
        equity_curve.append(eod_nav)
        stock_weights.append(held_val_close / eod_nav if eod_nav > 0 else 0.0)

    # Liquidate remaining at final day close (with sell cost)
    final_nav = cash
    last_td = sig_days[-1][1]
    for code, pos in positions.items():
        s = series[code]
        ti = s["d2i"].get(last_td)
        cl = s["c"][ti] if ti is not None else pos["entry_price"]
        final_nav += pos["qty"] * cl * (1.0 - cost_rate)
        if cl > pos["entry_price"] * (1.0 + 2 * cost_rate):
            total_wins += 1
        total_closed += 1
    if equity_curve:
        equity_curve[-1] = final_nav

    cum_ret = (final_nav / 100_000_000.0 - 1.0) * 100.0
    peak = 100_000_000.0
    mdd = 0.0
    for eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = (eq / peak - 1.0) * 100.0
        if dd < mdd:
            mdd = dd

    # 10-day rolling windows with 0 buys
    n_days = len(buy_counts_per_day)
    zero_10d = 0
    total_10d = max(0, n_days - 9)
    for i in range(total_10d):
        if sum(buy_counts_per_day[i : i + 10]) == 0:
            zero_10d += 1

    avg_w = (sum(stock_weights) / len(stock_weights) * 100.0) if stock_weights else 0.0
    win_rate = (total_wins / total_closed * 100.0) if total_closed > 0 else 0.0

    # Sharpe-like (daily return mean / std * sqrt(252))
    d_rets = []
    prev_eq = 100_000_000.0
    for eq in equity_curve:
        d_rets.append(eq / prev_eq - 1.0)
        prev_eq = eq
    mean_d = sum(d_rets) / len(d_rets)
    var_d = sum((x - mean_d) ** 2 for x in d_rets) / max(1, len(d_rets) - 1)
    sharpe = (mean_d / math.sqrt(var_d) * math.sqrt(252.0)) if var_d > 0 else 0.0

    return {
        "signals": sig_count_total,
        "buys": total_buys,
        "zero_10d": zero_10d,
        "avg_w": avg_w,
        "cum_ret": cum_ret,
        "mdd": mdd,
        "win_rate": win_rate,
        "sharpe": sharpe,
        "calmar": (cum_ret / abs(mdd)) if mdd < 0 else 0.0,
    }


def main():
    t0 = time.time()
    universe, indices, ohlcv, financials = load_data()

    strategies = [
        ("B0. 그냥 이평선만 (점수X, 거래량X)", {"use_score": False, "vol_mode": "none"}),
        ("B1. 이평선+거래량 (점수X, 현행신호)", {"use_score": False, "vol_mode": "gt1_reconfirm"}),
        ("B2. 현행 11번 정량 65점 (기준안)", {"use_score": True, "min_score": 65.0, "vol_mode": "gt1_reconfirm", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("M1a. 문턱 완화 60점 (LLM±10 연계)", {"use_score": True, "min_score": 60.0, "vol_mode": "gt1_reconfirm", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("M1b. 문턱 완화 55점 (LLM±10 연계)", {"use_score": True, "min_score": 55.0, "vol_mode": "gt1_reconfirm", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("M2a. 1일 재확인 제거 (65점)", {"use_score": True, "min_score": 65.0, "vol_mode": "gt1_only", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("M2b. 거래량 필터 제거 (65점+이평선)", {"use_score": True, "min_score": 65.0, "vol_mode": "none", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("M2c. 거래량 과열상한 (0.8~2.5배)", {"use_score": True, "min_score": 65.0, "vol_mode": "band", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("M3a. 위험 |β|·유동성 중복 제거", {"use_score": True, "min_score": 65.0, "vol_mode": "gt1_reconfirm", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "pure_downside"}),
        ("M3b. 추세지표 눌림목 정합 개편", {"use_score": True, "min_score": 65.0, "vol_mode": "gt1_reconfirm", "fin_mode": "sector", "trend_mode": "pullback_aligned", "risk_mode": "current"}),
        ("M4a. 재무 업종+전체 혼합(N<5폴백)", {"use_score": True, "min_score": 65.0, "vol_mode": "gt1_reconfirm", "fin_mode": "hybrid", "trend_mode": "current", "risk_mode": "current"}),
        ("M4b. 재무 전체비교 + 영업흑자필터", {"use_score": True, "min_score": 65.0, "vol_mode": "gt1_reconfirm", "fin_mode": "market", "require_op_profit": True, "trend_mode": "current", "risk_mode": "current"}),
        ("M5. 진입 완화(돌파+20선지지반등)", {"use_score": True, "min_score": 65.0, "vol_mode": "none", "entry_mode": "cross_or_bounce", "fin_mode": "sector", "trend_mode": "current", "risk_mode": "current"}),
        ("C1. 통합안A (거래량제거+추세/위험/재무개편, 65점)", {"use_score": True, "min_score": 65.0, "vol_mode": "none", "fin_mode": "hybrid", "require_op_profit": True, "trend_mode": "pullback_aligned", "risk_mode": "pure_downside"}),
        ("C2. 통합안B (거래량제거+추세/위험/재무개편, 60점)", {"use_score": True, "min_score": 60.0, "vol_mode": "none", "fin_mode": "hybrid", "require_op_profit": True, "trend_mode": "pullback_aligned", "risk_mode": "pure_downside"}),
        ("C3. 통합안C (과열상한+추세/위험/재무개편, 60점)", {"use_score": True, "min_score": 60.0, "vol_mode": "band", "fin_mode": "hybrid", "require_op_profit": True, "trend_mode": "pullback_aligned", "risk_mode": "pure_downside"}),
    ]

    periods = [
        ("2026 본검산 (2026.04.01~12.18, 2025재무)", "20260401", "20261218", 2025),
        ("2025 독립검증 (2025.04.01~12.30, 2024재무)", "20250401", "20251230", 2024),
    ]

    all_results = {}
    for pname, sd, ed, fyr in periods:
        print(f"\n==================== {pname} ====================")
        pre = precompute_period(universe, indices, ohlcv, financials, sd, ed, fyr)
        avg_elig = sum(len(v) for v in pre["daily_raw"].values()) / max(1, len(pre["daily_raw"]))
        print(f"거래일: {len(pre['sig_days'])}일 | 일평균 적격 종목: {avg_elig:.1f}개")

        # Index buy & hold return over same period
        first_sd = pre["sig_days"][0][0]
        last_td = pre["sig_days"][-1][1]
        for iname, idx_obj in [("KOSPI", pre["idx_kospi"]), ("KOSDAQ", pre["idx_kosdaq"])]:
            i0 = idx_obj["d2i"].get(first_sd)
            i1 = idx_obj["d2i"].get(last_td)
            if i0 is not None and i1 is not None:
                c0 = idx_obj["c"][i0]
                c1 = idx_obj["c"][i1]
                ret_i = (c1 / c0 - 1.0) * 100.0
                pk = c0
                mdd_i = 0.0
                for k in range(i0, i1 + 1):
                    ck = idx_obj["c"][k]
                    if ck > pk:
                        pk = ck
                    dd = (ck / pk - 1.0) * 100.0
                    if dd < mdd_i:
                        mdd_i = dd
                print(f"  [{iname}] 기간 수익률: {ret_i:+.2f}% | MDD: {mdd_i:.2f}%")

        print(f"{'전략명':<44} | {'신호':>5} | {'매수':>4} | {'무매수10d':>7} | {'평균비중':>6} | {'수익률':>8} | {'MDD':>7} | {'승률':>5} | {'Sharpe':>6}")
        print("-" * 118)
        res_map = {}
        for sname, cfg in strategies:
            r = run_strategy(pre, cfg)
            res_map[sname] = r
            print(
                f"{sname:<44} | {r['signals']:>5} | {r['buys']:>4} | {r['zero_10d']:>7} | "
                f"{r['avg_w']:>5.1f}% | {r['cum_ret']:>+7.2f}% | {r['mdd']:>6.2f}% | "
                f"{r['win_rate']:>4.1f}% | {r['sharpe']:>6.2f}"
            )
        all_results[pname] = res_map

    (CACHE_DIR / "backtest_results.json").write_text(json.dumps(all_results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[Done] Completed in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
