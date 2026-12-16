"""
Forklift – Crane Discrete Event Simulation  (Animasyonlu + Batch)

Animasyon icin sim_animation.py dosyasi ayni klasorde olmali.

Degisiklikler (bu versiyon - 23):
- Batch hesap cekirdegi batch_all_runner.py ile senkronize edildi.
- Sim22.py korunarak bu dosya Sim23.py olarak ayrildi.
- Batch JSON ciktilari ve GUI Batch tablosu ayni ortak hesap fonksiyonunu kullanir.
- URALV formülü FlexSim ile uyumlu hale getirildi (v07):
    alv_no   = loading + laden_travel + unloading + empty_travel  (tam dovgu dongusu)
    alv_with = alv_no + charging
    URALV w/ charge  = alv_with / fl_comp
    URALV w/o charge = alv_no   / (fl_comp - charging)
  empty_travel (bos donus) ALV pay'ina dahil edildi — forklift donus suresinde de
  aktif gorev dongusu icindedir. Payda = fl_comp (gercek forklift operasyon suresi).
- alv_no   = loading + laden_travel + unloading + empty_travel
- alv_with = alv_no + charging
- Batch weighted-average URALV: sum(alv) / sum(fl_comp)
- Konsolidasyon weighted-average hesabi guncellendi
- show_results() (Sonuclar tabi) URALV hesabi guncellendi
- Batch tabina "Inputlari CSV Kaydet" butonu eklendi
- Konsolidasyon tab sonuc tablosu Batch tabi ile ayni yapiya getirildi (12 sutun)
- Konsolidasyon ORTALAMA satirinda FL Comp ve Crane Comp artik ortalama gosteriyor
- Batch sonuc tablosuna "Mix Cond." sutunu eklendi (col 5)
"""

import sys
import math
import json
from enum import Enum

import simpy
from PyQt5.QtWidgets import (
    QComboBox,
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QGroupBox, QLabel, QDoubleSpinBox, QSpinBox, QPushButton,
    QTextEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QMessageBox, QTabWidget, QGridLayout, QFileDialog, QCheckBox,
    QProgressBar
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor

from sim_animation import AnimationWidget

# ============================================================
# MODEL
# ============================================================

class VehicleState(Enum):
    IDLE          = "idle"
    LOADING       = "loading"
    LADEN_TRAVEL  = "laden travelling"
    UNLOADING     = "unloading"
    WAITING_CRANE = "waiting for crane"
    EMPTY_TRAVEL  = "empty travelling"
    CHARGING      = "charging"

class Segment:
    def __init__(self, name, distance, speed_limit_empty, speed_limit_loaded):
        self.name               = name
        self.distance           = float(distance)
        self.speed_limit_empty  = float(speed_limit_empty)
        self.speed_limit_loaded = float(speed_limit_loaded)

    def speed_limit(self, loaded):
        return self.speed_limit_loaded if loaded else self.speed_limit_empty

# ============================================================
# CRANE
# ============================================================

class Crane:
    def __init__(self, env, name, params, buffer, num_containers,
                 log_callback=None, anim_callback=None):
        self.env             = env
        self.name            = name
        self.params          = params
        self.buffer          = buffer
        self.num_containers  = num_containers
        self.log_callback    = log_callback
        self.anim_callback   = anim_callback
        self.completed_lifts    = 0
        self.total_busy_time    = 0.0
        self.total_idle_time    = 0.0
        self.busy               = False
        self.completion_time    = 0.0
        self.completion_event   = env.event()
        self.lifts_within_fl    = 0
        self._fl_done_time      = None

    def log(self, msg):
        text = f"[{self.env.now:10.2f} s] {self.name}: {msg}"
        if self.log_callback:
            self.log_callback(text)

    def _notify(self):
        if self.anim_callback:
            self.anim_callback()

    def run_process(self):
        for i in range(self.num_containers):
            self.busy = False
            self._notify()
            wait_start = self.env.now
            yield self.buffer.get(1)
            waited = self.env.now - wait_start
            if waited > 0.001:
                self.total_idle_time += waited
                self.log(f"Waited for buffer: {waited:.2f} s")
            self.busy = True
            lift_time = self.params["crane_lift_time"]
            self.log(f"Lift started ({lift_time:.1f} s) [buffer={self.buffer.level}]")
            self._notify()
            yield self.env.timeout(lift_time)
            self.completed_lifts += 1
            self.total_busy_time += lift_time
            self.busy = False
            self.completion_time = self.env.now
            if self._fl_done_time is None or self.env.now <= self._fl_done_time:
                self.lifts_within_fl += 1
            self._notify()
            self.log(f"Lift completed [total={self.completed_lifts}]")
            if self.completed_lifts >= self.num_containers:
                self.completion_event.succeed()

    def get_statistics(self):
        return {
            "completed_lifts":      self.completed_lifts,
            "lifts_within_fl_time": self.lifts_within_fl,
            "total_busy_time":      self.total_busy_time,
            "total_idle_time":      self.total_idle_time,
            "completion_time":      self.completion_time,
        }

# ============================================================
# FORKLIFT
# ============================================================

class Forklift:
    def __init__(self, env, name, params, route_to_crane, route_to_yard,
                 buffer, charger_resource=None, log_callback=None,
                 anim_callback=None, num_containers=10):
        self.env              = env
        self.name             = name
        self.params           = params
        self.route_to_crane   = route_to_crane
        self.route_to_yard    = route_to_yard
        self.buffer           = buffer
        self.charger_resource = charger_resource
        self.log_callback     = log_callback
        self.anim_callback    = anim_callback
        self.num_containers   = num_containers

        self.state                  = VehicleState.IDLE
        self.last_state_change_time = env.now
        self.state_times            = {s: 0.0 for s in VehicleState}

        self.speed            = 0.0
        self.loaded           = False
        self.current_segment  = -1
        self.segment_frac     = 0.0
        self.stack_remaining  = num_containers

        self.completed_cycles = 0
        self.distance_laden   = 0.0
        self.distance_empty   = 0.0

        self.work_time_limit     = params["battery_work_time"]
        self.charge_time         = params["battery_charge_time"]
        self.work_time_remaining = self.work_time_limit

        self.sim_end_event        = env.event()
        self.completion_time      = 0.0

    def log(self, msg):
        text = f"[{self.env.now:10.2f} s] {self.name}: {msg}"
        if self.log_callback:
            self.log_callback(text)

    def _notify(self):
        if self.anim_callback:
            self.anim_callback()

    def set_state(self, new_state):
        now = self.env.now
        self.state_times[self.state] += now - self.last_state_change_time
        self.state                    = new_state
        self.last_state_change_time   = now
        self.log(f"STATE -> {new_state.value}")
        self._notify()

    def finalize_state_times(self):
        now = self.env.now
        self.state_times[self.state] += now - self.last_state_change_time
        self.last_state_change_time   = now

    def get_motion_params(self, loaded):
        if loaded:
            return {"max_speed": self.params["max_speed_loaded"],
                    "acc": self.params["acc_loaded"],
                    "dec": self.params["dec_loaded"]}
        return {"max_speed": self.params["max_speed_empty"],
                "acc": self.params["acc_empty"],
                "dec": self.params["dec_empty"]}

    def compute_segment_time(self, distance, v_in, v_allowed, v_out_target, acc, dec):
        if self.params.get("kinematics", "anticipate") == "flexsim":
            return self.compute_segment_time_flexsim(distance, v_in, v_allowed, v_out_target, acc, dec)
        distance = max(float(distance), 0.0)
        v_in = max(float(v_in), 0.0)
        v_allowed = max(float(v_allowed), 0.0)
        v_out_target = max(float(v_out_target), 0.0)
        acc = max(float(acc), 1e-9)
        dec = max(float(dec), 1e-9)

        if distance <= 0:
            return 0.0, v_in

        vp2 = (
            2.0 * distance * acc * dec
            + dec * v_in ** 2
            + acc * v_out_target ** 2
        ) / (acc + dec)

        v_peak_reachable = math.sqrt(max(vp2, 0.0))
        v_peak = min(v_peak_reachable, v_allowed)
        v_out_eff = min(v_out_target, v_peak)

        d_acc = max((v_peak ** 2 - v_in ** 2) / (2.0 * acc), 0.0)
        d_dec_needed = max((v_peak ** 2 - v_out_eff ** 2) / (2.0 * dec), 0.0)
        d_const = max(distance - d_acc - d_dec_needed, 0.0)

        t_acc = max((v_peak - v_in) / acc, 0.0)
        t_dec = max((v_peak - v_out_eff) / dec, 0.0)
        t_const = d_const / v_peak if v_peak > 1e-9 else 0.0

        total_t = t_acc + t_const + t_dec

        d_remaining_for_dec = max(distance - d_acc - d_const, 0.0)
        if d_dec_needed <= d_remaining_for_dec + 1e-9:
            v_end = v_out_eff
        else:
            v_end = math.sqrt(max(v_peak ** 2 - 2.0 * dec * d_remaining_for_dec, 0.0))

        return total_t, v_end

    @staticmethod
    def _edge_speed_change(distance, v_in, v_limit, acc, dec):
        """Segmente girdikten sonra v_in'den v_limit'e gecis (once ivme/fren, sonra sabit hiz)."""
        if v_in < v_limit:
            d_acc = (v_limit ** 2 - v_in ** 2) / (2.0 * acc)
            if d_acc >= distance:
                v_end = math.sqrt(v_in ** 2 + 2.0 * acc * distance)
                return (v_end - v_in) / acc, v_end
            return (v_limit - v_in) / acc + (distance - d_acc) / v_limit, v_limit
        if v_in > v_limit:
            d_dec = (v_in ** 2 - v_limit ** 2) / (2.0 * dec)
            if d_dec >= distance:
                v_end = math.sqrt(max(v_in ** 2 - 2.0 * dec * distance, 0.0))
                return (v_in - v_end) / dec, v_end
            return (v_in - v_limit) / dec + (distance - d_dec) / v_limit, v_limit
        return distance / v_limit, v_limit

    def compute_segment_time_flexsim(self, distance, v_in, v_allowed, v_out_target, acc, dec):
        """FlexSim/FlexTerm ag gezgini kinematigi.

        Hiz siniri degisince hiz, yeni segmente GIRDIKTEN sonra degismeye baslar (onceden
        frenleme yok). Yalniz rotanin sonundaki durus (v_out_target = 0) onceden planlanir.
        """
        distance = max(float(distance), 0.0)
        v_in = max(float(v_in), 0.0)
        v_allowed = max(float(v_allowed), 1e-9)
        acc = max(float(acc), 1e-9)
        dec = max(float(dec), 1e-9)
        if distance <= 0:
            return 0.0, v_in
        if v_out_target > 1e-9:
            return self._edge_speed_change(distance, v_in, v_allowed, acc, dec)

        # son segment: varista durulacak
        t, v, d = 0.0, v_in, distance
        if v > v_allowed:
            d_dec = min((v ** 2 - v_allowed ** 2) / (2.0 * dec), d)
            dt, v = self._edge_speed_change(d_dec, v, v_allowed, acc, dec)
            t += dt
            d -= d_dec
        if v * v / (2.0 * dec) >= d:          # yalniz fren mesafesi kaldi
            return t + v / dec, 0.0
        v_peak = min(v_allowed, math.sqrt((2.0 * d * acc * dec + dec * v * v) / (acc + dec)))
        v_peak = max(v_peak, v)
        d_acc = (v_peak ** 2 - v ** 2) / (2.0 * acc)
        d_dec = v_peak ** 2 / (2.0 * dec)
        t += (v_peak - v) / acc + max(d - d_acc - d_dec, 0.0) / v_peak + v_peak / dec
        return t, 0.0

    def consume_work_time(self, duration):
        self.work_time_remaining -= duration

    def charge_if_needed(self):
        if self.work_time_remaining > 0:
            return
        self.log("Work time expired; charging required")
        if self.charger_resource is not None:
            with self.charger_resource.request() as req:
                yield req
                self.set_state(VehicleState.CHARGING)
                self.log(f"Charging started ({self.charge_time:.1f} s)")
                yield self.env.timeout(self.charge_time)
                self.log("Charging completed")
        else:
            self.set_state(VehicleState.CHARGING)
            self.log(f"Charging started ({self.charge_time:.1f} s)")
            yield self.env.timeout(self.charge_time)
            self.log("Charging completed")
        self.work_time_remaining = self.work_time_limit
        self.set_state(VehicleState.IDLE)

    def travel_route(self, route, loaded):
        motion = self.get_motion_params(loaded)
        travel_state = VehicleState.LADEN_TRAVEL if loaded else VehicleState.EMPTY_TRAVEL
        self.set_state(travel_state)

        if not loaded:
            seg_indices = list(range(len(route) - 1, -1, -1))
        else:
            seg_indices = list(range(len(route)))

        for local_i, seg in enumerate(route):
            seg_idx = seg_indices[local_i]
            self.current_segment = seg_idx
            self.segment_frac = 0.0
            self._notify()

            current_limit = min(seg.speed_limit(loaded), motion["max_speed"])
            next_limit = (
                min(route[local_i + 1].speed_limit(loaded), motion["max_speed"])
                if local_i < len(route) - 1 else 0.0
            )
            t, v_end = self.compute_segment_time(
                seg.distance, self.speed, current_limit, next_limit,
                motion["acc"], motion["dec"]
            )
            self.log(
                f"{seg.name} | {'LOADED' if loaded else 'EMPTY'} | "
                f"dist={seg.distance:.1f}m | v_in={self.speed:.2f}m/s | "
                f"limit={current_limit:.2f}m/s | next_limit={next_limit:.2f}m/s | "
                f"v_end={v_end:.2f}m/s | t={t:.2f}s"
            )

            if self.anim_callback is not None:
                _v_in = self.speed
                _v_end = v_end
                _acc = motion["acc"]
                _dec = motion["dec"]

                vp2 = (
                              2.0 * seg.distance * _acc * _dec
                              + _dec * _v_in ** 2
                              + _acc * _v_end ** 2
                      ) / (_acc + _dec)
                _v_peak = min(math.sqrt(max(vp2, 0.0)), current_limit)

                t_acc = max((_v_peak - _v_in) / _acc, 0.0)
                t_dec = max((_v_peak - _v_end) / _dec, 0.0)
                t_const = max(t - t_acc - t_dec, 0.0)

                def _instant_speed(elapsed, t_acc=t_acc, t_const=t_const,
                                   v_in=_v_in, v_peak=_v_peak, v_end=_v_end,
                                   acc=_acc, dec=_dec):
                    if elapsed <= t_acc:
                        return v_in + acc * elapsed
                    elif elapsed <= t_acc + t_const:
                        return v_peak
                    else:
                        return max(v_peak - dec * (elapsed - t_acc - t_const), 0.0)

                steps = max(6, int(t / 0.4))
                dt_step = t / steps
                elapsed = 0.0
                for _ in range(steps):
                    yield self.env.timeout(dt_step)
                    elapsed += dt_step
                    self.segment_frac = min(elapsed / t, 1.0)
                    self.speed = _instant_speed(elapsed)
                    self._notify()

                self.speed = v_end
                self.segment_frac = 1.0
                self._notify()
            else:
                yield self.env.timeout(t)
                self.speed = v_end
                self.segment_frac = 1.0

            self.consume_work_time(t)
            if loaded:
                self.distance_laden += seg.distance
            else:
                self.distance_empty += seg.distance

            if self.work_time_remaining <= 0:
                self.speed = 0.0
                self.current_segment = -1
                self._notify()
                yield self.env.process(self.charge_if_needed())
                self.set_state(travel_state)

        self.speed = 0.0
        self.current_segment = -1
        self._notify()

    def cycle_process(self, num_containers):
        self.set_state(VehicleState.IDLE)

        for i in range(num_containers):
            self.loaded = False
            self.set_state(VehicleState.IDLE)
            self.log(f"--- Container cycle {i+1} started ---")

            self.set_state(VehicleState.LOADING)
            self.log("Loading started")
            yield self.env.timeout(self.params["load_time"])
            self.consume_work_time(self.params["load_time"])
            self.stack_remaining = max(0, self.stack_remaining - 1)
            self.loaded = True
            self.log("Loading completed")
            self._notify()
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())

            yield self.env.process(self.travel_route(self.route_to_crane, loaded=True))
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())

            self.set_state(VehicleState.UNLOADING)
            self.log("Unloading started")
            yield self.env.timeout(self.params["unload_time"])
            self.consume_work_time(self.params["unload_time"])
            self.loaded = False
            self.log("Unloading completed")
            self._notify()
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())

            self.set_state(VehicleState.WAITING_CRANE)
            buf_wait_start = self.env.now
            yield self.buffer.put(1)
            buf_waited = self.env.now - buf_wait_start
            if buf_waited > 0.001:
                self.log(f"Buffer was full; waited {buf_waited:.2f} s")
            else:
                self.log(f"Container placed in buffer [buffer={self.buffer.level}]")
            self._notify()
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())

            if i == num_containers - 1:
                self.log("*** Last container placed in buffer. ALV task completed. ***")
                self.completed_cycles += 1
                self.completion_time = self.env.now
                self.sim_end_event.succeed()
                break

            yield self.env.process(self.travel_route(self.route_to_yard, loaded=False))
            if self.work_time_remaining <= 0:
                yield self.env.process(self.charge_if_needed())

            self.completed_cycles += 1
            self.log(f"Cycle {i+1} completed.")

        self.set_state(VehicleState.IDLE)

    def get_statistics(self):
        self.finalize_state_times()
        total_time = sum(self.state_times.values())
        idle_time = self.state_times[VehicleState.IDLE]
        charging_time = self.state_times[VehicleState.CHARGING]
        waiting_crane_t = self.state_times[VehicleState.WAITING_CRANE]

        productive_time = (
            self.state_times[VehicleState.LOADING]
            + self.state_times[VehicleState.UNLOADING]
            + self.state_times[VehicleState.LADEN_TRAVEL]
            + self.state_times[VehicleState.EMPTY_TRAVEL]
        )

        non_productive_time = idle_time + charging_time + waiting_crane_t
        gross_util      = ((total_time - idle_time) / total_time) if total_time > 0 else 0.0
        alv_util        = (productive_time / total_time) if total_time > 0 else 0.0
        productive_util = (productive_time / total_time) if total_time > 0 else 0.0

        return {
            "state_times":          self.state_times.copy(),
            "total_time":           total_time,
            "idle_time":            idle_time,
            "charging_time":        charging_time,
            "waiting_crane_time":   waiting_crane_t,
            "non_productive_time":  non_productive_time,
            "productive_time":      productive_time,
            "gross_utilization":    gross_util,
            "alv_utilization":      alv_util,
            "productive_utilization": productive_util,
            "completed_cycles":     self.completed_cycles,
            "completion_time":      self.completion_time,
            "distance_laden":       self.distance_laden,
            "distance_empty":       self.distance_empty,
            "distance_total":       self.distance_laden + self.distance_empty,
        }


# ============================================================
# URALV HESAP YARDIMCISI
# ============================================================

def compute_uralv(fl_stats):
    """
    FlexSim uyumlu formül (v07):
        alv_no   = loading + laden_travel + unloading + empty_travel
        alv_with = alv_no + charging

        URALV w/ charge  = alv_with / fl_comp
        URALV w/o charge = alv_no   / (fl_comp - charging)

    Payda = forklift'in gerçek operasyon süresi (fl_comp).
    empty_travel (boş dönüş) pay'a dahil edilir — forklift dönüş süresinde de
    görev döngüsünde olduğu kabul edilir (vinç bekleme/boşta ≠ aktif döngü).

    Döndürür:
        alv_with   : pay (w/ charge)
        alv_no     : pay (w/o charge)
        denom_with : payda (w/ charge)  = fl_comp
        denom_no   : payda (w/o charge) = fl_comp - charging
        uralv_with : yüzde (w/ charge)
        uralv_no   : yüzde (w/o charge)
    """
    st           = fl_stats["state_times"]
    loading      = st[VehicleState.LOADING]
    laden_travel = st[VehicleState.LADEN_TRAVEL]
    unloading    = st[VehicleState.UNLOADING]
    empty_travel = st[VehicleState.EMPTY_TRAVEL]
    charging     = fl_stats["charging_time"]
    fl_comp      = fl_stats["completion_time"]

    alv_no   = loading + laden_travel + unloading + empty_travel
    alv_with = alv_no + charging

    denom_with = fl_comp
    denom_no   = fl_comp - charging if fl_comp > charging else fl_comp

    uralv_with = (alv_with / denom_with * 100.0) if denom_with > 0 else 0.0
    uralv_no   = (alv_no   / denom_no   * 100.0) if denom_no   > 0 else 0.0

    return alv_with, alv_no, denom_with, denom_no, uralv_with, uralv_no


# ============================================================
# HEADLESS RUNNER  (Batch icin)
# ============================================================

def run_headless(params, route_to_crane, battery_enabled, num_chargers,
                 num_containers, buffer_size):
    env    = simpy.Environment()
    buffer = simpy.Container(env, capacity=buffer_size, init=0)
    charger = simpy.Resource(env, capacity=num_chargers) if battery_enabled else None

    route_to_yard = [
        Segment(seg.name + "_ret", seg.distance,
                seg.speed_limit_empty, seg.speed_limit_loaded)
        for seg in reversed(route_to_crane)
    ]

    crane = Crane(
        env=env, name="Crane", params=params,
        buffer=buffer, num_containers=num_containers,
    )
    forklift = Forklift(
        env=env, name="Forklift", params=params,
        route_to_crane=route_to_crane, route_to_yard=route_to_yard,
        buffer=buffer, charger_resource=charger,
        num_containers=num_containers,
    )

    env.process(forklift.cycle_process(num_containers))
    env.process(crane.run_process())

    def _wait_end():
        yield forklift.sim_end_event
        crane._fl_done_time = env.now
    env.process(_wait_end())

    try:
        env.run()
    except Exception:
        pass

    return forklift.get_statistics(), crane.get_statistics()


# ============================================================
# BATCH CORE  (batch_all_runner.py ile senkron)
# ============================================================

def compute_batch_results(rihtim_adi, base_params, route_to_crane,
                          battery_enabled, num_chargers, buffer_size,
                          seferler, progress_callback=None):
    """
    GUI ve headless batch icin ortak hesap cekirdegi.

    batch_all_runner.py'deki run_batch() ile ayni ana metrikleri uretir:
        - weighted URALV = sum(alv_with) / sum(crane completion)
        - AKUO = sum(fl_comp) / sum(gercek_sure)
        - mix_cond = AKUO varsa fl_comp, yoksa alv_with
    """
    params = dict(base_params)
    if not battery_enabled:
        params["battery_work_time"]   = float("inf")
        params["battery_charge_time"] = 0.0

    sum_uralv_with_num = 0.0
    sum_uralv_with_den = 0.0
    sum_uralv_no_num   = 0.0
    sum_uralv_no_den   = 0.0
    crane_util_values  = []
    total_teu          = 0
    total_fl_comp_akuo = 0.0
    total_gercek_s     = 0.0
    total_crane_cycle  = 0.0
    total_crane_comp   = 0.0
    total_fl_comp_sim  = 0.0
    total_mix_cond     = 0.0
    sefer_kayitlari    = []
    gui_rows           = []

    for idx, (teu, sure_saat) in enumerate(seferler):
        crane_lift_time = (sure_saat * 3600.0) / teu
        p = dict(params)
        p["crane_lift_time"] = crane_lift_time

        fl_stats, cr_stats = run_headless(
            p, route_to_crane, battery_enabled, num_chargers,
            teu, buffer_size
        )

        crane_comp    = cr_stats["completion_time"]
        fl_comp       = fl_stats["completion_time"]
        crane_busy    = cr_stats["total_busy_time"]
        gercek_sure_s = sure_saat * 3600.0

        akuo_flag = fl_comp > gercek_sure_s
        akuo_val  = fl_comp / gercek_sure_s if gercek_sure_s > 0 else 1.0

        alv_with, alv_no, _fl_denom_with, denom_no, _fl_uralv_with, uralv_no = \
            compute_uralv(fl_stats)

        crane_comp_display = gercek_sure_s if akuo_flag else crane_comp
        crane_util = (crane_busy / crane_comp_display * 100.0) \
                     if crane_comp_display > 0 else 0.0
        denom_with = crane_comp_display
        uralv_with = (alv_with / denom_with * 100.0) if denom_with > 0 else 0.0

        sum_uralv_with_num += alv_with
        sum_uralv_with_den += denom_with
        sum_uralv_no_num   += alv_no
        sum_uralv_no_den   += denom_no
        crane_util_values.append(crane_util)
        total_teu          += teu
        total_fl_comp_akuo += fl_comp
        total_gercek_s     += gercek_sure_s
        total_crane_cycle  += crane_lift_time
        total_crane_comp   += crane_comp_display
        total_fl_comp_sim  += fl_comp

        mix_cond_val = fl_comp if akuo_flag else alv_with
        total_mix_cond += mix_cond_val

        raw_row = {
            "sefer": idx + 1,
            "teu": teu,
            "crane_cycle": crane_lift_time,
            "crane_comp": crane_comp_display,
            "crane_comp_sim": crane_comp,
            "fl_comp": fl_comp,
            "mix_cond": mix_cond_val,
            "alv_with": alv_with,
            "alv_no": alv_no,
            "denom_with": denom_with,
            "denom_no": denom_no,
            "uralv_with": uralv_with,
            "uralv_no": uralv_no,
            "crane_util": crane_util,
            "akuo": akuo_val,
            "akuo_flag": akuo_flag,
        }
        gui_rows.append(raw_row)

        sefer_kayitlari.append({
            "sefer":          idx + 1,
            "teu":            teu,
            "crane_cycle":    round(crane_lift_time, 4),
            "crane_comp":     round(crane_comp_display, 2),
            "crane_comp_sim": round(crane_comp, 2),
            "fl_comp":        round(fl_comp, 2),
            "mix_cond":       round(mix_cond_val, 2),
            "alv_with":       round(alv_with, 2),
            "alv_no":         round(alv_no, 2),
            "denom_with":     round(denom_with, 2),
            "denom_no":       round(denom_no, 2),
            "uralv_with":     round(uralv_with / 100.0, 6),
            "uralv_no":       round(uralv_no   / 100.0, 6),
            "crane_util":     round(crane_util  / 100.0, 6),
            "akuo":           round(akuo_val, 6),
            "akuo_flag":      akuo_flag,
        })

        if progress_callback:
            progress_callback(idx + 1)

    n = len(sefer_kayitlari)
    avg_uralv_with = (sum_uralv_with_num / sum_uralv_with_den * 100.0) \
                     if sum_uralv_with_den > 0 else 0.0
    avg_uralv_no   = (sum_uralv_no_num   / sum_uralv_no_den   * 100.0) \
                     if sum_uralv_no_den  > 0 else 0.0
    avg_crane_util = sum(crane_util_values) / len(crane_util_values) \
                     if crane_util_values else 0.0
    avg_akuo       = (total_fl_comp_akuo / total_gercek_s) \
                     if total_gercek_s > 0 else 1.0
    mixed_uralv    = (total_mix_cond / total_gercek_s * 100.0) \
                     if total_gercek_s > 0 else 0.0
    has_mixed_condition = any(row["akuo_flag"] for row in gui_rows)

    sonuc = {
        "rihtim":           rihtim_adi,
        "avg_uralv_with":   round(avg_uralv_with, 4),
        "avg_uralv_no":     round(avg_uralv_no,   4),
        "avg_crane_util":   round(avg_crane_util,  4),
        "avg_akuo":         round(avg_akuo,        6),
        "mixed_uralv":      round(mixed_uralv,      4),
        "has_mixed_condition": has_mixed_condition,
        "total_teu":        total_teu,
        "total_alv_with":   round(sum_uralv_with_num, 2),
        "total_alv_no":     round(sum_uralv_no_num,   2),
        "total_denom_with": round(sum_uralv_with_den, 2),
        "total_denom_no":   round(sum_uralv_no_den,   2),
        "total_mix_cond":   round(total_mix_cond,      2),
        "total_gercek_sure": round(total_gercek_s,     2),
        "sefer_sayisi":     n,
        "seferler":         sefer_kayitlari,
    }

    totals = {
        "n": n,
        "total_teu": total_teu,
        "total_crane_cycle": total_crane_cycle,
        "total_crane_comp": total_crane_comp,
        "total_fl_comp_sim": total_fl_comp_sim,
        "total_mix_cond": total_mix_cond,
        "total_gercek_sure": total_gercek_s,
        "total_alv_with": sum_uralv_with_num,
        "total_alv_no": sum_uralv_no_num,
        "avg_teu": total_teu / n if n else 0.0,
        "avg_crane_cycle": total_crane_cycle / n if n else 0.0,
        "avg_crane_comp": total_crane_comp / n if n else 0.0,
        "avg_fl_comp_sim": total_fl_comp_sim / n if n else 0.0,
        "avg_mix_cond": total_mix_cond / n if n else 0.0,
        "avg_alv_with": sum_uralv_with_num / n if n else 0.0,
        "avg_alv_no": sum_uralv_no_num / n if n else 0.0,
        "avg_uralv_with": avg_uralv_with,
        "avg_uralv_no": avg_uralv_no,
        "avg_crane_util": avg_crane_util,
        "avg_akuo": avg_akuo,
        "mixed_uralv": mixed_uralv,
        "has_mixed_condition": has_mixed_condition,
    }

    return sonuc, gui_rows, totals


# ============================================================
# GUI
# ============================================================

class SimulatorWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Forklift - Crane Simulasyonu (Sim23)")
        self.resize(1200, 900)
        self._build_ui()
        self.load_sample_data()

        self._step_timer = QTimer(self)
        self._step_timer.setInterval(30)
        self._step_timer.timeout.connect(self._sim_step)
        self._env      = None
        self._forklift = None
        self._crane    = None

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        tabs = QTabWidget()
        main_layout.addWidget(tabs)
        tabs.addTab(self._build_params_tab(),   "Parametreler")
        tabs.addTab(self._build_route_tab(),    "Guzergah")
        tabs.addTab(self._build_sim_tab(),      "Simulasyon")
        tabs.addTab(self._build_anim_tab(),     "Animasyon")
        tabs.addTab(self._build_results_tab(),  "Sonuclar")
        tabs.addTab(self._build_batch_tab(),    "Batch")
        tabs.addTab(self._build_consol_tab(),   "Konsolidasyon")

    # ── Animasyon tab ────────────────────────────────────────

    def _build_anim_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)

        ctrl = QHBoxLayout()
        self.lbl_anim_status = QLabel("Simulasyon baslatilmamis.")
        ctrl.addWidget(self.lbl_anim_status)
        ctrl.addStretch()

        speed_lbl = QLabel("Animasyon hizi:")
        self.spin_anim_speed = QDoubleSpinBox()
        self.spin_anim_speed.setRange(1, 500)
        self.spin_anim_speed.setValue(30)
        self.spin_anim_speed.setSuffix("x")
        self.spin_anim_speed.setDecimals(0)
        self.spin_anim_speed.valueChanged.connect(
            lambda v: self._step_timer.setInterval(max(1, int(30 / v * 30)))
        )
        ctrl.addWidget(speed_lbl)
        ctrl.addWidget(self.spin_anim_speed)

        self.btn_skip_anim = QPushButton("⏭  Animasyonu Geç")
        self.btn_skip_anim.setFixedHeight(28)
        self.btn_skip_anim.setEnabled(False)
        self.btn_skip_anim.clicked.connect(self._skip_animation)
        ctrl.addWidget(self.btn_skip_anim)

        self.anim_widget = AnimationWidget()
        layout.addLayout(ctrl)
        layout.addWidget(self.anim_widget, 1)
        return tab

    # ── Batch tab ────────────────────────────────────────────

    def _build_batch_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)

        grp_in = QGroupBox("Sefer Listesi  (TEU + Gerçek Süre)")
        vbox   = QVBoxLayout(grp_in)

        self.batch_table = QTableWidget(0, 2)
        self.batch_table.setHorizontalHeaderLabels(["TEU", "Gerçek Süre (ondalık saat)"])
        self.batch_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.batch_table.setMinimumHeight(200)

        btn_row = QHBoxLayout()
        b_add      = QPushButton("Satır Ekle")
        b_remove   = QPushButton("Seçili Satırı Sil")
        b_sample   = QPushButton("Örnek Veri Yükle")
        b_csv      = QPushButton("📂  CSV Yükle")
        b_csv_save = QPushButton("💾  Inputları CSV Kaydet")
        b_add.clicked.connect(self._batch_add_row)
        b_remove.clicked.connect(self._batch_remove_row)
        b_sample.clicked.connect(self._batch_load_sample)
        b_csv.clicked.connect(self._batch_load_csv)
        b_csv_save.clicked.connect(self._batch_save_csv)
        btn_row.addWidget(b_add)
        btn_row.addWidget(b_remove)
        btn_row.addWidget(b_sample)
        btn_row.addWidget(b_csv)
        btn_row.addWidget(b_csv_save)

        vbox.addWidget(self.batch_table)
        vbox.addLayout(btn_row)

        run_row = QHBoxLayout()
        self.btn_batch_run  = QPushButton("▶️  Batch Çalıştır")
        self.btn_batch_run.setFixedHeight(36)
        self.btn_batch_run.clicked.connect(self.run_batch)
        self.batch_progress = QProgressBar()
        self.batch_progress.setValue(0)
        run_row.addWidget(self.btn_batch_run)
        run_row.addWidget(self.batch_progress, 1)

        grp_out = QGroupBox("Batch Sonuçları")
        vbox2   = QVBoxLayout(grp_out)

        # 10 sutun: Mix Cond. col 5'te
        self.batch_result_table = QTableWidget(0, 10)
        self.batch_result_table.setHorizontalHeaderLabels([
            "Sefer", "TEU", "Crane Cycle (s)",
            "Crane Completion (s)", "Forklift Completion (s)", "Mix Cond.",
            "ALV Time w/ Charge (s)", "URALV w/ Charge (%)",
            "Crane Util (%)", "AKUO"
        ])
        self.batch_result_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.batch_result_table.setEditTriggers(QTableWidget.NoEditTriggers)

        avg_row = QHBoxLayout()
        self.lbl_avg_uralv = QLabel("Ortalama URALV: —")
        self.lbl_avg_uralv.setStyleSheet(
            "font-weight: bold; font-size: 14px; color: #1a5276;"
        )
        avg_row.addStretch()
        avg_row.addWidget(self.lbl_avg_uralv)
        avg_row.addStretch()

        export_row = QHBoxLayout()
        b_export = QPushButton("💾  JSON Dışa Aktar")
        b_export.setFixedHeight(32)
        b_export.clicked.connect(self._batch_export_json)
        export_row.addStretch()
        export_row.addWidget(b_export)

        vbox2.addWidget(self.batch_result_table)
        vbox2.addLayout(avg_row)
        vbox2.addLayout(export_row)

        layout.addWidget(grp_in)
        layout.addLayout(run_row)
        layout.addWidget(grp_out, 1)
        return tab

    def _batch_add_row(self, teu="", sure=""):
        row = self.batch_table.rowCount()
        self.batch_table.insertRow(row)
        self.batch_table.setItem(row, 0, QTableWidgetItem(str(teu)))
        self.batch_table.setItem(row, 1, QTableWidgetItem(str(sure)))

    def _batch_remove_row(self):
        row = self.batch_table.currentRow()
        if row >= 0:
            self.batch_table.removeRow(row)

    def _batch_load_sample(self):
        samples = [
            (63, 2.40),
            (53, 2.08),
            (28, 1.02),
            (84, 6.22),
            (82, 4.30),
            (73, 3.88),
        ]
        self.batch_table.setRowCount(0)
        for teu, sure in samples:
            self._batch_add_row(teu, sure)

    def _batch_load_csv(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "CSV Dosyası Seç", "", "CSV Dosyaları (*.csv);;Tüm Dosyalar (*)"
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                lines = f.read().splitlines()

            if not lines:
                raise ValueError("Dosya boş.")

            data_lines = lines[1:]
            if not data_lines:
                raise ValueError("Header dışında veri satırı yok.")

            rows = []
            for i, line in enumerate(data_lines, start=2):
                line = line.strip()
                if not line:
                    continue
                parts = line.replace(";", ",").split(",")
                if len(parts) < 2:
                    raise ValueError(
                        f"Satır {i}: en az 2 sütun (TEU, Süre) bekleniyor.\n"
                        f"Okunan: '{line}'"
                    )
                teu  = int(float(parts[0].strip()))
                sure = float(parts[1].strip().replace(",", "."))
                if teu <= 0 or sure <= 0:
                    raise ValueError(
                        f"Satır {i}: TEU ve Süre sıfırdan büyük olmalı "
                        f"(TEU={teu}, Süre={sure})."
                    )
                rows.append((teu, sure))

            if not rows:
                raise ValueError("Geçerli veri satırı bulunamadı.")

            self.batch_table.setRowCount(0)
            for teu, sure in rows:
                self._batch_add_row(teu, sure)

            QMessageBox.information(
                self, "CSV Yüklendi",
                f"{len(rows)} satır yüklendi.\nDosya: {path}"
            )
        except Exception as e:
            QMessageBox.critical(self, "CSV Okuma Hatası", str(e))

    def _batch_save_csv(self):
        rows = self.batch_table.rowCount()
        if rows == 0:
            QMessageBox.warning(self, "Uyarı", "Kaydedilecek veri yok.")
            return

        path, _ = QFileDialog.getSaveFileName(
            self, "Inputları CSV Olarak Kaydet",
            "batch_input.csv",
            "CSV Dosyaları (*.csv)"
        )
        if not path:
            return

        try:
            lines = ["TEU;Gercek_Sure_Saat"]
            for r in range(rows):
                teu_item  = self.batch_table.item(r, 0)
                sure_item = self.batch_table.item(r, 1)
                teu_text  = teu_item.text()  if teu_item  else ""
                sure_text = sure_item.text() if sure_item else ""
                lines.append(f"{teu_text};{sure_text}")

            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("\n".join(lines))

            QMessageBox.information(
                self, "Kaydedildi",
                f"{rows} satır kaydedildi.\nDosya: {path}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Kaydetme Hatası", str(e))

    def _batch_export_json(self):
        if not getattr(self, "_last_batch_results", None):
            QMessageBox.warning(self, "Uyarı", "Önce Batch çalıştırın.")
            return

        from PyQt5.QtWidgets import QInputDialog
        rihtim, ok = QInputDialog.getText(
            self, "Rıhtım Adı",
            "Bu batch için rıhtım/lokasyon adı girin:",
            text=self._last_batch_results.get("rihtim", "")
        )
        if not ok:
            return
        self._last_batch_results["rihtim"] = rihtim.strip()

        path, _ = QFileDialog.getSaveFileName(
            self, "JSON Dışa Aktar",
            f"batch_{rihtim or 'sonuc'}.json",
            "JSON (*.json)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._last_batch_results, f, indent=2, ensure_ascii=False)
            QMessageBox.information(self, "Kaydedildi", f"Kaydedildi:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Kaydetme Hatası", str(e))

    # ── Batch çalıştırma (Sim22 legacy referans) ─────────────

    def _run_batch_legacy_sim22(self):
        try:
            base_params    = self.get_params()
            route_to_crane = self.get_segments()
            if not route_to_crane:
                raise ValueError("En az 1 segment tanimlanmali (Guzergah tab'i).")
        except Exception as e:
            QMessageBox.critical(self, "Parametre Hatası", str(e))
            return

        battery_enabled = self.chk_battery.isChecked()
        num_chargers    = self.num_chargers.value()
        buffer_size     = self.buffer_size.value()

        if not battery_enabled:
            base_params["battery_work_time"]   = float("inf")
            base_params["battery_charge_time"] = 0.0

        rows = self.batch_table.rowCount()
        if rows == 0:
            QMessageBox.warning(self, "Uyarı", "Sefer listesi boş.")
            return

        seferler = []
        for r in range(rows):
            try:
                teu  = int(float(self.batch_table.item(r, 0).text().replace(",", ".")))
                sure = float(self.batch_table.item(r, 1).text().replace(",", "."))
                if teu <= 0 or sure <= 0:
                    raise ValueError
                seferler.append((teu, sure))
            except Exception:
                QMessageBox.critical(
                    self, "Veri Hatası",
                    f"{r+1}. satırda geçersiz TEU veya süre değeri."
                )
                return

        self.batch_result_table.setRowCount(0)
        self.lbl_avg_uralv.setText("Ortalama URALV: hesaplanıyor…")
        self.batch_progress.setMaximum(len(seferler))
        self.batch_progress.setValue(0)
        self._last_batch_results  = None
        self._last_batch_seferler = []
        QApplication.processEvents()

        # Akümülatörler
        uralv_with_values   = []
        uralv_no_values     = []
        crane_util_values   = []
        akuo_values         = []
        total_teu           = 0
        total_crane_cycle   = 0.0
        total_crane_comp    = 0.0
        total_fl_comp_sim   = 0.0
        total_alv_with      = 0.0
        total_alv_no        = 0.0
        total_fl_comp_akuo  = 0.0
        total_gercek_sure_s = 0.0
        total_mix_cond      = 0.0
        # Weighted-average URALV için yeni formüle uygun akümülatörler
        sum_uralv_with_num  = 0.0   # Σ alv_with   (pay)
        sum_uralv_with_den  = 0.0   # Σ denom_with (payda)
        sum_uralv_no_num    = 0.0   # Σ alv_no     (pay)
        sum_uralv_no_den    = 0.0   # Σ denom_no   (payda)

        for idx, (teu, sure_saat) in enumerate(seferler):
            crane_lift_time = (sure_saat * 3600.0) / teu

            params = dict(base_params)
            params["crane_lift_time"] = crane_lift_time

            try:
                fl_stats, cr_stats = run_headless(
                    params, route_to_crane, battery_enabled, num_chargers,
                    teu, buffer_size
                )
            except Exception as e:
                QMessageBox.critical(
                    self, "Simülasyon Hatası",
                    f"Sefer {idx+1} (TEU={teu}) hata: {e}"
                )
                return

            crane_comp    = cr_stats["completion_time"]
            fl_comp       = fl_stats["completion_time"]
            crane_busy    = cr_stats["total_busy_time"]
            gercek_sure_s = sure_saat * 3600.0

            akuo_flag = fl_comp > gercek_sure_s
            akuo_val  = (fl_comp / gercek_sure_s) if gercek_sure_s > 0 else 1.0

            # ── URALV: FlexSim uyumlu formül (empty_travel pay'da) ──
            alv_with, alv_no, denom_with, denom_no, uralv_with, uralv_no = \
                compute_uralv(fl_stats)

            # Crane completion: AKUO varsa gerçek süreyi göster
            crane_comp_display = gercek_sure_s if akuo_flag else crane_comp
            crane_util = (crane_busy / crane_comp_display * 100.0) if crane_comp_display > 0 else 0.0

            # Weighted-average akümülatörleri güncelle
            sum_uralv_with_num += alv_with
            sum_uralv_with_den += denom_with
            sum_uralv_no_num   += alv_no
            sum_uralv_no_den   += denom_no

            uralv_with_values.append(uralv_with)
            uralv_no_values.append(uralv_no)
            crane_util_values.append(crane_util)
            akuo_values.append(akuo_val)
            total_fl_comp_akuo  += fl_comp
            total_gercek_sure_s += gercek_sure_s

            # Mix Cond: AKUO varsa FL Comp, yoksa ALV w/ Charge (pay)
            mix_cond_val = fl_comp if akuo_flag else alv_with
            total_mix_cond += mix_cond_val

            self._last_batch_seferler.append({
                "sefer":          idx + 1,
                "teu":            teu,
                "crane_cycle":    round(crane_lift_time, 4),
                "crane_comp":     round(crane_comp_display, 2),
                "crane_comp_sim": round(crane_comp, 2),
                "fl_comp":        round(fl_comp, 2),
                "mix_cond":       round(mix_cond_val, 2),
                "alv_with":       round(alv_with, 2),
                "alv_no":         round(alv_no, 2),
                "denom_with":     round(denom_with, 2),
                "denom_no":       round(denom_no, 2),
                "uralv_with":     round(uralv_with / 100.0, 6),
                "uralv_no":       round(uralv_no   / 100.0, 6),
                "crane_util":     round(crane_util  / 100.0, 6),
                "akuo":           round(akuo_val, 6),
                "akuo_flag":      akuo_flag,
            })

            total_teu         += teu
            total_crane_cycle += crane_lift_time
            total_crane_comp  += crane_comp_display
            total_fl_comp_sim += fl_comp
            total_alv_with    += alv_with
            total_alv_no      += alv_no

            r = self.batch_result_table.rowCount()
            self.batch_result_table.insertRow(r)

            def _item(val, fmt=None):
                text = f"{val:{fmt}}" if fmt else str(val)
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignCenter)
                return item

            # col 0: Sefer
            self.batch_result_table.setItem(r, 0, _item(idx + 1))
            # col 1: TEU
            self.batch_result_table.setItem(r, 1, _item(teu))
            # col 2: Crane Cycle (s)
            self.batch_result_table.setItem(r, 2, _item(crane_lift_time, ".2f"))

            # col 3: Crane Completion (s)
            crane_comp_item = QTableWidgetItem(f"{crane_comp_display:.1f}")
            crane_comp_item.setTextAlignment(Qt.AlignCenter)
            if akuo_flag:
                crane_comp_item.setBackground(QColor("#fadbd8"))
                crane_comp_item.setToolTip(
                    f"⚠️ AKUO={akuo_val:.3f} — ALV yetişemedi. "
                    f"Gerçek süre referans alındı."
                )
            self.batch_result_table.setItem(r, 3, crane_comp_item)

            # col 4: Forklift Completion (s)
            fl_comp_item = QTableWidgetItem(f"{fl_comp:.1f}")
            fl_comp_item.setTextAlignment(Qt.AlignCenter)
            if akuo_flag:
                fl_comp_item.setToolTip(
                    f"Sim. FL bitiş: {fl_comp:.1f} s"
                )
            self.batch_result_table.setItem(r, 4, fl_comp_item)

            # col 5: Mix Cond.
            if akuo_flag:
                mix_text    = f"{fl_comp:.1f}"
                mix_tooltip = f"FL Comp (AKUO={akuo_val:.4f} > 1)"
            else:
                mix_text    = f"{alv_with:.1f}"
                mix_tooltip = "ALV Time w/ Charge (s) — AKUO yok"
            mix_item = QTableWidgetItem(mix_text)
            mix_item.setTextAlignment(Qt.AlignCenter)
            mix_item.setToolTip(mix_tooltip)
            if akuo_flag:
                mix_item.setBackground(QColor("#fadbd8"))
            self.batch_result_table.setItem(r, 5, mix_item)

            # col 6: ALV w/ Charge (s)
            self.batch_result_table.setItem(r, 6, _item(alv_with, ".1f"))
            def _uralv_item(val, fmt=".2f"):
                it = _item(val, fmt)
                if val >= 70:
                    it.setBackground(QColor("#d5f5e3"))
                elif val >= 50:
                    it.setBackground(QColor("#fef9e7"))
                else:
                    it.setBackground(QColor("#fadbd8"))
                return it

            # col 8: URALV w/ Charge (%)
            self.batch_result_table.setItem(r, 7, _uralv_item(uralv_with))
            # col 8: Crane Util (%)
            self.batch_result_table.setItem(r, 8, _item(crane_util, ".2f"))

            # col 9: AKUO
            akuo_item = QTableWidgetItem(f"{akuo_val:.4f}")
            akuo_item.setTextAlignment(Qt.AlignCenter)
            if akuo_flag:
                akuo_item.setBackground(QColor("#fadbd8"))
                akuo_item.setToolTip("⚠️ AKUO > 1: ALV yetişemedi")
            self.batch_result_table.setItem(r, 9, akuo_item)

            self.batch_progress.setValue(idx + 1)
            QApplication.processEvents()

        if uralv_with_values:
            # Weighted-average: yeni formüle göre Σpay / Σpayda
            avg_uralv_with = (sum_uralv_with_num / sum_uralv_with_den * 100.0) \
                             if sum_uralv_with_den > 0 else 0.0
            avg_crane      = sum(crane_util_values) / len(crane_util_values)

            self.lbl_avg_uralv.setText(
                f"Ort. URALV (sarj dahil): {avg_uralv_with:.2f} %   |   "
                f"Ort. Crane Util: {avg_crane:.2f} %   "
                f"({len(uralv_with_values)} sefer)"
            )

            C_TOP     = QColor("#d5f5e3")
            C_AVG     = QColor("#d6eaf8")
            C_AVG_VAL = QColor("#aed6f1")

            def _colored_item(text, bg):
                it = QTableWidgetItem(text)
                it.setTextAlignment(Qt.AlignCenter)
                it.setBackground(bg)
                return it

            n = len(uralv_with_values)

            avg_teu         = total_teu / n           if n > 0 else 0.0
            avg_crane_cycle = total_crane_cycle / n   if n > 0 else 0.0
            avg_crane_comp  = total_crane_comp / n    if n > 0 else 0.0
            avg_fl_comp_sim = total_fl_comp_sim / n   if n > 0 else 0.0
            avg_alv_with    = total_alv_with / n      if n > 0 else 0.0
            avg_mix_cond    = total_mix_cond / n      if n > 0 else 0.0
            avg_akuo        = (total_fl_comp_akuo / total_gercek_sure_s
                               if total_gercek_sure_s > 0 else 1.0)

            # TOPLAM satırı
            r = self.batch_result_table.rowCount()
            self.batch_result_table.insertRow(r)
            self.batch_result_table.setItem(r, 0,  _colored_item("TOPLAM", C_TOP))
            self.batch_result_table.setItem(r, 1,  _colored_item(f"{total_teu}", C_TOP))
            self.batch_result_table.setItem(r, 2,  _colored_item("—", C_TOP))
            self.batch_result_table.setItem(r, 3,  _colored_item(f"{total_crane_comp:.1f}", C_TOP))
            self.batch_result_table.setItem(r, 4,  _colored_item(f"{total_fl_comp_sim:.1f}", C_TOP))
            self.batch_result_table.setItem(r, 5,  _colored_item(f"{total_mix_cond:.1f}", C_TOP))
            self.batch_result_table.setItem(r, 6,  _colored_item(f"{total_alv_with:.1f}", C_TOP))
            self.batch_result_table.setItem(r, 7,  _colored_item("—", C_TOP))
            self.batch_result_table.setItem(r, 8,  _colored_item("—", C_TOP))
            self.batch_result_table.setItem(r, 9,  _colored_item("—", C_TOP))

            # ORTALAMA satırı
            r = self.batch_result_table.rowCount()
            self.batch_result_table.insertRow(r)
            self.batch_result_table.setItem(r, 0,  _colored_item("ORTALAMA", C_AVG))
            self.batch_result_table.setItem(r, 1,  _colored_item(f"{avg_teu:.1f}", C_AVG))
            self.batch_result_table.setItem(r, 2,  _colored_item(f"{avg_crane_cycle:.2f}", C_AVG))
            self.batch_result_table.setItem(r, 3,  _colored_item(f"{avg_crane_comp:.1f}", C_AVG))
            self.batch_result_table.setItem(r, 4,  _colored_item(f"{avg_fl_comp_sim:.1f}", C_AVG))
            self.batch_result_table.setItem(r, 5,  _colored_item(f"{avg_mix_cond:.1f}", C_AVG))
            self.batch_result_table.setItem(r, 6,  _colored_item(f"{avg_alv_with:.1f}", C_AVG))
            self.batch_result_table.setItem(r, 7,  _colored_item(f"{avg_uralv_with:.2f}", C_AVG_VAL))
            self.batch_result_table.setItem(r, 8,  _colored_item(f"{avg_crane:.2f}", C_AVG_VAL))
            self.batch_result_table.setItem(r, 9,  _colored_item(f"{avg_akuo:.4f}", C_AVG_VAL))

            self._last_batch_results = {
                "rihtim":           "",
                "avg_uralv_with":   round(avg_uralv_with, 4),
                "avg_crane_util":   round(avg_crane,       4),
                "total_teu":        total_teu,
                "total_alv_with":   round(total_alv_with, 2),
                "total_alv_no":     round(total_alv_no,   2),
                "total_denom_with": round(sum_uralv_with_den, 2),
                "total_denom_no":   round(sum_uralv_no_den,   2),
                "sefer_sayisi":     len(uralv_with_values),
                "seferler":         self._last_batch_seferler,
                "avg_akuo":         round(avg_akuo, 6),
            }

    # ── Batch çalıştırma (Sim23 override: batch_all_runner senkron) ──

    def run_batch(self):
        try:
            base_params    = self.get_params()
            route_to_crane = self.get_segments()
            if not route_to_crane:
                raise ValueError("En az 1 segment tanimlanmali (Guzergah tab'i).")
        except Exception as e:
            QMessageBox.critical(self, "Parametre Hatası", str(e))
            return

        battery_enabled = self.chk_battery.isChecked()
        num_chargers    = self.num_chargers.value()
        buffer_size     = self.buffer_size.value()

        rows = self.batch_table.rowCount()
        if rows == 0:
            QMessageBox.warning(self, "Uyarı", "Sefer listesi boş.")
            return

        seferler = []
        for r in range(rows):
            try:
                teu_item  = self.batch_table.item(r, 0)
                sure_item = self.batch_table.item(r, 1)
                if teu_item is None or sure_item is None:
                    raise ValueError
                teu  = int(float(teu_item.text().replace(",", ".")))
                sure = float(sure_item.text().replace(",", "."))
                if teu <= 0 or sure <= 0:
                    raise ValueError
                seferler.append((teu, sure))
            except Exception:
                QMessageBox.critical(
                    self, "Veri Hatası",
                    f"{r+1}. satırda geçersiz TEU veya süre değeri."
                )
                return

        self.batch_result_table.setRowCount(0)
        self.lbl_avg_uralv.setText("Ortalama URALV: hesaplanıyor...")
        self.batch_progress.setMaximum(len(seferler))
        self.batch_progress.setValue(0)
        self._last_batch_results  = None
        self._last_batch_seferler = []
        QApplication.processEvents()

        def _progress(done):
            self.batch_progress.setValue(done)
            QApplication.processEvents()

        try:
            sonuc, gui_rows, totals = compute_batch_results(
                "",
                base_params,
                route_to_crane,
                battery_enabled,
                num_chargers,
                buffer_size,
                seferler,
                progress_callback=_progress,
            )
        except Exception as e:
            QMessageBox.critical(self, "Simülasyon Hatası", str(e))
            return

        self._last_batch_results  = sonuc
        self._last_batch_seferler = sonuc["seferler"]

        def _item(val, fmt=None):
            text = f"{val:{fmt}}" if fmt else str(val)
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignCenter)
            return item

        def _uralv_item(val, fmt=".2f"):
            it = _item(val, fmt)
            if val >= 70:
                it.setBackground(QColor("#d5f5e3"))
            elif val >= 50:
                it.setBackground(QColor("#fef9e7"))
            else:
                it.setBackground(QColor("#fadbd8"))
            return it

        for row in gui_rows:
            r = self.batch_result_table.rowCount()
            self.batch_result_table.insertRow(r)

            self.batch_result_table.setItem(r, 0, _item(row["sefer"]))
            self.batch_result_table.setItem(r, 1, _item(row["teu"]))
            self.batch_result_table.setItem(r, 2, _item(row["crane_cycle"], ".2f"))

            akuo_flag = row["akuo_flag"]
            akuo_val  = row["akuo"]

            crane_comp_item = QTableWidgetItem(f"{row['crane_comp']:.1f}")
            crane_comp_item.setTextAlignment(Qt.AlignCenter)
            if akuo_flag:
                crane_comp_item.setBackground(QColor("#fadbd8"))
                crane_comp_item.setToolTip(
                    f"AKUO={akuo_val:.3f} - ALV yetisemedi. "
                    f"Gercek sure referans alindi."
                )
            self.batch_result_table.setItem(r, 3, crane_comp_item)

            fl_comp_item = QTableWidgetItem(f"{row['fl_comp']:.1f}")
            fl_comp_item.setTextAlignment(Qt.AlignCenter)
            if akuo_flag:
                fl_comp_item.setToolTip(f"Sim. FL bitis: {row['fl_comp']:.1f} s")
            self.batch_result_table.setItem(r, 4, fl_comp_item)

            mix_item = QTableWidgetItem(f"{row['mix_cond']:.1f}")
            mix_item.setTextAlignment(Qt.AlignCenter)
            mix_item.setToolTip(
                f"FL Comp (AKUO={akuo_val:.4f} > 1)"
                if akuo_flag else
                "ALV Time w/ Charge (s) - AKUO yok"
            )
            if akuo_flag:
                mix_item.setBackground(QColor("#fadbd8"))
            self.batch_result_table.setItem(r, 5, mix_item)

            self.batch_result_table.setItem(r, 6, _item(row["alv_with"], ".1f"))
            self.batch_result_table.setItem(r, 7, _uralv_item(row["uralv_with"]))
            self.batch_result_table.setItem(r, 8, _item(row["crane_util"], ".2f"))

            akuo_item = QTableWidgetItem(f"{akuo_val:.4f}")
            akuo_item.setTextAlignment(Qt.AlignCenter)
            if akuo_flag:
                akuo_item.setBackground(QColor("#fadbd8"))
                akuo_item.setToolTip("AKUO > 1: ALV yetisemedi")
            self.batch_result_table.setItem(r, 9, akuo_item)

        if not gui_rows:
            self.lbl_avg_uralv.setText("Ortalama URALV: veri yok")
            return

        avg_uralv_with = totals["avg_uralv_with"]
        avg_crane      = totals["avg_crane_util"]
        n              = totals["n"]

        self.lbl_avg_uralv.setText(
            f"Ort. URALV (sarj dahil): {avg_uralv_with:.2f} %   |   "
            f"Ort. Crane Util: {avg_crane:.2f} %   "
            f"({n} sefer)"
        )

        C_TOP     = QColor("#d5f5e3")
        C_AVG     = QColor("#d6eaf8")
        C_AVG_VAL = QColor("#aed6f1")
        C_URALV   = QColor("#e8daef")

        def _colored_item(text, bg):
            it = QTableWidgetItem(text)
            it.setTextAlignment(Qt.AlignCenter)
            it.setBackground(bg)
            return it

        r = self.batch_result_table.rowCount()
        self.batch_result_table.insertRow(r)
        self.batch_result_table.setItem(r, 0,  _colored_item("TOPLAM", C_TOP))
        self.batch_result_table.setItem(r, 1,  _colored_item(f"{totals['total_teu']}", C_TOP))
        self.batch_result_table.setItem(r, 2,  _colored_item("--", C_TOP))
        self.batch_result_table.setItem(r, 3,  _colored_item(f"{totals['total_crane_comp']:.1f}", C_TOP))
        self.batch_result_table.setItem(r, 4,  _colored_item(f"{totals['total_fl_comp_sim']:.1f}", C_TOP))
        self.batch_result_table.setItem(r, 5,  _colored_item(f"{totals['total_mix_cond']:.1f}", C_TOP))
        self.batch_result_table.setItem(r, 6,  _colored_item(f"{totals['total_alv_with']:.1f}", C_TOP))
        self.batch_result_table.setItem(r, 7,  _colored_item("--", C_TOP))
        self.batch_result_table.setItem(r, 8,  _colored_item("--", C_TOP))
        self.batch_result_table.setItem(r, 9,  _colored_item("--", C_TOP))

        r = self.batch_result_table.rowCount()
        self.batch_result_table.insertRow(r)
        self.batch_result_table.setItem(r, 0,  _colored_item("ORTALAMA", C_AVG))
        self.batch_result_table.setItem(r, 1,  _colored_item(f"{totals['avg_teu']:.1f}", C_AVG))
        self.batch_result_table.setItem(r, 2,  _colored_item(f"{totals['avg_crane_cycle']:.2f}", C_AVG))
        self.batch_result_table.setItem(r, 3,  _colored_item(f"{totals['avg_crane_comp']:.1f}", C_AVG))
        self.batch_result_table.setItem(r, 4,  _colored_item(f"{totals['avg_fl_comp_sim']:.1f}", C_AVG))
        self.batch_result_table.setItem(r, 5,  _colored_item(f"{totals['avg_mix_cond']:.1f}", C_AVG))
        self.batch_result_table.setItem(r, 6,  _colored_item(f"{totals['avg_alv_with']:.1f}", C_AVG))
        self.batch_result_table.setItem(r, 7,  _colored_item(f"{avg_uralv_with:.2f}", C_AVG_VAL))
        self.batch_result_table.setItem(r, 8,  _colored_item(f"{avg_crane:.2f}", C_AVG_VAL))
        self.batch_result_table.setItem(r, 9,  _colored_item(f"{totals['avg_akuo']:.4f}", C_AVG_VAL))

        r = self.batch_result_table.rowCount()
        self.batch_result_table.insertRow(r)
        for col in range(self.batch_result_table.columnCount()):
            self.batch_result_table.setItem(r, col, _colored_item("", C_URALV))

        self.batch_result_table.setItem(r, 0, _colored_item("URALV", C_URALV))
        if totals["has_mixed_condition"]:
            uralv_item = _colored_item(f"{totals['mixed_uralv']:.2f} %", C_URALV)
            uralv_item.setToolTip(
                "Mixed condition: sum(Mix Cond.) / sum(Gercek Sure) * 100"
            )
            self.batch_result_table.setItem(r, 5, uralv_item)
        else:
            uralv_with_item = _colored_item(f"{avg_uralv_with:.2f} %", C_URALV)
            uralv_with_item.setToolTip(
                "sum(ALV w/ Charge) / sum(Crane Completion) * 100"
            )
            self.batch_result_table.setItem(r, 7, uralv_with_item)

    # ── Konsolidasyon tab ────────────────────────────────────

    def _build_consol_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)

        grp_files = QGroupBox("Yüklenen Batch Dosyaları")
        vbox_f    = QVBoxLayout(grp_files)

        self.consol_file_table = QTableWidget(0, 4)
        self.consol_file_table.setHorizontalHeaderLabels([
            "Rıhtım", "Sefer Sayısı", "Toplam TEU",
            "Ort. URALV w/ Charge (%)"
        ])
        self.consol_file_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.consol_file_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.consol_file_table.setMinimumHeight(160)

        btn_row = QHBoxLayout()
        b_load   = QPushButton("📂  JSON Yükle")
        b_remove = QPushButton("Seçili Satırı Sil")
        b_clear  = QPushButton("Tümünü Temizle")
        b_load.clicked.connect(self._consol_load_json)
        b_remove.clicked.connect(self._consol_remove_row)
        b_clear.clicked.connect(self._consol_clear)
        btn_row.addWidget(b_load)
        btn_row.addWidget(b_remove)
        btn_row.addWidget(b_clear)

        vbox_f.addWidget(self.consol_file_table)
        vbox_f.addLayout(btn_row)

        grp_result = QGroupBox("Konsolide Sonuçlar")
        vbox_r     = QVBoxLayout(grp_result)

        self.consol_result_table = QTableWidget(0, 11)
        self.consol_result_table.setHorizontalHeaderLabels([
            "Rıhtım", "Sefer", "TEU",
            "Crane Cycle (s)", "Crane Completion (s)", "FL Completion (s)", "Mix Cond.",
            "ALV w/ Charge (s)", "URALV w/ Charge (%)",
            "Crane Util (%)", "AKUO"
        ])
        self.consol_result_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.consol_result_table.setEditTriggers(QTableWidget.NoEditTriggers)

        self.lbl_consol_avg = QLabel("Genel Ortalama URALV: —")
        self.lbl_consol_avg.setStyleSheet(
            "font-weight: bold; font-size: 14px; color: #1a5276;"
        )

        b_calc = QPushButton("▶️  Konsolide Et & Hesapla")
        b_calc.setFixedHeight(36)
        b_calc.clicked.connect(self._consol_calculate)

        vbox_r.addWidget(self.consol_result_table)

        avg_row2 = QHBoxLayout()
        avg_row2.addStretch()
        avg_row2.addWidget(self.lbl_consol_avg)
        avg_row2.addStretch()
        vbox_r.addLayout(avg_row2)

        layout.addWidget(grp_files)
        layout.addWidget(b_calc)
        layout.addWidget(grp_result, 1)
        return tab

    def _consol_load_json(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Batch JSON Dosyaları Seç", "",
            "JSON (*.json);;Tüm Dosyalar (*)"
        )
        if not paths:
            return
        loaded = 0
        for path in paths:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if "seferler" not in data or "avg_uralv_with" not in data:
                    raise ValueError("Geçersiz batch JSON formatı.")

                r = self.consol_file_table.rowCount()
                self.consol_file_table.insertRow(r)

                def _ci(text):
                    it = QTableWidgetItem(str(text))
                    it.setTextAlignment(Qt.AlignCenter)
                    it.setData(Qt.UserRole, data)
                    return it

                rihtim = data.get("rihtim") or path.split("/")[-1]
                self.consol_file_table.setItem(r, 0, _ci(rihtim))
                self.consol_file_table.setItem(r, 1, _ci(data.get("sefer_sayisi", len(data["seferler"]))))
                self.consol_file_table.setItem(r, 2, _ci(data.get("total_teu", "?")))
                self.consol_file_table.setItem(r, 3, _ci(f"{data['avg_uralv_with']:.2f}"))
                loaded += 1
            except Exception as e:
                QMessageBox.warning(self, "Yükleme Hatası", f"{path}:\n{e}")

        if loaded:
            QMessageBox.information(self, "Yüklendi", f"{loaded} dosya yüklendi.")

    def _consol_remove_row(self):
        row = self.consol_file_table.currentRow()
        if row >= 0:
            self.consol_file_table.removeRow(row)

    def _consol_clear(self):
        self.consol_file_table.setRowCount(0)
        self.consol_result_table.setRowCount(0)
        self.lbl_consol_avg.setText("Genel Ortalama URALV: —")

    def _consol_calculate(self):
        n_files = self.consol_file_table.rowCount()
        if n_files == 0:
            QMessageBox.warning(self, "Uyarı", "Önce JSON dosyası yükleyin.")
            return

        self.consol_result_table.setRowCount(0)

        # Konsolidasyon akümülatörleri — yeni formüle uygun
        sum_uralv_with_num_c  = 0.0   # Σ alv_with   (pay)
        sum_uralv_with_den_c  = 0.0   # Σ denom_with (payda)
        sum_uralv_no_num_c    = 0.0   # Σ alv_no     (pay)
        sum_uralv_no_den_c    = 0.0   # Σ denom_no   (payda)

        sum_crane_comp             = 0.0
        sum_crane_cycle            = 0.0
        total_fl_comp_akuo         = 0.0
        total_gercek_sure_s_consol = 0.0
        sum_alv_with               = 0.0
        sum_alv_no                 = 0.0
        sum_mix_cond               = 0.0
        sum_crane_util_vals        = []
        grand_teu                  = 0
        n_sefer                    = 0

        C_RHT = [QColor("#eaf4fb"), QColor("#fdfefe")]

        for file_idx in range(n_files):
            item      = self.consol_file_table.item(file_idx, 0)
            data      = item.data(Qt.UserRole)
            rihtim    = data.get("rihtim") or f"Rıhtım {file_idx+1}"
            row_color = C_RHT[file_idx % 2]

            for sefer in data["seferler"]:
                r = self.consol_result_table.rowCount()
                self.consol_result_table.insertRow(r)
                n_sefer += 1

                def _ri(val, fmt=None, bg=row_color):
                    text = f"{val:{fmt}}" if fmt else str(val)
                    it   = QTableWidgetItem(text)
                    it.setTextAlignment(Qt.AlignCenter)
                    it.setBackground(bg)
                    return it

                def _uralv_cell(val):
                    it = QTableWidgetItem(f"{val:.2f}")
                    it.setTextAlignment(Qt.AlignCenter)
                    if val >= 70:
                        it.setBackground(QColor("#d5f5e3"))
                    elif val >= 50:
                        it.setBackground(QColor("#fef9e7"))
                    else:
                        it.setBackground(QColor("#fadbd8"))
                    return it

                uralv_with  = sefer.get("uralv_with", 0.0) * 100.0
                uralv_no    = sefer.get("uralv_no",   0.0) * 100.0
                crane_util  = sefer.get("crane_util",  0.0) * 100.0
                akuo_flag   = sefer.get("akuo_flag", False)
                akuo_val    = sefer.get("akuo", None)
                crane_cycle = sefer.get("crane_cycle", 0.0)
                fl_comp_v   = sefer.get("fl_comp", 0.0)
                alv_with_v  = sefer.get("alv_with", 0.0)
                alv_no_v    = sefer.get("alv_no",   0.0)

                # denom_with / denom_no: yeni JSON'da varsa kullan,
                # yoksa (eski JSON uyumluluğu için) alv_with/alv_no'dan hesapla
                denom_with_v = sefer.get("denom_with", None)
                denom_no_v   = sefer.get("denom_no",   None)
                if denom_with_v is None:
                    # Eski JSON: URALV = alv_with / ref_time idi;
                    # burada en iyi yaklaşım alv_with / (uralv_with/100)
                    denom_with_v = (alv_with_v / (uralv_with / 100.0)
                                    if uralv_with > 0 else alv_with_v)
                if denom_no_v is None:
                    denom_no_v   = (alv_no_v   / (uralv_no   / 100.0)
                                    if uralv_no   > 0 else alv_no_v)

                mix_cond_v = sefer.get("mix_cond", fl_comp_v if akuo_flag else alv_with_v)

                # col 0: Rıhtım
                self.consol_result_table.setItem(r, 0, _ri(rihtim))
                # col 1: Sefer
                self.consol_result_table.setItem(r, 1, _ri(sefer["sefer"]))
                # col 2: TEU
                self.consol_result_table.setItem(r, 2, _ri(sefer["teu"]))
                # col 3: Crane Cycle (s)
                self.consol_result_table.setItem(r, 3, _ri(crane_cycle, ".2f"))
                # col 4: Crane Completion (s)
                crane_comp_it = QTableWidgetItem(f"{sefer['crane_comp']:.1f}")
                crane_comp_it.setTextAlignment(Qt.AlignCenter)
                if akuo_flag:
                    crane_comp_it.setBackground(QColor("#fadbd8"))
                    crane_comp_it.setToolTip(f"⚠️ AKUO={akuo_val:.3f}" if akuo_val else "⚠️ AKUO")
                else:
                    crane_comp_it.setBackground(row_color)
                self.consol_result_table.setItem(r, 4, crane_comp_it)
                # col 5: FL Completion (s)
                fl_comp_it = QTableWidgetItem(f"{fl_comp_v:.1f}")
                fl_comp_it.setTextAlignment(Qt.AlignCenter)
                if akuo_flag:
                    fl_comp_it.setBackground(QColor("#fadbd8"))
                    fl_comp_it.setToolTip(f"Sim. FL: {fl_comp_v:.1f} s")
                else:
                    fl_comp_it.setBackground(row_color)
                self.consol_result_table.setItem(r, 5, fl_comp_it)
                # col 6: Mix Cond.
                mix_it = QTableWidgetItem(f"{mix_cond_v:.1f}")
                mix_it.setTextAlignment(Qt.AlignCenter)
                mix_it.setToolTip(
                    f"FL Comp (AKUO={akuo_val:.4f} > 1)" if akuo_flag
                    else "ALV Time w/ Charge (s) — AKUO yok"
                )
                if akuo_flag:
                    mix_it.setBackground(QColor("#fadbd8"))
                else:
                    mix_it.setBackground(row_color)
                self.consol_result_table.setItem(r, 6, mix_it)
                # col 7: ALV w/ Charge
                self.consol_result_table.setItem(r, 7, _ri(alv_with_v, ".1f"))
                # col 8: URALV w/ Charge
                self.consol_result_table.setItem(r, 8, _uralv_cell(uralv_with))
                # col 9: Crane Util
                self.consol_result_table.setItem(r, 9, _ri(crane_util, ".2f"))
                # col 10: AKUO
                akuo_display = sefer.get("akuo", None)
                akuo_item = QTableWidgetItem(
                    f"{akuo_display:.4f}" if akuo_display is not None else "—"
                )
                akuo_item.setTextAlignment(Qt.AlignCenter)
                if akuo_flag:
                    akuo_item.setBackground(QColor("#fadbd8"))
                    akuo_item.setToolTip("⚠️ AKUO > 1: ALV yetişemedi")
                else:
                    akuo_item.setBackground(row_color)
                self.consol_result_table.setItem(r, 10, akuo_item)

                # Akümülatörler — yeni formül
                sum_uralv_with_num_c    += alv_with_v
                sum_uralv_with_den_c    += denom_with_v
                sum_uralv_no_num_c      += alv_no_v
                sum_uralv_no_den_c      += denom_no_v
                sum_alv_with            += alv_with_v
                sum_alv_no              += alv_no_v
                sum_crane_comp          += sefer.get("crane_comp", 0.0)
                sum_crane_cycle         += crane_cycle
                total_fl_comp_akuo      += fl_comp_v
                total_gercek_sure_s_consol += sefer.get("crane_comp", fl_comp_v)
                sum_mix_cond            += mix_cond_v
                sum_crane_util_vals.append(crane_util)
                grand_teu               += sefer["teu"]

        # Ağırlıklı ortalama URALV — yeni formüle göre Σpay / Σpayda
        gen_uralv_with = (sum_uralv_with_num_c / sum_uralv_with_den_c * 100.0) \
                         if sum_uralv_with_den_c > 0 else 0.0
        avg_crane_util = (sum(sum_crane_util_vals) / len(sum_crane_util_vals)
                          if sum_crane_util_vals else 0.0)
        avg_akuo_consol = (total_fl_comp_akuo / total_gercek_sure_s_consol
                           if total_gercek_sure_s_consol > 0 else 1.0)
        avg_mix_cond   = (sum_mix_cond / n_sefer) if n_sefer > 0 else 0.0

        C_TOP     = QColor("#d5f5e3")
        C_AVG     = QColor("#d6eaf8")
        C_AVG_VAL = QColor("#aed6f1")

        def _tot(text):
            it = QTableWidgetItem(text)
            it.setTextAlignment(Qt.AlignCenter)
            it.setBackground(C_TOP)
            return it

        def _avg(text, bg=C_AVG):
            it = QTableWidgetItem(text)
            it.setTextAlignment(Qt.AlignCenter)
            it.setBackground(bg)
            return it

        # TOPLAM satırı
        r = self.consol_result_table.rowCount()
        self.consol_result_table.insertRow(r)
        self.consol_result_table.setItem(r, 0,  _tot("TOPLAM"))
        self.consol_result_table.setItem(r, 1,  _tot("—"))
        self.consol_result_table.setItem(r, 2,  _tot(str(grand_teu)))
        self.consol_result_table.setItem(r, 3,  _tot("—"))
        self.consol_result_table.setItem(r, 4,  _tot(f"{sum_crane_comp:.1f}"))
        self.consol_result_table.setItem(r, 5,  _tot(f"{total_fl_comp_akuo:.1f}"))
        self.consol_result_table.setItem(r, 6,  _tot(f"{sum_mix_cond:.1f}"))
        self.consol_result_table.setItem(r, 7,  _tot(f"{sum_alv_with:.1f}"))
        self.consol_result_table.setItem(r, 8,  _tot(f"{gen_uralv_with:.2f}"))
        self.consol_result_table.setItem(r, 9,  _tot("—"))
        self.consol_result_table.setItem(r, 10, _tot("—"))

        # ORTALAMA satırı
        r = self.consol_result_table.rowCount()
        self.consol_result_table.insertRow(r)
        self.consol_result_table.setItem(r, 0,  _avg("ORTALAMA"))
        self.consol_result_table.setItem(r, 1,  _avg("—"))
        self.consol_result_table.setItem(r, 2,  _avg(f"{grand_teu / n_sefer:.1f}" if n_sefer else "—"))
        self.consol_result_table.setItem(r, 3,  _avg(f"{sum_crane_cycle / n_sefer:.2f}" if n_sefer else "—"))
        self.consol_result_table.setItem(r, 4,  _avg(f"{sum_crane_comp / n_sefer:.1f}" if n_sefer else "—"))
        self.consol_result_table.setItem(r, 5,  _avg(f"{total_fl_comp_akuo / n_sefer:.1f}" if n_sefer else "—"))
        self.consol_result_table.setItem(r, 6,  _avg(f"{avg_mix_cond:.1f}" if n_sefer else "—"))
        self.consol_result_table.setItem(r, 7,  _avg(f"{sum_alv_with / n_sefer:.1f}" if n_sefer else "—"))
        self.consol_result_table.setItem(r, 8,  _avg(f"{gen_uralv_with:.2f}", C_AVG_VAL))
        self.consol_result_table.setItem(r, 9,  _avg(f"{avg_crane_util:.2f}", C_AVG_VAL))
        self.consol_result_table.setItem(r, 10, _avg(f"{avg_akuo_consol:.4f}", C_AVG_VAL))

        self.lbl_consol_avg.setText(
            f"Genel URALV (şarj dahil): {gen_uralv_with:.2f} %   |   "
            f"Toplam TEU: {grand_teu}"
        )

    # ── Diğer tablar ─────────────────────────────────────────

    def _build_params_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)

        fl_group = QGroupBox("Forklift Parametreleri")
        fl_form  = QFormLayout()

        self.max_speed_empty  = self._dbl(5.0)
        self.max_speed_loaded = self._dbl(3.0)
        self.acc_empty        = self._dbl(1.2)
        self.acc_loaded       = self._dbl(0.8)
        self.dec_empty        = self._dbl(1.5)
        self.dec_loaded       = self._dbl(1.0)
        self.load_time        = self._dbl(20.0)
        self.unload_time      = self._dbl(15.0)
        self.kinematics       = QComboBox()
        self.kinematics.addItem("Onceden frenleme (fiziksel)", "anticipate")
        self.kinematics.addItem("FlexTerm/FlexSim (girdikten sonra)", "flexsim")
        self.num_containers   = QSpinBox()
        self.num_containers.setRange(1, 100000)
        self.num_containers.setValue(10)

        fl_form.addRow("Bos max hiz (m/s)",       self.max_speed_empty)
        fl_form.addRow("Dolu max hiz (m/s)",      self.max_speed_loaded)
        fl_form.addRow("Bos ivme (m/s2)",         self.acc_empty)
        fl_form.addRow("Dolu ivme (m/s2)",        self.acc_loaded)
        fl_form.addRow("Bos fren ivmesi (m/s2)",  self.dec_empty)
        fl_form.addRow("Dolu fren ivmesi (m/s2)", self.dec_loaded)
        fl_form.addRow("Loading suresi (s)",       self.load_time)
        fl_form.addRow("Unloading suresi (s)",     self.unload_time)
        fl_form.addRow("Hiz gecis kinematigi",     self.kinematics)
        fl_form.addRow("Konteyner adedi",          self.num_containers)
        fl_group.setLayout(fl_form)

        bat_group = QGroupBox("Batarya / Sarj")
        bat_form  = QFormLayout()

        self.chk_battery = QCheckBox("Sarj simulasyonunu etkinlestir")
        self.chk_battery.setChecked(True)
        self.chk_battery.stateChanged.connect(self._on_battery_toggled)

        self.battery_work_time_min   = self._dbl(45.0)
        self.battery_charge_time_min = self._dbl(6.0)
        self.num_chargers = QSpinBox()
        self.num_chargers.setRange(1, 100)
        self.num_chargers.setValue(1)

        bat_form.addRow("",                      self.chk_battery)
        bat_form.addRow("Calisma suresi (dk)",   self.battery_work_time_min)
        bat_form.addRow("Sarj suresi (dk)",      self.battery_charge_time_min)
        bat_form.addRow("Sarj istasyonu adedi",  self.num_chargers)
        bat_group.setLayout(bat_form)

        crane_group = QGroupBox("Crane Parametreleri")
        crane_form  = QFormLayout()
        self.crane_lift_time = self._dbl(220.0)
        self.buffer_size = QSpinBox()
        self.buffer_size.setRange(1, 100)
        self.buffer_size.setValue(2)
        crane_form.addRow("Lift suresi (s)",      self.crane_lift_time)
        crane_form.addRow("Buffer kapasitesi",    self.buffer_size)
        crane_group.setLayout(crane_form)

        io_row = QHBoxLayout()
        btn_save = QPushButton("Parametreleri Kaydet")
        btn_load = QPushButton("Parametreleri Yukle")
        btn_save.clicked.connect(self.save_inputs)
        btn_load.clicked.connect(self.load_inputs)
        io_row.addWidget(btn_save)
        io_row.addWidget(btn_load)

        layout.addWidget(fl_group)
        layout.addWidget(bat_group)
        layout.addWidget(crane_group)
        layout.addLayout(io_row)
        layout.addStretch()
        return tab

    def _build_route_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)
        grp    = QGroupBox("Istif Sahasi -> Crane Segmentleri")
        vbox   = QVBoxLayout(grp)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([
            "Segment Adi", "Mesafe (m)",
            "Bos hiz lmt (m/s)", "Dolu hiz lmt (m/s)"
        ])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

        btn_row = QHBoxLayout()
        b_add    = QPushButton("Segment Ekle")
        b_remove = QPushButton("Secili Segmenti Sil")
        b_sample = QPushButton("Ornek Veri Yukle")
        b_add.clicked.connect(lambda: self.add_segment_row())
        b_remove.clicked.connect(self.remove_selected_row)
        b_sample.clicked.connect(self.load_sample_data)
        btn_row.addWidget(b_add)
        btn_row.addWidget(b_remove)
        btn_row.addWidget(b_sample)

        vbox.addWidget(self.table)
        vbox.addLayout(btn_row)
        layout.addWidget(grp)
        return tab

    def _build_sim_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)

        ctrl = QHBoxLayout()
        btn_run   = QPushButton("Simulasyonu Baslat")
        btn_clear = QPushButton("Log Temizle")
        btn_run.clicked.connect(self.run_simulation)
        btn_clear.clicked.connect(self.clear_log)
        ctrl.addWidget(btn_run)
        ctrl.addWidget(btn_clear)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)

        layout.addLayout(ctrl)
        layout.addWidget(QLabel("Simulasyon Logu:"))
        layout.addWidget(self.log_box)
        return tab

    def _build_results_tab(self):
        tab    = QWidget()
        layout = QVBoxLayout(tab)

        fl_grp  = QGroupBox("Forklift Ozet")
        fl_grid = QGridLayout()

        self.lbl_total_time        = QLabel("-")
        self.lbl_idle_time         = QLabel("-")
        self.lbl_charging_time     = QLabel("-")
        self.lbl_waiting_crane     = QLabel("-")
        self.lbl_cycles            = QLabel("-")
        self.lbl_gross_util        = QLabel("-")
        self.lbl_uralv_with_charge = QLabel("-")
        self.lbl_akuo              = QLabel("-")
        self.lbl_productive_util   = QLabel("-")
        self.lbl_dist_laden        = QLabel("-")
        self.lbl_dist_empty        = QLabel("-")
        self.lbl_dist_total        = QLabel("-")

        rows = [
            ("Toplam sure",
             self.lbl_total_time),
            ("Idle sure",
             self.lbl_idle_time),
            ("Charging sure",
             self.lbl_charging_time),
            ("Crane bekleme sure (waiting_crane)",
             self.lbl_waiting_crane),
            ("Tamamlanan cevrim",
             self.lbl_cycles),
            ("URALV (sarj dahil)  = (load+laden+unload+empty+charge) / crane completion",
             self.lbl_uralv_with_charge),
            ("AKUO = FL / crane_busy  [>1 → kapasite aşımı]",
             self.lbl_akuo),
            ("Dolu seyahat mesafesi",
             self.lbl_dist_laden),
            ("Bos seyahat mesafesi",
             self.lbl_dist_empty),
            ("Toplam gidilen mesafe",
             self.lbl_dist_total),
        ]
        for rr, (lbl_text, widget) in enumerate(rows):
            fl_grid.addWidget(QLabel(lbl_text), rr, 0)
            fl_grid.addWidget(widget,           rr, 1)
        fl_grp.setLayout(fl_grid)

        crane_grp  = QGroupBox("Crane Ozet")
        crane_grid = QGridLayout()
        self.lbl_crane_lifts          = QLabel("-")
        self.lbl_crane_busy_time      = QLabel("-")
        self.lbl_crane_idle_time      = QLabel("-")
        self.lbl_crane_process_rate   = QLabel("-")
        crane_grid.addWidget(QLabel("Tamamlanan lift"),                       0, 0)
        crane_grid.addWidget(self.lbl_crane_lifts,                            0, 1)
        crane_grid.addWidget(QLabel("Toplam mesgul sure"),                    1, 0)
        crane_grid.addWidget(self.lbl_crane_busy_time,                        1, 1)
        crane_grid.addWidget(QLabel("Buffer bekleme suresi"),                 2, 0)
        crane_grid.addWidget(self.lbl_crane_idle_time,                        2, 1)
        crane_grid.addWidget(QLabel("Crane Processing Rate = busy / completion"), 3, 0)
        crane_grid.addWidget(self.lbl_crane_process_rate,                         3, 1)
        crane_grp.setLayout(crane_grid)

        self.results_box = QTextEdit()
        self.results_box.setReadOnly(True)

        layout.addWidget(fl_grp)
        layout.addWidget(crane_grp)
        layout.addWidget(QLabel("State Sureleri (Forklift):"))
        layout.addWidget(self.results_box)
        return tab

    # ── Helpers ─────────────────────────────────────────────

    def _dbl(self, value, min_val=0.0, max_val=999999.0, decimals=3):
        box = QDoubleSpinBox()
        box.setRange(min_val, max_val)
        box.setDecimals(decimals)
        box.setValue(value)
        return box

    def _on_battery_toggled(self, state):
        enabled = bool(state)
        self.battery_work_time_min.setEnabled(enabled)
        self.battery_charge_time_min.setEnabled(enabled)
        self.num_chargers.setEnabled(enabled)

    def log(self, text):
        self.log_box.append(text)
        QApplication.processEvents()

    def clear_log(self):
        self.log_box.clear()

    def clear_results(self):
        self.results_box.clear()
        for lbl in (
            self.lbl_total_time, self.lbl_idle_time, self.lbl_charging_time,
            self.lbl_waiting_crane, self.lbl_cycles,
            self.lbl_gross_util, self.lbl_uralv_with_charge,
            self.lbl_akuo, self.lbl_productive_util,
            self.lbl_dist_laden, self.lbl_dist_empty, self.lbl_dist_total,
            self.lbl_crane_lifts, self.lbl_crane_busy_time,
            self.lbl_crane_idle_time, self.lbl_crane_process_rate,
        ):
            lbl.setText("-")

    def add_segment_row(self, name="Seg", distance="30", v_empty="5", v_loaded="3"):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(str(name)))
        self.table.setItem(row, 1, QTableWidgetItem(str(distance)))
        self.table.setItem(row, 2, QTableWidgetItem(str(v_empty)))
        self.table.setItem(row, 3, QTableWidgetItem(str(v_loaded)))

    def remove_selected_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def load_sample_data(self):
        self.table.setRowCount(0)
        for row in [
            ("1",  18, 2.5, 2.5),
            ("2",  14, 8.33, 6.0),
            ("3",  18, 2.5, 2.5),
        ]:
            self.add_segment_row(*row)

    def get_params(self):
        return {
            "max_speed_empty":     self.max_speed_empty.value(),
            "max_speed_loaded":    self.max_speed_loaded.value(),
            "acc_empty":           self.acc_empty.value(),
            "acc_loaded":          self.acc_loaded.value(),
            "dec_empty":           self.dec_empty.value(),
            "dec_loaded":          self.dec_loaded.value(),
            "load_time":           self.load_time.value(),
            "unload_time":         self.unload_time.value(),
            "battery_work_time":   self.battery_work_time_min.value()   * 60.0,
            "battery_charge_time": self.battery_charge_time_min.value() * 60.0,
            "crane_lift_time":     self.crane_lift_time.value(),
            "kinematics":          self.kinematics.currentData(),
        }

    def get_segments(self):
        segments = []
        for row in range(self.table.rowCount()):
            try:
                name     = self.table.item(row, 0).text().strip()
                dist     = float(self.table.item(row, 1).text())
                v_empty  = float(self.table.item(row, 2).text())
                v_loaded = float(self.table.item(row, 3).text())
                if dist <= 0:
                    raise ValueError("Mesafe > 0 olmali.")
                if v_empty < 0 or v_loaded < 0:
                    raise ValueError("Hiz limitleri negatif olamaz.")
                segments.append(Segment(name, dist, v_empty, v_loaded))
            except Exception:
                raise ValueError(f"{row+1}. segment satirinda veri hatasi var.")
        return segments

    def save_inputs(self):
        segments = [
            {
                "name":     self.table.item(r, 0).text(),
                "distance": self.table.item(r, 1).text(),
                "v_empty":  self.table.item(r, 2).text(),
                "v_loaded": self.table.item(r, 3).text(),
            }
            for r in range(self.table.rowCount())
        ]
        data = {
            "forklift": {
                "max_speed_empty":   self.max_speed_empty.value(),
                "max_speed_loaded":  self.max_speed_loaded.value(),
                "acc_empty":         self.acc_empty.value(),
                "acc_loaded":        self.acc_loaded.value(),
                "dec_empty":         self.dec_empty.value(),
                "dec_loaded":        self.dec_loaded.value(),
                "load_time":         self.load_time.value(),
                "unload_time":       self.unload_time.value(),
                "num_containers":    self.num_containers.value(),
                "kinematics":        self.kinematics.currentData(),
            },
            "battery": {
                "enabled":                 self.chk_battery.isChecked(),
                "battery_work_time_min":   self.battery_work_time_min.value(),
                "battery_charge_time_min": self.battery_charge_time_min.value(),
                "num_chargers":            self.num_chargers.value(),
            },
            "crane": {
                "crane_lift_time": self.crane_lift_time.value(),
                "buffer_size":     self.buffer_size.value(),
            },
            "segments": segments,
        }
        path, _ = QFileDialog.getSaveFileName(
            self, "Parametreleri Kaydet", "sim_params.json", "JSON (*.json)"
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        QMessageBox.information(self, "Kaydedildi", f"Kaydedildi:\n{path}")

    def load_inputs(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Parametreleri Yukle", "", "JSON (*.json)"
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            fl = data.get("forklift", {})
            self.max_speed_empty.setValue(fl.get("max_speed_empty",   5.0))
            self.max_speed_loaded.setValue(fl.get("max_speed_loaded", 3.0))
            self.acc_empty.setValue(fl.get("acc_empty",   1.2))
            self.acc_loaded.setValue(fl.get("acc_loaded", 0.8))
            self.dec_empty.setValue(fl.get("dec_empty",   1.5))
            self.dec_loaded.setValue(fl.get("dec_loaded", 1.0))
            self.load_time.setValue(fl.get("load_time",   20.0))
            self.unload_time.setValue(fl.get("unload_time", 15.0))
            self.num_containers.setValue(fl.get("num_containers", 10))
            _ki = self.kinematics.findData(fl.get("kinematics", "anticipate"))
            self.kinematics.setCurrentIndex(max(_ki, 0))

            bat = data.get("battery", {})
            self.chk_battery.setChecked(bat.get("enabled", True))
            self.battery_work_time_min.setValue(bat.get("battery_work_time_min", 45.0))
            self.battery_charge_time_min.setValue(bat.get("battery_charge_time_min", 6.0))
            self.num_chargers.setValue(bat.get("num_chargers", 1))

            cr = data.get("crane", {})
            self.crane_lift_time.setValue(cr.get("crane_lift_time", 220.0))
            self.buffer_size.setValue(cr.get("buffer_size", 2))

            segs = data.get("segments", [])
            if segs:
                self.table.setRowCount(0)
                for seg in segs:
                    self.add_segment_row(
                        seg.get("name", "Seg"),
                        seg.get("distance", "30"),
                        seg.get("v_empty",  "5"),
                        seg.get("v_loaded", "3"),
                    )
            QMessageBox.information(self, "Yuklendi", f"Yuklendi:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Yukleme Hatasi", str(e))

    # ── Animasyonlu simulasyon ───────────────────────────────

    def run_simulation(self):
        try:
            self._step_timer.stop()
            self.clear_log()
            self.clear_results()

            params         = self.get_params()
            route_to_crane = self.get_segments()
            if not route_to_crane:
                raise ValueError("En az 1 segment tanimlanmali.")

            route_to_yard = [
                Segment(seg.name + "_ret", seg.distance,
                        seg.speed_limit_empty, seg.speed_limit_loaded)
                for seg in reversed(route_to_crane)
            ]

            battery_enabled = self.chk_battery.isChecked()
            num_chargers    = self.num_chargers.value()

            if not battery_enabled:
                params["battery_work_time"]   = float("inf")
                params["battery_charge_time"] = 0.0

            num_containers = self.num_containers.value()
            buffer_size    = self.buffer_size.value()
            self._gercek_sure_s = params["crane_lift_time"] * num_containers

            self.anim_widget.reset(route_to_crane, num_containers, buffer_size)

            self._env     = simpy.Environment()
            charger       = simpy.Resource(self._env, capacity=num_chargers) if battery_enabled else None
            buffer        = simpy.Container(self._env, capacity=buffer_size, init=0)

            self._crane = Crane(
                env=self._env, name="Crane-1", params=params,
                buffer=buffer, num_containers=num_containers,
                log_callback=self.log,
                anim_callback=self._push_anim_state,
            )
            self._forklift = Forklift(
                env=self._env, name="Forklift-1", params=params,
                route_to_crane=route_to_crane, route_to_yard=route_to_yard,
                buffer=buffer, charger_resource=charger,
                log_callback=self.log,
                anim_callback=self._push_anim_state,
                num_containers=num_containers,
            )

            self._env.process(self._forklift.cycle_process(num_containers))
            self._env.process(self._crane.run_process())

            self._sim_end_event = self._crane.completion_event
            self._step_timer.start()
            self.btn_skip_anim.setEnabled(True)
            self.lbl_anim_status.setText("Simulasyon caliyor…")

        except Exception as e:
            QMessageBox.critical(self, "Hata", str(e))

    def _sim_step(self):
        if self._env is None:
            return
        if (self._forklift is not None
                and self._forklift.sim_end_event.triggered
                and self._crane._fl_done_time is None):
            self._crane._fl_done_time = self._forklift.completion_time

        if self._sim_end_event.triggered:
            self._step_timer.stop()
            self.btn_skip_anim.setEnabled(False)
            self.lbl_anim_status.setText(
                f"Simulasyon tamamlandi – {self._env.now:.1f} s"
            )
            self._push_anim_state()
            self.show_results(
                self._forklift.get_statistics(),
                self._crane.get_statistics(),
            )
            return
        try:
            self._env.step()
        except simpy.core.EmptySchedule:
            self._step_timer.stop()
            self.lbl_anim_status.setText("Simulasyon bitti (bos kuyruk).")

    def _skip_animation(self):
        if self._env is None:
            return
        self._step_timer.stop()
        self.btn_skip_anim.setEnabled(False)
        self.lbl_anim_status.setText("Simülasyon tamamlanıyor (skip)…")
        QApplication.processEvents()

        if (self._forklift.sim_end_event.triggered
                and self._crane._fl_done_time is None):
            self._crane._fl_done_time = self._forklift.completion_time

        try:
            while not self._sim_end_event.triggered:
                self._env.step()
        except simpy.core.EmptySchedule:
            pass

        self.lbl_anim_status.setText(
            f"Simulasyon tamamlandi (skip) – {self._env.now:.1f} s"
        )
        self._push_anim_state()
        self.show_results(
            self._forklift.get_statistics(),
            self._crane.get_statistics(),
        )

    def _push_anim_state(self):
        if self._forklift is None or self._crane is None:
            return
        fl = self._forklift
        cr = self._crane
        self.anim_widget.update_state({
            "sim_time":        self._env.now,
            "forklift_state":  fl.state.value,
            "speed":           fl.speed,
            "loaded":          fl.loaded,
            "segment_index":   fl.current_segment,
            "segment_frac":    fl.segment_frac,
            "stack_remaining": fl.stack_remaining,
            "buffer_level":    fl.buffer.level,
            "crane_busy":      cr.busy,
            "crane_lifts":     cr.completed_lifts,
        })

    # ── Sonuclar tabı ────────────────────────────────────────

    def show_results(self, fl, crane_stats):
        fl_comp    = fl['completion_time']
        crane_comp = crane_stats['completion_time']
        total      = fl['total_time']
        charging   = fl['charging_time']
        idle       = fl['idle_time']
        waiting    = fl['waiting_crane_time']

        # URALV paydasi ekranda crane completion olarak kullanilir.
        alv_with, _alv_no, _fl_denom_with, _denom_no, _fl_uralv_with, _uralv_no = \
            compute_uralv(fl)
        denom_with = crane_comp
        uralv_with = (alv_with / denom_with * 100.0) if denom_with > 0 else 0.0

        crane_busy = crane_stats['total_busy_time']
        if crane_busy > 0 and fl_comp > crane_busy:
            akuo = fl_comp / crane_busy
        else:
            akuo = None

        crane_proc_rate = (crane_stats['total_busy_time'] / crane_comp) if crane_comp > 0 else 0.0
        lifts_in_fl     = crane_stats['lifts_within_fl_time']

        self.lbl_total_time.setText(
            f"FL: {fl_comp:.2f} s  |  Crane: {crane_comp:.2f} s"
        )
        self.lbl_idle_time.setText(f"{idle:.2f} s")
        self.lbl_charging_time.setText(f"{charging:.2f} s")
        self.lbl_waiting_crane.setText(f"{waiting:.2f} s")
        self.lbl_cycles.setText(str(fl["completed_cycles"]))
        self.lbl_gross_util.setText(f"{fl['gross_utilization']*100:.2f} %")
        self.lbl_uralv_with_charge.setText(
            f"{uralv_with:.2f} %  "
            f"(pay={alv_with:.1f} s / Crane Completion={denom_with:.1f} s)"
        )
        self.lbl_productive_util.setText(f"{fl['productive_utilization']*100:.2f} %")
        self.lbl_dist_laden.setText(f"{fl['distance_laden']:.1f} m")
        self.lbl_dist_empty.setText(f"{fl['distance_empty']:.1f} m")
        self.lbl_dist_total.setText(f"{fl['distance_total']:.1f} m")
        self.lbl_crane_lifts.setText(str(lifts_in_fl))
        self.lbl_crane_busy_time.setText(f"{crane_stats['total_busy_time']:.2f} s")
        self.lbl_crane_idle_time.setText(f"{crane_stats['total_idle_time']:.2f} s")
        self.lbl_crane_process_rate.setText(f"{crane_proc_rate:.4f}")

        if akuo is not None and akuo > 1.0:
            self.lbl_akuo.setText(f"{akuo:.4f}  ⚠️ Kapasite aşımı — ALV yetişemiyor")
            self.lbl_akuo.setStyleSheet("color: #c0392b; font-weight: bold;")
        elif akuo is not None:
            self.lbl_akuo.setText(f"{akuo:.4f}  ✓ ALV yetişti")
            self.lbl_akuo.setStyleSheet("color: #27ae60; font-weight: bold;")
        else:
            self.lbl_akuo.setText("—")
            self.lbl_akuo.setStyleSheet("")

        lines = ["=== FORKLIFT STATE SURELERI ==="]
        for state in VehicleState:
            t   = fl['state_times'][state]
            pct = (t / total * 100) if total > 0 else 0
            lines.append(f"  {state.value:25s}: {t:10.2f} s  ({pct:5.1f}%)")

        lines += [
            "",
            "=== URALV DETAY (FlexSim uyumlu) ===",
            f"  Loading          : {fl['state_times'][VehicleState.LOADING]:.2f} s",
            f"  Laden Travel     : {fl['state_times'][VehicleState.LADEN_TRAVEL]:.2f} s",
            f"  Unloading        : {fl['state_times'][VehicleState.UNLOADING]:.2f} s",
            f"  Empty Travel     : {fl['state_times'][VehicleState.EMPTY_TRAVEL]:.2f} s",
            f"  Charging         : {charging:.2f} s",
            f"  ─────────────────────────────────",
            f"  Pay (w/ charge)  : {alv_with:.2f} s",
            f"  Payda            : {denom_with:.2f} s   [Crane Completion]",
            f"  URALV w/ charge  : {uralv_with:.2f} %",
            "",
            "=== MESAFE ===",
            f"  Dolu seyahat   : {fl['distance_laden']:.1f} m",
            f"  Bos seyahat    : {fl['distance_empty']:.1f} m",
            f"  Toplam mesafe  : {fl['distance_total']:.1f} m",
        ]
        self.results_box.setPlainText("\n".join(lines))


# ============================================================
# MAIN
# ============================================================

def main():
    app = QApplication(sys.argv)
    w = SimulatorWindow()
    w.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
