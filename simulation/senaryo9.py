"""Scenario 9: one ALV serving two mobile harbour cranes during loading (Table 5).

The layout follows the four dual-crane FlexTerm models of the doctoral thesis: the ALV
delivers to one shared buffer (capacity from all_configs.json, 2 containers) and the
buffer releases containers to the two cranes in turn (round robin). Each crane works
190 s per container, the Scenario 9 cycle of the thesis. Vehicle speeds, routes,
handling times, braking rule and battery settings are the Scenario 1 loading inputs.

Article (Table 5): each berth uses its average single-crane loading call
(recorded_operation_batches_tek_vinc.json; TEU rounded to an integer). Charging stops
the ALV during the run (6 min after each complete 45 min of work), and the operation
ends when both cranes have finished the last container.
  improvement = 1 - (time both cranes finish) / (recorded average net duration)
  crane rate  = busy time of both cranes / (2 x time both cranes finish)

Thesis check (Section 7.1): all loading calls (recorded_operation_batches.json) and the
thesis measures, i.e. improvement = 1 - (ALV work + 6 min per full 45 min) / duration,
and crane rates read when the ALV finishes in a run without charging.

Output: senaryo9_sonuclari.json
"""
import json
import math
import os
import statistics
import sys

import simpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import route_motion as motion                 # noqa: E402
import run_simulation_json_batches as R       # noqa: E402

CRANE_CYCLE_S = 190.0
BERTHS = ["No5", "No6", "No7", "No8"]


def travel_time(config, loaded):
    """Time of one laden trip (crane side to stack is reversed for loading) or empty return."""
    f = config["forklift"]
    route = R.to_segments(config)
    if not loaded:
        route.reverse()
    key = "_loaded" if loaded else "_empty"
    m = {p: f[p + key] for p in ("acc", "dec", "max_speed")}
    caps = motion.exit_caps(route, loaded, m, f.get("kinematics", "flexsim"))
    speed = total = 0.0
    for seg, cap in zip(route, caps):
        limit = min(seg.speed_limit(loaded), m["max_speed"])
        phases = motion.segment_phases(seg.distance, speed, limit, cap, m["acc"], m["dec"])
        total += sum(t for t, _, _ in phases)
        speed = phases[-1][2]
    assert abs(speed) < 1e-7, "every trip must end at rest"
    return total


def simulate(n, config, charge=True):
    """One loading call with n containers, one ALV and two cranes sharing one buffer."""
    f, bat = config["forklift"], config["battery"]
    work_limit = bat["battery_work_time_min"] * 60.0
    charge_time = bat["battery_charge_time_min"] * 60.0
    laden, empty = travel_time(config, True), travel_time(config, False)

    env = simpy.Environment()
    buffer = simpy.Store(env, capacity=int(config["crane"]["buffer_size"]))
    cranes = [simpy.Resource(env, capacity=1) for _ in range(2)]
    intervals = [[], []]
    alv = {"work": 0.0, "charge": 0.0, "done": 0.0}

    def crane_job(i, request):
        start = env.now
        yield env.timeout(CRANE_CYCLE_S)
        intervals[i].append((start, env.now))
        cranes[i].release(request)

    def dispatcher():
        for k in range(n):
            i = k % 2                       # round robin between the two cranes
            request = cranes[i].request()
            yield request
            yield buffer.get()
            env.process(crane_job(i, request))

    def vehicle():
        left = work_limit

        def work(duration):
            nonlocal left
            yield env.timeout(duration)
            alv["work"] += duration
            left -= duration
            if charge and left <= 0:        # charge after a complete 45 min of work
                yield env.timeout(charge_time)
                alv["charge"] += charge_time
                left = work_limit

        for k in range(n):
            for duration in (f["load_time"], laden, f["unload_time"]):
                yield from work(duration)
            yield buffer.put(k)
            if k < n - 1:
                yield from work(empty)
        alv["done"] = env.now

    env.process(dispatcher())
    env.process(vehicle())
    env.run()
    end = max(b for group in intervals for _, b in group)
    busy = sum(b - a for group in intervals for a, b in group)
    at_alv_end = sum(max(0.0, min(b, alv["done"]) - a) for group in intervals for a, b in group)
    return {"laden_s": laden, "empty_s": empty, "alv_work_s": alv["work"], "alv_charge_s": alv["charge"],
            "alv_done_s": alv["done"], "cranes_done_s": end,
            "crane_rate_pct": 100.0 * busy / (2.0 * end),
            "crane_rate_at_alv_end_pct": 100.0 * at_alv_end / (2.0 * alv["done"])}


def average_call(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}
    for b in BERTHS:
        calls = data["loading"][b]
        out[b] = (round(statistics.mean(c["teu"] for c in calls)),
                  statistics.mean(c["time_hours"] for c in calls), len(calls))
    return out


def main():
    os.chdir(HERE)
    configs = json.load(open("all_configs.json", encoding="utf-8"))["loading"]
    article, thesis = {}, {}
    for b, (n, hours, calls) in average_call("recorded_operation_batches_tek_vinc.json").items():
        r = simulate(n, configs[b])
        article[b[2:]] = {"calls": calls, "teu": n, "recorded_h": hours, **r,
                          "improvement_pct": 100.0 * (1.0 - r["cranes_done_s"] / (hours * 3600.0))}
    for b, (n, hours, calls) in average_call("recorded_operation_batches.json").items():
        r = simulate(n, configs[b], charge=False)
        work = r["alv_work_s"]
        work += configs[b]["battery"]["battery_charge_time_min"] * 60.0 * math.floor(
            work / (configs[b]["battery"]["battery_work_time_min"] * 60.0))
        thesis[b[2:]] = {"calls": calls, "teu": n, "recorded_h": hours, "alv_work_with_charge_s": work,
                         "improvement_pct": 100.0 * (1.0 - work / (hours * 3600.0)),
                         "crane_rate_at_alv_end_pct": r["crane_rate_at_alv_end_pct"]}
    with open("senaryo9_sonuclari.json", "w", encoding="utf-8") as fh:
        json.dump({"makale": article, "tez_olcusu": thesis}, fh, indent=2)
    for b, r in article.items():
        print(f"Berth {b}: {r['teu']} TEU, {r['recorded_h']:.4f} h recorded, cranes done "
              f"{r['cranes_done_s'] / 3600:.4f} h, improvement {r['improvement_pct']:.2f}%, "
              f"crane rate {r['crane_rate_pct']:.2f}%")


if __name__ == "__main__":
    main()
