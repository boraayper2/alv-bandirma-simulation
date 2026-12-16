"""Reproduce the numerical results of the article from the published data.

    python reproduce.py            # Tables 2-4, thesis comparison, Tables 7-9, Table 6,
                                   # and the workload-based energy model (energy/)
    python reproduce.py --no-yard  # skip the yard search (Table 6), which takes a few minutes

Results are written to results/ as CSV files and compared with the values printed in
the article (expected/article_tables.json). The script exits with status 1 if any value
differs by more than the rounding of the article.
"""
from __future__ import annotations

import csv
import json
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SIM = ROOT / "simulation"
YARD = ROOT / "yard_optimization"
OUT = ROOT / "results"
EXP = json.loads((ROOT / "expected" / "article_tables.json").read_text(encoding="utf-8"))
THESIS = json.loads((ROOT / "expected" / "thesis_printed_uralv.json").read_text(encoding="utf-8"))
OPS = {"loading": "Table 2 (loading)", "discharge": "Table 3 (unloading)", "mixed": "Table 4 (combined)"}
BERTHS = ["5", "6", "7", "8"]
failures: list[str] = []


def run(script: Path, *args: str) -> None:
    print(f"\n>>> {script.relative_to(ROOT)} {' '.join(args)}", flush=True)
    subprocess.run([sys.executable, str(script), *args], cwd=script.parent, check=True,
                   stdout=subprocess.DEVNULL)


def check(label: str, got: float, want: float, tol: float) -> None:
    if abs(got - want) > tol:
        failures.append(f"{label}: computed {got:.4f}, article {want}")


def write_csv(name: str, header: list[str], rows: list[list]) -> None:
    OUT.mkdir(exist_ok=True)
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def tables_2_to_4() -> None:
    run(SIM / "tek_vinc_hesap.py")
    res = json.loads((SIM / "tek_vinc_sonuclari.json").read_text(encoding="utf-8"))["makale"]
    for op, title in OPS.items():
        rows = []
        for b in BERTHS:
            vals = res[op][b]
            rows.append([b] + [f"{v:.2f}" for v in vals])
            for s, (v, e) in enumerate(zip(vals, EXP[op][b]), 1):
                check(f"{title} berth {b} S{s}", round(v, 2), e, 0.0051)
        write_csv(f"{op}_uralv_single_crane.csv", ["berth"] + [f"S{i}" for i in range(1, 9)], rows)
        print(f"{title}: 32 values written")


def thesis_comparison() -> None:
    run(SIM / "tez_yontemi_karsilastirma.py")
    res = json.loads((SIM / "tez_yontemi_sonuclari.json").read_text(encoding="utf-8"))["makale"]
    rows, article = [], {"loading": 1.10, "discharge": 2.15, "mixed": 1.55}
    for op in OPS:
        diffs = [res[op][b][i] - THESIS[op][b][i] for b in BERTHS for i in range(8)]
        mae = statistics.mean(abs(d) for d in diffs)
        rows.append([op, f"{mae:.2f}", f"{max(abs(d) for d in diffs):.2f}"])
        check(f"thesis comparison MAE {op}", round(mae, 2), article[op], 0.0051)
        print(f"Section 7.1, {op}: mean absolute difference {mae:.2f} percentage points")
    write_csv("thesis_comparison_all_calls.csv", ["operation", "mean_abs_diff_pp", "max_abs_diff_pp"], rows)


def energy() -> None:
    data = json.loads((SIM / "recorded_operation_batches.json").read_text(encoding="utf-8"))
    hours = {op: round(statistics.mean(statistics.mean(c["time_hours"] for c in calls)
                                       for calls in data[op].values()), 2)
             for op in ("loading", "discharge")}
    hours["mixed"] = round(statistics.mean(m["time_hours"] for m in data["mixed_average"].values()), 2)
    truck, loaded, empty = 5.66, 15.16, 12.00          # L/h
    kwh_per_l, co2_per_l, p_alv = 10.56, 2.659, 90.77  # kWh/L, kgCO2e/L, kW
    fuel = {"loading": round(2 * truck * hours["loading"], 2) + round(loaded * hours["loading"], 2),
            "discharge": round(2 * truck * hours["discharge"], 2) + round(empty * hours["discharge"], 2),
            "mixed": round(2 * truck * hours["mixed"], 2) + round(loaded * hours["mixed"] / 2, 2)
            + round(empty * hours["mixed"] / 2, 2)}
    want = {"loading": (3.29, 87.12, 919.99, 231.65, 298.63), "discharge": (3.70, 86.28, 911.12, 229.42, 335.85),
            "mixed": (8.57, 213.39, 2253.40, 567.40, 777.90)}
    rows = []
    for op, (h, f, e, c, a) in want.items():
        got = (hours[op], round(fuel[op], 2), round(fuel[op] * kwh_per_l, 2), round(fuel[op] * co2_per_l, 2),
               round(p_alv * hours[op], 2))
        rows.append([op, *got, f"{got[2] / got[4]:.2f}"])
        for name, g, w in zip(("hours", "fuel_L", "diesel_kWh", "kgCO2e", "alv_kWh"), got, (h, f, e, c, a)):
            check(f"energy {op} {name}", g, w, 0.0051)
    write_csv("energy_tables_7_to_9.csv",
              ["operation", "hours", "fuel_L", "diesel_kWh", "diesel_kgCO2e", "alv_kWh", "reduction_factor"], rows)
    print("Tables 7-9: energy and emissions written")


def energy_workload() -> None:
    """Workload-based energy model; reported, not checked (it is not yet in the article)."""
    run(ROOT / "energy" / "energy_model.py")
    print("Workload-based energy: results/energy_by_operation.csv, results/energy_by_berth.csv")


def table_6() -> None:
    run(YARD / "tez_parametreleri_tablo6.py", "200", "4.2")
    res = json.loads((YARD / "tablo6_Lf200_D4.2.json").read_text(encoding="utf-8"))
    rows = []
    for r, e in zip(res, EXP["table6"]):
        rows.append([r["aralik"], f"{r['alfa']:.2f}", r["N"], f"{r['a']:.3f}", f"{r['b']:.3f}", f"{r['x']:.3f}"])
        check(f"Table 6 {r['aralik']} containers", r["N"], e["containers"], 0)
        check(f"Table 6 {r['aralik']} angle", round(r["alfa"], 2), e["angle"], 0.0051)
    write_csv("table6_yard_ground_slots_per_block.csv", ["interval_deg", "angle_deg", "ground_slots", "a_m", "b_m", "x_m"], rows)
    print("Table 6: 9 intervals written")


if __name__ == "__main__":
    thesis_comparison()   # also writes tez_yontemi_sonuclari.json, read by tek_vinc_hesap.py
    tables_2_to_4()
    energy()
    energy_workload()
    if "--no-yard" not in sys.argv:
        table_6()
    print()
    if failures:
        print(f"{len(failures)} value(s) differ from the article:")
        print("\n".join("  " + f for f in failures))
        sys.exit(1)
    print("All reproduced values match the article.")
