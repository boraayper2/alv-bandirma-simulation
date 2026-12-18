"""Reproduce the numerical results of the article from the published data.

    python reproduce.py            # Tables 2-4, thesis comparison, Table 5 (Scenario 9),
                                   # Tables 7-9 and A.1 (energy model in energy/), Table 6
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
    rows, article = [], {"loading": 1.04, "discharge": 1.87, "mixed": 1.34}
    for op in OPS:
        diffs = [res[op][b][i] - THESIS[op][b][i] for b in BERTHS for i in range(8)]
        mae = statistics.mean(abs(d) for d in diffs)
        rows.append([op, f"{mae:.2f}", f"{max(abs(d) for d in diffs):.2f}"])
        check(f"thesis comparison MAE {op}", round(mae, 2), article[op], 0.0051)
        print(f"Section 7.1, {op}: mean absolute difference {mae:.2f} percentage points")
    write_csv("thesis_comparison_all_calls.csv", ["operation", "mean_abs_diff_pp", "max_abs_diff_pp"], rows)


def table_5() -> None:
    """Scenario 9: one ALV and two cranes (simulation/senaryo9.py)."""
    run(SIM / "senaryo9.py")
    res = json.loads((SIM / "senaryo9_sonuclari.json").read_text(encoding="utf-8"))
    rows = []
    for b in BERTHS:
        r, e = res["makale"][b], EXP["table5"][b]
        rows.append([b, r["teu"], f"{r['recorded_h']:.4f}", f"{r['cranes_done_s'] / 3600:.4f}",
                     f"{r['improvement_pct']:.2f}", f"{r['crane_rate_pct']:.2f}"])
        check(f"Table 5 berth {b} improvement", round(r["improvement_pct"], 2), e["improvement"], 0.0051)
        check(f"Table 5 berth {b} crane rate", round(r["crane_rate_pct"], 2), e["crane_rate"], 0.0051)
    write_csv("table5_dual_crane.csv", ["berth", "teu", "recorded_h", "cranes_done_h",
                                         "improvement_pct", "crane_rate_pct"], rows)
    rows, diff = [], {"improvement": [], "crane_rate": []}
    for b in BERTHS:
        r, t = res["tez_olcusu"][b], THESIS["scenario9"][b]
        got = {"improvement": r["improvement_pct"], "crane_rate": r["crane_rate_at_alv_end_pct"]}
        for k in diff:
            diff[k].append(abs(got[k] - t[k]))
        rows.append([b, r["teu"], f"{got['improvement']:.2f}", t["improvement"],
                     f"{got['crane_rate']:.2f}", t["crane_rate"]])
    for k, want in EXP["table5"]["thesis_check_max_abs_diff"].items():
        check(f"Section 7.1 Scenario 9 max difference {k}", round(max(diff[k]), 2), want, 0.0051)
    write_csv("scenario9_thesis_check.csv", ["berth", "teu", "improvement_pct", "thesis_improvement_pct",
                                             "crane_rate_at_alv_end_pct", "thesis_crane_rate_pct"], rows)
    print(f"Table 5: 4 berths written; thesis check max differences "
          f"{max(diff['improvement']):.2f} / {max(diff['crane_rate']):.2f} points")


def energy() -> None:
    """Tables 7-9 and Appendix A: workload-based energy model (energy/energy_model.py)."""
    run(ROOT / "energy" / "energy_model.py")
    read = lambda name: list(csv.DictReader((OUT / name).open(encoding="utf-8")))
    ops = {(r["operation"], r["case"]): r for r in read("energy_by_operation.csv")}
    for op, want in EXP["tables_7_to_9"].items():
        v = ops[(op, "value")]
        teu = float(v["teu"])
        got = {k: float(v[k]) for k in want if k in v}
        got["diesel_ttw_kg_per_teu"] = float(v["diesel_ttw_kg"]) / teu
        got["diesel_wtw_kg_per_teu"] = float(v["diesel_wtw_kg"]) / teu
        got["alv_wtw_kg_per_teu"] = float(v["alv_wtw_kg"]) / teu
        for case in ("low", "high"):
            got[f"energy_ratio_ttw_{case}"] = float(ops[(op, case)]["energy_ratio_ttw"])
            got[f"emission_ratio_wtw_{case}"] = float(ops[(op, case)]["emission_ratio_wtw"])
        for k, w in want.items():
            check(f"Tables 7-9 {op} {k}", got[k], w, 0.0051)
    berths = {(r["operation"], r["berth"]): r for r in read("energy_by_berth.csv")}
    for want in EXP["table_a1"]:
        r = berths[(want["operation"], want["berth"])]
        for k, w in want.items():
            if k not in ("operation", "berth"):
                check(f"Table A.1 {want['operation']} berth {want['berth']} {k}", float(r[k]), w, 0.0051)
    print("Tables 7-9 and A.1: results/energy_by_operation.csv, results/energy_by_berth.csv")


def table_6() -> None:
    run(YARD / "tez_parametreleri_tablo6.py", "200", "4.22")
    res = json.loads((YARD / "tablo6_Lf200_D4.22.json").read_text(encoding="utf-8"))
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
    table_5()
    energy()
    if "--no-yard" not in sys.argv:
        table_6()
    print()
    if failures:
        print(f"{len(failures)} value(s) differ from the article:")
        print("\n".join("  " + f for f in failures))
        sys.exit(1)
    print("All reproduced values match the article.")
