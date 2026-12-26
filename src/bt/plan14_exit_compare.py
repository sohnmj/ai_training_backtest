"""Compare the saved plan-14 cases with one additional exit on leader-only entries."""
import csv
import inspect
import json
from collections import Counter
from hashlib import sha256
from statistics import median

from bt.config import ROOT
from bt.plan14_compare import (
    CROSS_CHECK,
    PERIODS,
    WINDOW,
    comparisons,
    kospi_regimes,
    load_cross_check,
    summarize,
)

REFERENCE = ROOT / "results" / "14차_주도주_비교"
OUTPUT = ROOT / "results" / "14차_주도주_조정청산"
SIDES = ("baseline", "leader", "leader_exit")
CORRECTION = "조정·하락전환"


def leader_exit_runner(engine, baseline, regimes):
    """Keep the external cross-check engine read-only and extend its pending-exit branch."""
    run = engine.run_strategy
    source = inspect.getsource(run)
    replacements = [
        (
            "    series = pre[\"series\"]",
            "    correction_exits = []\n    series = pre[\"series\"]",
        ),
        (
            "                \"pending_exit\": False,",
            "                \"pending_exit\": False,\n"
            "                \"leader_only\": not baseline[sd][code][\"cross_up\"],\n"
            "                \"entry_date\": td,",
        ),
        (
            "                if ma60_t is not None and cl < ma60_t:\n"
            "                    pos[\"pending_exit\"] = True",
            "                if ma60_t is not None and cl < ma60_t:\n"
            "                    pos[\"pending_exit\"] = True\n"
            "                elif (pos[\"leader_only\"] and regimes[td] == CORRECTION\n"
            "                      and s[\"ma20\"][ti] is not None and cl < s[\"ma20\"][ti]):\n"
            "                    pos[\"pending_exit\"] = True\n"
            "                    pos[\"correction_signal\"] = td",
        ),
        (
            "                exit_p = s[\"o\"][ti]",
            "                exit_p = s[\"o\"][ti]\n"
            "                if \"correction_signal\" in pos:\n"
            "                    correction_exits.append({\n"
            "                        \"code\": code, \"buy\": pos[\"entry_date\"],\n"
            "                        \"signal\": pos[\"correction_signal\"], \"sell\": td,\n"
            "                        \"shares\": pos[\"qty\"], \"price\": exit_p,\n"
            "                    })",
        ),
        (
            "        \"signals\": sig_count_total,",
            "        \"correction_exits\": correction_exits,\n"
            "        \"pending_correction_exits\": sum(\"correction_signal\" in pos for pos in positions.values()),\n"
            "        \"signals\": sig_count_total,",
        ),
    ]
    for old, new in replacements:
        if source.count(old) != 1:
            raise RuntimeError(f"Cross-check engine changed at {old.strip()!r}")
        source = source.replace(old, new, 1)
    namespace = dict(vars(engine), baseline=baseline, regimes=regimes, CORRECTION=CORRECTION)
    exec(compile(source, f"{engine.__file__} [correction exit]", "exec"), namespace)
    return namespace[run.__name__]


def write_csv(name, rows):
    with (OUTPUT / name).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    with (REFERENCE / "10거래일_구간.csv").open(encoding="utf-8-sig", newline="") as file:
        reference_rows = list(csv.DictReader(file))
    saved = json.loads((REFERENCE / "성과.json").read_text(encoding="utf-8"))
    engine = load_cross_check()
    paths = [ROOT.parent / "CODEX" / "backtest" / "run_backtest.py"]
    paths.extend(engine.CACHE_DIR / name for name in ("universe.json", "indices.json", "ohlcv.json", "financials.json"))
    current_hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths}
    if current_hashes != saved["input_sha256"]:
        raise RuntimeError("The previous comparison used different inputs.")

    source = engine.load_data()
    original_score = engine.score_day
    regimes = kospi_regimes(engine.precompute_series(source[1]["KOSPI"]))
    windows, audit = [], []
    continuous = {}
    config = {**CROSS_CHECK, "vol_mode": "none"}
    for year, start, end, financial_year, _ in PERIODS:
        engine.score_day = original_score
        pre = engine.precompute_period(*source, start, end, financial_year)
        baseline, leader, scores, _ = comparisons(engine, pre, regimes)
        table_scores = {id(table[day]): score for table in (baseline, leader) for day, score in scores.items()}

        def common_scores(eligible, config):
            score = table_scores.get(id(eligible))
            return original_score(eligible, config) if score is None else score

        engine.score_day = common_scores
        with_exit = leader_exit_runner(engine, baseline, regimes)
        variants = (
            ("baseline", baseline, engine.run_strategy),
            ("leader", leader, engine.run_strategy),
            ("leader_exit", leader, with_exit),
        )
        continuous[year] = {
            name: run({**pre, "daily_raw": signals}, config) for name, signals, run in variants
        }
        start_index = {date: i for i, (_, date) in enumerate(pre["sig_days"])}
        for reference in (row for row in reference_rows if row["year"] == year):
            start_at = start_index[reference["start"]]
            days = pre["sig_days"][start_at:start_at + WINDOW]
            if len(days) != WINDOW or days[-1][1] != reference["end"]:
                raise RuntimeError(f"Reference window differs: {reference['start']}")
            row = reference.copy()
            row["strong_signal_days"] = int(row["strong_signal_days"])
            row["nonoverlap"] = int(row["nonoverlap"])
            results = {
                name: run({**pre, "daily_raw": signals, "sig_days": days}, config)
                for name, signals, run in variants
            }
            for name, result in results.items():
                row[f"{name}_return_pct"] = result["cum_ret"]
                row[f"{name}_mdd_pct"] = -result["mdd"]
                row[f"{name}_buys"] = result["buys"]
                if name != "leader_exit":
                    for metric in ("return_pct", "mdd_pct", "buys"):
                        key = f"{name}_{metric}"
                        if row[key] != float(reference[key]):
                            raise RuntimeError(f"Previous result differs: {reference['start']} {key}")
            exit_result = results["leader_exit"]
            events = exit_result["correction_exits"]
            row["correction_exit_fills"] = len(events)
            row["pending_correction_exits"] = exit_result["pending_correction_exits"]
            if not events:
                for metric in ("return_pct", "mdd_pct", "buys"):
                    assert row[f"leader_{metric}"] == row[f"leader_exit_{metric}"]
            for event in events:
                assert regimes[event["signal"]] == CORRECTION and event["buy"] <= event["signal"] < event["sell"]
                audit.append({"year": year, "window_start": row["start"], "window_end": row["end"], **event})
            windows.append(row)
        print(f"{year}: both original cases exactly reproduced across the saved windows.", flush=True)

    groups = {"전체": windows, "비중첩": [row for row in windows if row["nonoverlap"]]}
    groups.update({year: [row for row in windows if row["year"] == year] for year, *_ in PERIODS})
    summaries, effect = {}, {}
    for group, rows in groups.items():
        summaries[group] = {name: summarize(rows, name) for name in SIDES}
        diffs = [row["leader_exit_return_pct"] - row["leader_return_pct"] for row in rows]
        counts = Counter(1 if diff > 1e-9 else -1 if diff < -1e-9 else 0 for diff in diffs)
        effect[group] = {
            "triggered_windows": sum(row["correction_exit_fills"] > 0 for row in rows),
            "exit_fills": sum(row["correction_exit_fills"] for row in rows),
            "pending_at_end": sum(row["pending_correction_exits"] for row in rows),
            "ahead": counts[1], "behind": counts[-1], "tie": counts[0],
            "paired_median_pp": median(diffs),
        }

    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_csv("10거래일_구간.csv", windows)
    if audit:
        write_csv("추가_청산_체결.csv", audit)
    result = {"fresh_windows": summaries, "exit_effect": effect, "continuous": continuous, "input_sha256": current_hashes}
    (OUTPUT / "성과.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(effect, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
