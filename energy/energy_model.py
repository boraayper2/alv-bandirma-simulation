"""Workload-based energy and emissions of the ALV and the conventional system.

The ALV energy is taken from the simulated work of each recorded call instead of a
constant power over the whole operation:

    E_ALV,battery = P_ALV * B + P_idle * (n_ALV * T - B)
    E_ALV,grid    = E_ALV,battery / eta_charge

B is the ALV busy time of the call (pick-up, set-down, laden and empty travel) from the
discrete-event model in Scenario 1, T the recorded net operation time and
n_ALV = ceil(B / T) the number of ALVs needed to keep up with the crane. Because the
energy follows the work, it does not depend on how the work is shared between ALVs
(except for the idle term).

The conventional system keeps the article's method: two trucks and the stacker(s) run
for the whole recorded time. Emissions are given tank-to-wheel (TtW) and
well-to-wheel (WtW); all inputs and their sources are in parameters.json.

Results are written to results/energy_*.csv:
    energy_by_operation.csv   totals per operation type, all recorded calls
    energy_by_berth.csv       the same per berth
Each result is computed for the central inputs and for the low and high cases, which
bound the ALV-to-conventional ratios.

    python energy/energy_model.py
"""
from __future__ import annotations

import copy
import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "simulation"))
import Sim23 as S                              # noqa: E402
import run_simulation_json_batches as R        # noqa: E402

PARAMS = json.loads((ROOT / "energy" / "parameters.json").read_text(encoding="utf-8"))
OUT = ROOT / "results"
OPS = ("loading", "discharge", "mixed")


def value(group: str, key: str, case: str = "value") -> float:
    p = PARAMS[group][key]
    return float(p.get(case, p["value"]))


def busy_seconds(config: dict, teu: int, hours: float) -> dict[str, float]:
    """Simulate one call (Scenario 1, battery charging excluded) and return ALV times in s."""
    p = R.to_params(config)
    p["battery_work_time"] = float("inf")
    p["battery_charge_time"] = 0.0
    p["crane_lift_time"] = hours * 3600.0 / teu
    segs = [S.Segment(s["name"], float(s["distance"]), float(s["v_empty"]), float(s["v_loaded"]))
            for s in config["segments"]]
    fl, _ = S.run_headless(p, segs, False, 1, teu, config["crane"]["buffer_size"])
    st, V = fl["state_times"], S.VehicleState
    travel = st[V.EMPTY_TRAVEL] + st[V.LADEN_TRAVEL]
    handling = st[V.LOADING] + st[V.UNLOADING]
    return {"travel": travel, "handling": handling, "busy": travel + handling}


def collect_calls() -> list[dict]:
    """One record per recorded call (loading, discharge) and per berth average combined call."""
    cfg = json.loads((ROOT / "simulation" / "all_configs.json").read_text(encoding="utf-8"))
    data = json.loads((ROOT / "simulation" / "recorded_operation_batches.json").read_text(encoding="utf-8"))
    calls = []
    for op in ("loading", "discharge"):
        for q in R.QUAYS:
            k = R.quay_key(q)
            base = copy.deepcopy(cfg[op][k])
            for row in data[op][k]:
                b = busy_seconds(base, int(row["teu"]), float(row["time_hours"]))
                calls.append({"operation": op, "berth": q, "teu": int(row["teu"]),
                              "hours": float(row["time_hours"]), **b})
    for q in R.QUAYS:
        k = R.quay_key(q)
        m = data["mixed_average"][k]
        tl, td, e = int(m["load_teu"]), int(m["discharge_teu"]), float(m["time_hours"])
        bl = busy_seconds(copy.deepcopy(cfg["loading"][k]), tl, e * tl / (tl + td))
        bd = busy_seconds(copy.deepcopy(cfg["discharge"][k]), td, e * td / (tl + td))
        calls.append({"operation": "mixed", "berth": q, "teu": tl + td, "hours": e,
                      **{x: bl[x] + bd[x] for x in ("travel", "handling", "busy")}})
    return calls


def call_energy(c: dict, case: str) -> dict[str, float]:
    """Energy and emissions of one call for the central ('value'), 'low' or 'high' case.

    'low' gives the smallest ALV advantage: low diesel use, high ALV losses and idle power.
    'high' gives the largest ALV advantage.
    """
    alv_case = {"value": "value", "low": "high", "high": "low"}[case]
    conv_case = {"value": "value", "low": "low", "high": "high"}[case]
    grid_case = {"value": "value", "low": "high", "high": "low"}[case]

    t = c["hours"]
    b = c["busy"] / 3600.0
    n_alv = max(1, math.ceil(b / t - 1e-9))
    p = value("alv", "power_kw")
    e_bat = p * b + value("alv", "idle_power_kw", alv_case) * (n_alv * t - b)
    e_grid = e_bat / value("alv", "charging_efficiency", alv_case)

    trucks = value("conventional", "trucks") * value("conventional", "truck_l_per_h", conv_case) * t
    if c["operation"] == "loading":
        stackers = value("conventional", "loaded_stacker_l_per_h", conv_case) * t
    elif c["operation"] == "discharge":
        stackers = value("conventional", "empty_stacker_l_per_h", conv_case) * t
    else:
        share = value("conventional", "stacker_share_in_combined")
        stackers = (value("conventional", "loaded_stacker_l_per_h", conv_case)
                    + value("conventional", "empty_stacker_l_per_h", conv_case)) * share * t
    fuel = trucks + stackers
    ttw = value("factors", "diesel_ttw_kgco2e_per_l")
    return {
        "n_alv": n_alv,
        "fuel_l": fuel,
        "diesel_kwh": fuel * value("factors", "diesel_kwh_per_l"),
        "diesel_ttw_kg": fuel * ttw,
        "diesel_wtw_kg": fuel * (ttw + value("factors", "diesel_wtt_kgco2e_per_l")),
        "alv_battery_kwh": e_bat,
        "alv_grid_kwh": e_grid,
        "alv_wtw_kg": e_grid * value("factors", "grid_kgco2e_per_kwh", grid_case),
    }


def summarise(calls: list[dict], case: str) -> dict[str, float]:
    s = {k: 0.0 for k in ("teu", "hours", "busy_h", "travel_h", "handling_h", "fuel_l", "diesel_kwh",
                          "diesel_ttw_kg", "diesel_wtw_kg", "alv_battery_kwh", "alv_grid_kwh", "alv_wtw_kg")}
    s["calls"] = len(calls)
    s["calls_needing_2_alv"] = 0
    for c in calls:
        e = call_energy(c, case)
        s["teu"] += c["teu"]
        s["hours"] += c["hours"]
        s["busy_h"] += c["busy"] / 3600.0
        s["travel_h"] += c["travel"] / 3600.0
        s["handling_h"] += c["handling"] / 3600.0
        s["calls_needing_2_alv"] += e["n_alv"] > 1
        for k in ("fuel_l", "diesel_kwh", "diesel_ttw_kg", "diesel_wtw_kg", "alv_battery_kwh", "alv_grid_kwh", "alv_wtw_kg"):
            s[k] += e[k]
    s["workload_pct"] = 100.0 * s["busy_h"] / s["hours"]
    s["diesel_kwh_per_teu"] = s["diesel_kwh"] / s["teu"]
    s["alv_battery_kwh_per_teu"] = s["alv_battery_kwh"] / s["teu"]
    s["alv_grid_kwh_per_teu"] = s["alv_grid_kwh"] / s["teu"]
    s["energy_ratio_ttw"] = s["diesel_kwh"] / s["alv_battery_kwh"]
    s["energy_ratio_grid"] = s["diesel_kwh"] / s["alv_grid_kwh"]
    s["emission_ratio_wtw"] = s["diesel_wtw_kg"] / s["alv_wtw_kg"]
    return s


COLUMNS = ["calls", "calls_needing_2_alv", "teu", "hours", "busy_h", "workload_pct", "fuel_l", "diesel_kwh",
           "diesel_kwh_per_teu", "diesel_ttw_kg", "diesel_wtw_kg", "alv_battery_kwh", "alv_battery_kwh_per_teu",
           "alv_grid_kwh", "alv_grid_kwh_per_teu", "alv_wtw_kg", "energy_ratio_ttw", "energy_ratio_grid",
           "emission_ratio_wtw"]


def write(name: str, keys: list[str], rows: list[tuple[list, dict]]) -> None:
    OUT.mkdir(exist_ok=True)
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(keys + COLUMNS)
        for key, s in rows:
            w.writerow(key + [f"{s[c]:.2f}" if isinstance(s[c], float) else s[c] for c in COLUMNS])


def main() -> dict:
    calls = collect_calls()
    by_op, by_berth = [], []
    for op in OPS:
        sel = [c for c in calls if c["operation"] == op]
        for case in ("value", "low", "high"):
            by_op.append(([op, case], summarise(sel, case)))
        for q in R.QUAYS:
            by_berth.append(([op, q], summarise([c for c in sel if c["berth"] == q], "value")))
    write("energy_by_operation.csv", ["operation", "case"], by_op)
    write("energy_by_berth.csv", ["operation", "berth"], by_berth)

    print("Workload-based energy (all recorded calls, Scenario 1); ratios = conventional / ALV")
    print(f"{'operation':10} {'workload':>8} {'diesel kWh/TEU':>15} {'ALV kWh/TEU':>12} "
          f"{'energy TtW':>18} {'emissions WtW':>18}")
    res = {}
    for op in OPS:
        v, lo, hi = (s for (k, s) in by_op if k[0] == op)
        res[op] = v
        print(f"{op:10} {v['workload_pct']:7.1f}% {v['diesel_kwh_per_teu']:15.2f} {v['alv_battery_kwh_per_teu']:12.2f} "
              f"{v['energy_ratio_ttw']:5.2f} ({lo['energy_ratio_ttw']:.2f}-{hi['energy_ratio_ttw']:.2f}) "
              f"{v['emission_ratio_wtw']:5.2f} ({lo['emission_ratio_wtw']:.2f}-{hi['emission_ratio_wtw']:.2f})")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
