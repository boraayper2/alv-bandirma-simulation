from __future__ import annotations

import copy
import csv
import json
import math
from enum import Enum
from pathlib import Path

import simpy


BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "all_configs.json"
BATCH_FILE = BASE_DIR / "simulation_operation_batches.json"
OUTPUT_DIR = BASE_DIR / "simulation_json_results"
QUAYS = [5, 6, 7, 8]
SCENARIOS = list(range(1, 9))

REFERENCES = {
    "loading": {
        5: [59.79, 47.35, 57.25, 56.00, 54.56, 59.79, 69.00, 61.69],
        6: [58.76, 45.19, 54.94, 53.39, 53.86, 58.76, 69.24, 58.90],
        7: [69.80, 58.79, 66.78, 65.29, 63.58, 69.80, 83.88, 72.06],
        8: [79.04, 65.83, 75.80, 77.85, 74.40, 79.04, 89.29, 86.54],
    },
    "discharge": {
        5: [131.5, 111.2, 125.1, 125.0, 124.12, 131.5, 153.93, 158.31],
        6: [116.7, 99.18, 112.8, 106.9, 104.84, 116.7, 134.27, 133.92],
        7: [107.5, 86.01, 102.5, 99.62, 98.61, 107.5, 128.5, 122.24],
        8: [73.81, 51.02, 65.05, 63.45, 64.85, 73.81, 96.42, 73.89],
    },
    "mixed": {
        5: [103.10, 85.93, 97.44, 95.90, 94.02, 103.16, 120.39, 112.57],
        6: [75.11, 62.34, 70.30, 67.48, 67.98, 75.11, 87.88, 81.52],
        7: [83.62, 68.55, 79.98, 77.99, 75.29, 83.62, 98.63, 91.22],
        8: [59.25, 47.41, 55.04, 55.56, 54.34, 59.25, 72.13, 63.87],
    },
}


class VehicleState(Enum):
    IDLE = "idle"
    LOADING = "loading"
    LADEN_TRAVEL = "laden travelling"
    UNLOADING = "unloading"
    WAITING_CRANE = "waiting for crane"
    EMPTY_TRAVEL = "empty travelling"
    CHARGING = "charging"


class Segment:
    def __init__(self, name, distance, speed_limit_empty, speed_limit_loaded):
        self.name = name
        self.distance = float(distance)
        self.speed_limit_empty = float(speed_limit_empty)
        self.speed_limit_loaded = float(speed_limit_loaded)

    def speed_limit(self, loaded):
        return self.speed_limit_loaded if loaded else self.speed_limit_empty


class Crane:
    def __init__(self, env, params, buffer, num_containers):
        self.env = env
        self.params = params
        self.buffer = buffer
        self.num_containers = num_containers
        self.completed_lifts = 0
        self.total_busy_time = 0.0
        self.total_idle_time = 0.0
        self.completion_time = 0.0
        self.completion_event = env.event()
        self.lifts_within_fl = 0
        self._fl_done_time = None

    def run_process(self):
        for _ in range(self.num_containers):
            wait_start = self.env.now
            yield self.buffer.get(1)
            waited = self.env.now - wait_start
            if waited > 0.001:
                self.total_idle_time += waited
            lift_time = self.params["crane_lift_time"]
            yield self.env.timeout(lift_time)
            self.completed_lifts += 1
            self.total_busy_time += lift_time
            self.completion_time = self.env.now
            if self._fl_done_time is None or self.env.now <= self._fl_done_time:
                self.lifts_within_fl += 1
            if self.completed_lifts >= self.num_containers:
                self.completion_event.succeed()

    def get_statistics(self):
        return {
            "completed_lifts": self.completed_lifts,
            "total_busy_time": self.total_busy_time,
            "total_idle_time": self.total_idle_time,
            "completion_time": self.completion_time,
        }


class Forklift:
    def __init__(
        self,
        env,
        params,
        route_to_crane,
        route_to_yard,
        buffer,
        charger_resource=None,
        num_containers=10,
    ):
        self.env = env
        self.params = params
        self.route_to_crane = route_to_crane
        self.route_to_yard = route_to_yard
        self.buffer = buffer
        self.charger_resource = charger_resource
        self.num_containers = num_containers
        self.state = VehicleState.IDLE
        self.last_state_change_time = env.now
        self.state_times = {state: 0.0 for state in VehicleState}
        self.speed = 0.0
        self.loaded = False
        self.completed_cycles = 0
        self.distance_laden = 0.0
        self.distance_empty = 0.0
        self.work_time_limit = params["battery_work_time"]
        self.charge_time = params["battery_charge_time"]
        self.work_time_remaining = self.work_time_limit
        self.sim_end_event = env.event()
        self.completion_time = 0.0

    def set_state(self, new_state):
        now = self.env.now
        self.state_times[self.state] += now - self.last_state_change_time
        self.state = new_state
        self.last_state_change_time = now

    def finalize_state_times(self):
        now = self.env.now
        self.state_times[self.state] += now - self.last_state_change_time
        self.last_state_change_time = now

    def get_motion_params(self, loaded):
        if loaded:
            return {
                "max_speed": self.params["max_speed_loaded"],
                "acc": self.params["acc_loaded"],
                "dec": self.params["dec_loaded"],
            }
        return {
            "max_speed": self.params["max_speed_empty"],
            "acc": self.params["acc_empty"],
            "dec": self.params["dec_empty"],
        }

    def compute_segment_time(self, distance, v_in, v_allowed, v_out_target, acc, dec):
        distance = max(float(distance), 0.0)
        v_in = max(float(v_in), 0.0)
        v_allowed = max(float(v_allowed), 0.0)
        v_out_target = max(float(v_out_target), 0.0)
        acc = max(float(acc), 1e-9)
        dec = max(float(dec), 1e-9)
        if distance <= 0:
            return 0.0, v_in
        peak_square = (
            2.0 * distance * acc * dec
            + dec * v_in ** 2
            + acc * v_out_target ** 2
        ) / (acc + dec)
        v_peak_reachable = math.sqrt(max(peak_square, 0.0))
        v_peak = min(v_peak_reachable, v_allowed)
        v_out_eff = min(v_out_target, v_peak)
        d_acc = max((v_peak ** 2 - v_in ** 2) / (2.0 * acc), 0.0)
        d_dec = max((v_peak ** 2 - v_out_eff ** 2) / (2.0 * dec), 0.0)
        d_const = max(distance - d_acc - d_dec, 0.0)
        t_acc = max((v_peak - v_in) / acc, 0.0)
        t_dec = max((v_peak - v_out_eff) / dec, 0.0)
        t_const = d_const / v_peak if v_peak > 1e-9 else 0.0
        total_t = t_acc + t_const + t_dec
        d_remaining = max(distance - d_acc - d_const, 0.0)
        if d_dec <= d_remaining + 1e-9:
            v_end = v_out_eff
        else:
            v_end = math.sqrt(max(v_peak ** 2 - 2.0 * dec * d_remaining, 0.0))
        return total_t, v_end

    def consume_work_time(self, duration):
        self.work_time_remaining -= duration

    def charge_if_needed(self):
        if self.work_time_remaining > 0:
            return
        if self.charger_resource is not None:
            with self.charger_resource.request() as request:
                yield request
                self.set_state(VehicleState.CHARGING)
                yield self.env.timeout(self.charge_time)
        else:
            self.set_state(VehicleState.CHARGING)
            yield self.env.timeout(self.charge_time)
        self.work_time_remaining = self.work_time_limit
        self.set_state(VehicleState.IDLE)

    def travel_route(self, route, loaded):
        motion = self.get_motion_params(loaded)
        travel_state = VehicleState.LADEN_TRAVEL if loaded else VehicleState.EMPTY_TRAVEL
        self.set_state(travel_state)
        for local_index, segment in enumerate(route):
            current_limit = min(segment.speed_limit(loaded), motion["max_speed"])
            if local_index < len(route) - 1:
                next_limit = min(
                    route[local_index + 1].speed_limit(loaded),
                    motion["max_speed"],
                )
            else:
                next_limit = 0.0
            travel_time, v_end = self.compute_segment_time(
                segment.distance,
                self.speed,
                current_limit,
                next_limit,
                motion["acc"],
                motion["dec"],
            )
            yield self.env.timeout(travel_time)
            self.speed = v_end
            self.consume_work_time(travel_time)
            if loaded:
                self.distance_laden += segment.distance
            else:
                self.distance_empty += segment.distance
            if self.work_time_remaining <= 0:
                self.speed = 0.0
                yield self.env.process(self.charge_if_needed())
                self.set_state(travel_state)
        self.speed = 0.0

    def cycle_process(self, num_containers):
        self.set_state(VehicleState.IDLE)
        for index in range(num_containers):
            self.loaded = False
            self.set_state(VehicleState.IDLE)
            self.set_state(VehicleState.LOADING)
            yield self.env.timeout(self.params["load_time"])
            self.consume_work_time(self.params["load_time"])
            self.loaded = True
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())
            yield self.env.process(self.travel_route(self.route_to_crane, loaded=True))
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())
            self.set_state(VehicleState.UNLOADING)
            yield self.env.timeout(self.params["unload_time"])
            self.consume_work_time(self.params["unload_time"])
            self.loaded = False
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())
            self.set_state(VehicleState.WAITING_CRANE)
            yield self.buffer.put(1)
            if index == num_containers - 1:
                self.completed_cycles += 1
                self.completion_time = self.env.now
                self.sim_end_event.succeed()
                break
            yield self.env.process(self.travel_route(self.route_to_yard, loaded=False))
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())
            self.completed_cycles += 1
        self.set_state(VehicleState.IDLE)

    def get_statistics(self):
        self.finalize_state_times()
        total_time = sum(self.state_times.values())
        idle_time = self.state_times[VehicleState.IDLE]
        charging_time = self.state_times[VehicleState.CHARGING]
        waiting_crane_time = self.state_times[VehicleState.WAITING_CRANE]
        productive_time = (
            self.state_times[VehicleState.LOADING]
            + self.state_times[VehicleState.UNLOADING]
            + self.state_times[VehicleState.LADEN_TRAVEL]
            + self.state_times[VehicleState.EMPTY_TRAVEL]
        )
        return {
            "state_times": self.state_times.copy(),
            "total_time": total_time,
            "idle_time": idle_time,
            "charging_time": charging_time,
            "waiting_crane_time": waiting_crane_time,
            "productive_time": productive_time,
            "completed_cycles": self.completed_cycles,
            "completion_time": self.completion_time,
            "distance_laden": self.distance_laden,
            "distance_empty": self.distance_empty,
        }


def compute_uralv(forklift_stats):
    state_times = forklift_stats["state_times"]
    loading = state_times[VehicleState.LOADING]
    laden_travel = state_times[VehicleState.LADEN_TRAVEL]
    unloading = state_times[VehicleState.UNLOADING]
    empty_travel = state_times[VehicleState.EMPTY_TRAVEL]
    charging = forklift_stats["charging_time"]
    forklift_completion = forklift_stats["completion_time"]
    alv_no = loading + laden_travel + unloading + empty_travel
    alv_with = alv_no + charging
    denom_with = forklift_completion
    denom_no = (
        forklift_completion - charging
        if forklift_completion > charging
        else forklift_completion
    )
    uralv_with = alv_with / denom_with * 100.0 if denom_with > 0 else 0.0
    uralv_no = alv_no / denom_no * 100.0 if denom_no > 0 else 0.0
    return alv_with, alv_no, denom_with, denom_no, uralv_with, uralv_no


def run_headless(
    params,
    route_to_crane,
    battery_enabled,
    num_chargers,
    num_containers,
    buffer_size,
):
    env = simpy.Environment()
    buffer = simpy.Container(env, capacity=buffer_size, init=0)
    charger = simpy.Resource(env, capacity=num_chargers) if battery_enabled else None
    route_to_yard = [
        Segment(
            f"{segment.name}_ret",
            segment.distance,
            segment.speed_limit_empty,
            segment.speed_limit_loaded,
        )
        for segment in reversed(route_to_crane)
    ]
    crane = Crane(
        env=env,
        params=params,
        buffer=buffer,
        num_containers=num_containers,
    )
    forklift = Forklift(
        env=env,
        params=params,
        route_to_crane=route_to_crane,
        route_to_yard=route_to_yard,
        buffer=buffer,
        charger_resource=charger,
        num_containers=num_containers,
    )
    env.process(forklift.cycle_process(num_containers))
    env.process(crane.run_process())

    def wait_end():
        yield forklift.sim_end_event
        crane._fl_done_time = env.now

    env.process(wait_end())
    try:
        env.run()
    except Exception:
        pass
    return forklift.get_statistics(), crane.get_statistics()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def quay_key(quay: int) -> str:
    return f"No{quay}"


def to_params(config: dict) -> dict:
    forklift = config["forklift"]
    battery = config["battery"]
    crane = config["crane"]
    return {
        "max_speed_empty": forklift["max_speed_empty"],
        "max_speed_loaded": forklift["max_speed_loaded"],
        "acc_empty": forklift["acc_empty"],
        "acc_loaded": forklift["acc_loaded"],
        "dec_empty": forklift["dec_empty"],
        "dec_loaded": forklift["dec_loaded"],
        "load_time": forklift["load_time"],
        "unload_time": forklift["unload_time"],
        "battery_work_time": battery["battery_work_time_min"] * 60.0,
        "battery_charge_time": battery["battery_charge_time_min"] * 60.0,
        "crane_lift_time": crane["crane_lift_time"],
        "kinematics": forklift.get("kinematics", "anticipate"),
    }


def to_segments(config: dict) -> list:
    return [
        Segment(
            segment["name"],
            segment["distance"],
            segment["v_empty"],
            segment["v_loaded"],
        )
        for segment in config["segments"]
    ]


def reduce_maneuver_area(config: dict) -> None:
    """Scenario 4, as in the thesis FlexTerm Scenario 4 models (5noyuk4, 5notahs4, 6notahs4).

    Every maneuvering segment (2.5 m/s both ways) of 18 m or more is shortened by 9 m and the
    9 m is added to the nearest high-speed segment of the same route (the longer one on a tie),
    so the route length is unchanged.
    """
    segments = config["segments"]
    fast = [
        i for i, segment in enumerate(segments)
        if float(segment["v_empty"]) > 4.0 or float(segment["v_loaded"]) > 4.0
    ]
    if not fast:
        return
    for i, segment in enumerate(segments):
        slow = float(segment["v_empty"]) <= 2.5 + 1e-9 and float(segment["v_loaded"]) <= 2.5 + 1e-9
        if slow and float(segment["distance"]) >= 18.0 - 1e-9:
            segment["distance"] = f"{float(segment['distance']) - 9.0:g}"
            j = min(fast, key=lambda k: (abs(k - i), -float(segments[k]["distance"])))
            segments[j]["distance"] = f"{float(segments[j]['distance']) + 9.0:g}"


def set_maneuver_speed(config: dict, speed: float) -> None:
    for segment in config["segments"]:
        if float(segment["v_empty"]) <= 2.5 + 1e-9:
            segment["v_empty"] = f"{speed:g}"
        if float(segment["v_loaded"]) <= 2.5 + 1e-9:
            segment["v_loaded"] = f"{speed:g}"


def reduce_travel_speeds(config: dict, factor: float) -> None:
    forklift = config["forklift"]
    forklift["max_speed_empty"] *= factor
    forklift["max_speed_loaded"] *= factor
    for segment in config["segments"]:
        if float(segment["v_empty"]) > 2.5 + 1e-9:
            segment["v_empty"] = f"{float(segment['v_empty']) * factor:g}"
        if float(segment["v_loaded"]) > 2.5 + 1e-9:
            segment["v_loaded"] = f"{float(segment['v_loaded']) * factor:g}"


def apply_loading_scenario(base_config: dict, scenario: int) -> dict:
    config = copy.deepcopy(base_config)
    forklift = config["forklift"]
    if scenario == 1:
        return config
    if scenario == 2:
        forklift["load_time"] = 20.0
        forklift["unload_time"] = 20.0
    elif scenario == 3:
        forklift["acc_empty"] = 2.0
        forklift["acc_loaded"] = 2.0
        forklift["dec_empty"] = 2.0
        forklift["dec_loaded"] = 2.0
    elif scenario == 4:
        reduce_maneuver_area(config)
    elif scenario == 5:
        set_maneuver_speed(config, 4.0)
    elif scenario == 6:
        config["crane"]["buffer_size"] = 30
    elif scenario == 7:
        forklift["load_time"] = 50.0
        forklift["unload_time"] = 30.0
    elif scenario == 8:
        reduce_travel_speeds(config, 0.75)
    else:
        raise ValueError(f"Unknown scenario: {scenario}")
    return config


def apply_discharge_scenario(base_config: dict, scenario: int) -> dict:
    config = copy.deepcopy(base_config)
    forklift = config["forklift"]
    if scenario == 1:
        return config
    if scenario == 2:
        forklift["load_time"] = 5.0
        forklift["unload_time"] = 5.0
    elif scenario == 3:
        forklift["acc_empty"] = 2.0
        forklift["acc_loaded"] = 2.0
        forklift["dec_empty"] = 2.0
        forklift["dec_loaded"] = 2.0
    elif scenario == 4:
        reduce_maneuver_area(config)
    elif scenario == 5:
        set_maneuver_speed(config, 4.0)
    elif scenario == 6:
        config["crane"]["buffer_size"] = 30
    elif scenario == 7:
        forklift["load_time"] = 30.0
        forklift["unload_time"] = 20.0
    elif scenario == 8:
        reduce_travel_speeds(config, 0.75)
    else:
        raise ValueError(f"Unknown scenario: {scenario}")
    return config


def run_operation(config: dict, teu: int, hours: float) -> dict[str, float]:
    if teu <= 0 or hours <= 0:
        crane_time = hours * 3600.0
        return {
            "alv_with": 0.0,
            "mix_condition": 0.0,
            "crane_denominator": crane_time,
            "forklift_completion": 0.0,
            "crane_completion": crane_time,
            "sim_crane_completion": 0.0,
        }
    params = to_params(config)
    battery = config["battery"]
    battery_enabled = battery["enabled"]
    if not battery_enabled:
        params["battery_work_time"] = float("inf")
        params["battery_charge_time"] = 0.0
    params["crane_lift_time"] = hours * 3600.0 / teu
    forklift_stats, crane_stats = run_headless(
        params,
        to_segments(config),
        battery_enabled,
        battery.get("num_chargers", 1),
        teu,
        config["crane"]["buffer_size"],
    )
    crane_time = hours * 3600.0
    forklift_completion = forklift_stats["completion_time"]
    sim_crane_completion = crane_stats["completion_time"]
    alv_with = compute_uralv(forklift_stats)[0]
    alv_later_than_crane = forklift_completion > crane_time
    return {
        "alv_with": alv_with,
        "mix_condition": forklift_completion if alv_later_than_crane else alv_with,
        "crane_denominator": crane_time,
        "forklift_completion": forklift_completion,
        "crane_completion": crane_time,
        "sim_crane_completion": sim_crane_completion,
    }


def run_loading_batch(config: dict, rows: list[dict]) -> float:
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        result = run_operation(config, int(row["teu"]), float(row["time_hours"]))
        numerator += result["alv_with"]
        denominator += result["crane_denominator"]
    return numerator / denominator * 100.0 if denominator > 0 else 0.0


def run_discharge_batch(config: dict, rows: list[dict]) -> float:
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        result = run_operation(config, int(row["teu"]), float(row["time_hours"]))
        numerator += result["mix_condition"]
        denominator += result["crane_denominator"]
    return numerator / denominator * 100.0 if denominator > 0 else 0.0


def mixed_operation_hours(row: dict) -> float:
    if "operation_time_hours" in row:
        return float(row["operation_time_hours"])
    if "real_time_hours" in row:
        return float(row["real_time_hours"])
    raise ValueError("Mixed rows must contain operation_time_hours or real_time_hours.")


def equivalent_mix_crane_cycle(rows: list[dict]) -> float:
    total_teu = sum(int(row["load_teu"]) + int(row["discharge_teu"]) for row in rows)
    total_hours = sum(mixed_operation_hours(row) for row in rows)
    return total_hours * 3600.0 / total_teu if total_teu > 0 else 0.0


def run_mixed_batch(
    loading_config: dict,
    discharge_config: dict,
    rows: list[dict],
    equivalent_cycle: float,
) -> float:
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        load_teu = int(row["load_teu"])
        discharge_teu = int(row["discharge_teu"])
        if load_teu > 0:
            loading_result = run_operation(
                loading_config,
                load_teu,
                float(row["load_time_hours"]),
            )
            numerator += loading_result["alv_with"]
        if discharge_teu > 0:
            discharge_result = run_operation(
                discharge_config,
                discharge_teu,
                float(row["discharge_time_hours"]),
            )
            numerator += discharge_result["mix_condition"]
        denominator += (load_teu + discharge_teu) * equivalent_cycle
    return numerator / denominator * 100.0 if denominator > 0 else 0.0


def build_tables(configs: dict, batches: dict) -> dict[str, dict[int, list[float]]]:
    tables = {
        "loading": {quay: [] for quay in QUAYS},
        "discharge": {quay: [] for quay in QUAYS},
        "mixed": {quay: [] for quay in QUAYS},
    }
    for quay in QUAYS:
        key = quay_key(quay)
        equivalent_cycle = equivalent_mix_crane_cycle(batches["mixed"][key])
        for scenario in SCENARIOS:
            loading_config = apply_loading_scenario(configs["loading"][key], scenario)
            discharge_config = apply_discharge_scenario(configs["discharge"][key], scenario)
            tables["loading"][quay].append(
                run_loading_batch(loading_config, batches["loading"][key])
            )
            tables["discharge"][quay].append(
                run_discharge_batch(discharge_config, batches["discharge"][key])
            )
            tables["mixed"][quay].append(
                run_mixed_batch(
                    loading_config,
                    discharge_config,
                    batches["mixed"][key],
                    equivalent_cycle,
                )
            )
    return tables


def build_differences(tables: dict[str, dict[int, list[float]]]) -> dict[str, dict[int, list[float]]]:
    differences = {}
    for table_name, table in tables.items():
        differences[table_name] = {}
        for quay in QUAYS:
            differences[table_name][quay] = [
                value - target
                for value, target in zip(table[quay], REFERENCES[table_name][quay])
            ]
    return differences


def error_metrics(values: list[float], targets: list[float]) -> dict[str, float]:
    errors = [value - target for value, target in zip(values, targets)]
    return {
        "mae": sum(abs(error) for error in errors) / len(errors),
        "rmse": math.sqrt(sum(error * error for error in errors) / len(errors)),
        "bias": sum(errors) / len(errors),
        "max_abs_error": max(abs(error) for error in errors),
    }


def build_metrics(tables: dict[str, dict[int, list[float]]]) -> dict[str, dict[str, dict[str, float]]]:
    metrics = {}
    for table_name, table in tables.items():
        metrics[table_name] = {}
        all_values = []
        all_targets = []
        for quay in QUAYS:
            values = table[quay]
            targets = REFERENCES[table_name][quay]
            metrics[table_name][quay_key(quay)] = error_metrics(values, targets)
            all_values.extend(values)
            all_targets.extend(targets)
        metrics[table_name]["overall"] = error_metrics(all_values, all_targets)
    return metrics


def serializable_table(table: dict[int, list[float]]) -> dict[str, list[float]]:
    return {
        quay_key(quay): [round(value, 6) for value in table[quay]]
        for quay in QUAYS
    }


def serializable_results(
    tables: dict[str, dict[int, list[float]]],
    differences: dict[str, dict[int, list[float]]],
    metrics: dict[str, dict[str, dict[str, float]]],
) -> dict:
    return {
        "tables": {
            name: serializable_table(table)
            for name, table in tables.items()
        },
        "differences": {
            name: serializable_table(table)
            for name, table in differences.items()
        },
        "metrics": metrics,
    }


def write_table_csv(path: Path, table: dict[int, list[float]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["quay", *[f"scenario_{scenario}" for scenario in SCENARIOS]])
        for quay in QUAYS:
            writer.writerow([quay_key(quay), *[f"{value:.2f}" for value in table[quay]]])


def write_metric_csv(path: Path, metrics: dict[str, dict[str, dict[str, float]]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["table", "quay", "mae", "rmse", "bias", "max_abs_error"])
        for table_name, table_metrics in metrics.items():
            for quay, values in table_metrics.items():
                writer.writerow([
                    table_name,
                    quay,
                    f"{values['mae']:.4f}",
                    f"{values['rmse']:.4f}",
                    f"{values['bias']:.4f}",
                    f"{values['max_abs_error']:.4f}",
                ])


def write_outputs(
    tables: dict[str, dict[int, list[float]]],
    differences: dict[str, dict[int, list[float]]],
    metrics: dict[str, dict[str, dict[str, float]]],
) -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)
    for table_name, table in tables.items():
        write_table_csv(OUTPUT_DIR / f"{table_name}_values.csv", table)
        write_table_csv(OUTPUT_DIR / f"{table_name}_differences.csv", differences[table_name])
    write_metric_csv(OUTPUT_DIR / "error_metrics.csv", metrics)
    payload = serializable_results(tables, differences, metrics)
    (OUTPUT_DIR / "all_results.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=True),
        encoding="utf-8",
    )


def print_table(title: str, table: dict[int, list[float]]) -> None:
    print()
    print(title)
    print(",".join(["quay", *[f"scenario_{scenario}" for scenario in SCENARIOS]]))
    for quay in QUAYS:
        print(",".join([quay_key(quay), *[f"{value:.2f}" for value in table[quay]]]))


def main() -> None:
    configs = read_json(CONFIG_FILE)
    batches = read_json(BATCH_FILE)
    tables = build_tables(configs, batches)
    differences = build_differences(tables)
    metrics = build_metrics(tables)
    write_outputs(tables, differences, metrics)
    for table_name in ["loading", "discharge", "mixed"]:
        print_table(f"{table_name}_values", tables[table_name])
        print_table(f"{table_name}_differences", differences[table_name])
    print()
    print(f"output_dir,{OUTPUT_DIR}")


if __name__ == "__main__":
    main()
