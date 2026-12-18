"""Validate each ALV motion phase, then optionally write the reference stop audit CSV."""
import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "simulation"
sys.path.insert(0, str(ROOT))
import run_simulation_json_batches as batches
from route_motion import exit_caps, segment_phases, segment_time


def check_leg(route, loaded, motion, mode):
    caps = exit_caps(route, loaded, motion, mode)
    v = 0.0
    elapsed = 0.0
    a, b = motion["acc"], motion["dec"]
    for i, (seg, cap) in enumerate(zip(route, caps)):
        limit = min(seg.speed_limit(loaded), motion["max_speed"])
        if i == len(route) - 1:
            last_entry = v
            stop = v * v / (2 * b)
        length = 0.0
        for dt, u, w in segment_phases(seg.distance, v, limit, cap, a, b):
            assert dt > 0 and min(u, w) >= 0 and abs(v - u) < 1e-8
            assert -b * dt - 1e-8 <= w - u <= a * dt + 1e-8
            if mode == "anticipate" and seg.distance:
                assert max(u, w) <= limit + 1e-8
            length += dt * (u + w) / 2
            elapsed += dt
            v = w
        assert abs(length - seg.distance) < 1e-7
        assert v <= cap + 1e-7
    assert v < 1e-7
    return elapsed, [seg.distance, round(last_entry, 6), round(stop, 6), round(max(0, stop - seg.distance), 6)]


def check_work(cfg, legs):
    """Equation 4 counts one fewer empty return than laden trips per phase."""
    import Sim23

    params = batches.to_params(cfg)
    handling = params["load_time"] + params["unload_time"]
    for n in (1, 3):
        travel = n * legs["loaded"] + (n - 1) * legs["empty"]
        for engine in (Sim23, batches):
            stats, _ = engine.run_headless(params, batches.to_segments(cfg), False, 1,
                                           n, cfg["crane"]["buffer_size"])
            times, states = stats["state_times"], engine.VehicleState
            observed = sum(times[s] for s in (states.EMPTY_TRAVEL, states.LADEN_TRAVEL,
                                               states.LOADING, states.UNLOADING))
            assert math.isclose(observed, travel + n * handling, abs_tol=1e-7)


def audit():
    cfgs = json.loads((ROOT / "all_configs.json").read_text(encoding="utf-8-sig"))
    rows = []
    for op, apply in (("loading", batches.apply_loading_scenario),
                      ("discharge", batches.apply_discharge_scenario)):
        for quay, base in cfgs[op].items():
            for scenario in range(1, 9):
                cfg = apply(base, scenario)
                legs = {}
                for state in ("empty", "loaded"):
                    loaded = state == "loaded"
                    route = batches.to_segments(cfg)
                    if not loaded:
                        route.reverse()
                    motion = {k: cfg["forklift"][k + "_" + state] for k in ("acc", "dec", "max_speed")}
                    check_leg(route, loaded, motion, "anticipate")
                    legs[state], result = check_leg(route, loaded, motion, "flexsim")
                    rows.append([op, quay, scenario, state, *result])
                check_work(cfg, legs)
    return rows


def edge_cases():
    # Braking at 1.55 m/s² from 8.33 m/s cannot end within 9 m.
    t, v = segment_time(9, 8.33, 2.5, 0, .64, 1.55)
    assert math.isclose(v, math.sqrt(8.33**2 - 2 * 1.55 * 9))
    assert math.isclose(t * (8.33 + v) / 2, 9)
    assert segment_time(0, 2, 2, 0, .64, 1.55) == (0, 2)
    assert segment_time(9, 4.625, 2.5, 0, 2, 2)[1] == 0
    # The final stop requires several segments, including a zero-length link.
    route = [batches.Segment(str(i), d, 8.33, 8.33) for i, d in enumerate([100, 3, 0, 2, 1])]
    for mode in ("flexsim", "anticipate"):
        _, r = check_leg(route, True, dict(acc=.64, dec=1.55, max_speed=8.33), mode)
        assert abs(r[2] - 1) < 1e-7
    assert math.isclose(segment_time(40, 2.5, 6, 2.5, .64, 1.55)[0], 8.920320900537634)
    assert math.isclose(segment_time(40, 2.5, 6, 2.5, 2, 2)[0], 7.6875)


if __name__ == "__main__":
    edge_cases()
    rows = audit()
    assert len(rows) == 128
    if len(sys.argv) > 1:
        with Path(sys.argv[1]).open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["operation", "quay", "scenario", "load", "last_length_m",
                             "entry_speed_m_s", "stop_distance_m", "excess_m"])
            writer.writerows(rows)
    print(f"{len(rows)} routes in each mode, {sum(row[-1] > 1e-6 for row in rows)} overruns")
    print(f"Equation 4 passed for {len(rows) // 2} configurations, 2 batch sizes and 2 engines.")
