# ALV Bandirma simulation

Code and data for the article *Impact Assessment of Automated Lifting Vehicle (ALV) on
Traditional Container Handling Operations* (B. Ayper). This release reproduces the following results from the anonymized inputs.

| Article result | Produced by | Output in `results/` |
|---|---|---|
| Tables 2–4: ALV workload ratio (URALV) per berth and scenario, single-crane calls | `simulation/tek_vinc_hesap.py` | `*_uralv_single_crane.csv` |
| Section 7.1: comparison with the FlexTerm results of the doctoral thesis, all calls | `simulation/tez_yontemi_karsilastirma.py` | `thesis_comparison_all_calls.csv` |
| Table 5 and Section 7.1: Scenario 9, one ALV serving two cranes | `simulation/senaryo9.py` | `table5_dual_crane.csv`, `scenario9_thesis_check.csv` |
| Table 6: optimum yard layout per angle interval | `yard_optimization/tez_parametreleri_tablo6.py` | `table6_yard_ground_slots_per_block.csv` |
| Tables 7–9 and A.1: fuel, energy and emissions per TEU, conventional system vs. ALV, TtW and WtW | `energy/energy_model.py` | `energy_by_operation.csv`, `energy_by_berth.csv` |

[Zenodo archive for all versions](https://doi.org/10.5281/zenodo.25277697)

**Release v1.0.4** widens the yard row spacing for Table 6 from 4.2 m to 4.22 m
(centre to centre), which leaves a nominal clearance of 0.50 m per side between a
5.0 m ALV and the neighbouring 2.44 m containers. The highest count stays at 140
ground slots per block, now reached only at 27.80°. Scenarios 1–9, the thesis
comparison and the energy model give the same results as v1.0.3, which added
Scenario 9 (one ALV serving two cranes, Table 5). The data are the same anonymized
records as in v1.0.1–v1.0.3.

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python reproduce.py             # about 10 s, plus a few minutes for Table 6
python reproduce.py --no-yard   # skip the Table 6 search
python checks/stop_check.py      # run the motion and Equation (4) checks
```

`reproduce.py` writes the tables to `results/`, compares every value with the article
(`expected/article_tables.json`) and ends with `All reproduced values match the article.`
It exits with status 1 and lists the differing cells otherwise.

The optional command `python checks/stop_check.py results/stop_checks.csv` also writes
the stopping distances for the reference rule after the results directory exists.
Run the checks with Python assertions enabled.

## Repository layout

```
simulation/
  run_simulation_json_batches.py   discrete-event model (SimPy) of ALVs serving a mobile harbour crane
  route_motion.py                 shared solver for travel time and braking
  Sim23.py, sim_animation.py       the same model with an interactive PyQt5 interface (optional)
  tez_yontemi_karsilastirma.py     scenario runner: all recorded calls, compared with the thesis
  tek_vinc_hesap.py                scenario runner: single-crane calls (Tables 2-4)
  senaryo9.py                      Scenario 9: one ALV and two cranes sharing one buffer (Table 5)
  all_configs.json                 vehicle, crane, battery and route settings per berth (Scenario 1)
  recorded_operation_batches.json          recorded calls, all
  recorded_operation_batches_tek_vinc.json recorded calls, single-crane subset
yard_optimization/
  konteyner_optimizer_v3.py        angled yard layout: container count and constrained search (Eqs. 7-17)
  tez_parametreleri_tablo6.py      Table 6 for a given yard length and row spacing
expected/
  article_tables.json              reference values for Tables 2-9 and A.1
  thesis_printed_uralv.json        values printed in the doctoral thesis (Tables 8.1-8.4)
energy/
  energy_model.py                  ALV energy from the simulated work of each call; conventional fuel; TtW and WtW
  parameters.json                  energy inputs, each with its source
reproduce.py                       runs everything and checks it against the article
```

Identifiers and comments inside the model code are partly in Turkish (for example
*rıhtım* = berth, *sefer* = vessel call, *yükleme* = loading, *tahliye* = unloading,
*vinç* = crane, *tek vinç* = single crane, *tez* = thesis).

## Data

The port data are the container handling records of Bandirma Port, berths 5–8,
2021–2022. Only the fields the model needs are published; vessel names, agents and
voyage numbers are removed. The terminal operator's raw spreadsheet is private.
Combined calls are published as berth averages. The individual combined-call
peak count (4 of 29 single-crane calls in Scenario 1) requires the original
call-level records and cannot be recovered from those averages.

`recorded_operation_batches*.json`

| Field | Meaning |
|---|---|
| `loading` / `discharge` → `No5`…`No8` | list of recorded calls per berth |
| `teu` | containers handled in the call |
| `time_hours` | net operation time of the call, decimal hours |
| `flexterm_alv_s` | ALV busy time of the same call in the FlexTerm model of the thesis, seconds |
| `mixed_average` → `No5`…`No8` | berth average of the combined loading–unloading calls (`load_teu`, `discharge_teu`, `time_hours`; in the single-crane file `seferler` = number of calls) |

`all_configs.json` (`loading` / `discharge` → berth)

| Field | Meaning |
|---|---|
| `forklift.max_speed_empty`, `max_speed_loaded` | ALV travel speeds, m/s |
| `forklift.acc_*`, `dec_*` | acceleration and deceleration, m/s² |
| `forklift.load_time`, `unload_time` | ALV pick-up and set-down times, s |
| `battery.*` | battery work time, charging time (min) and number of chargers |
| `crane.crane_lift_time` | mean crane cycle time per container, s (overwritten per call from `time_hours`/`teu`) |
| `crane.buffer_size` | containers that can wait under the crane |
| `segments[]` | route from crane to stack: segment length (m) and speed limits empty/loaded (m/s) |

The single-crane crane cycle of each call is the recorded net time divided by the
containers handled; no calibration factors are applied.

## Scenarios

Scenario 1 uses the settings above. Scenarios 2–8 change one parameter group each
(handling times, acceleration, manoeuvring area, manoeuvring speed, buffer size,
slower handling, travel speed); the changes are defined in
`apply_loading_scenario` and `apply_discharge_scenario` of
`run_simulation_json_batches.py` and described in Section 8 of the article.

Scenario 9 (`senaryo9.py`) adds a second crane to loading. As in the four
dual-crane FlexTerm models of the thesis, the ALV delivers to one two-container
buffer that releases containers to the two cranes in turn; each crane needs 190 s
per container. Each berth uses its average single-crane loading call (54, 64, 65
and 66 TEU). Charging stops the ALV during the run, and the operation ends when
both cranes have finished the last container. Table 5 reports the resulting
reduction of the recorded net duration and the share of time the cranes are busy.
For Section 7.1 the script also applies the thesis measures to all loading calls:
one minus the ALV workload ratio, and crane rates read when the ALV finishes in a
run without charging.

## Modelling notes

- **Table 6** reports ground slots in one of the four identical yard blocks. Because the
  container count is an integer step function of the layout, the search keeps, for each
  angle interval, the highest count that survives perturbations of 2 cm in *a* and *x*
  and ±0.01° in α. Rows are 4.22 m apart; the thesis workbook used 4.2 m, and
  `python yard_optimization/tez_parametreleri_tablo6.py 200 4.2` reproduces its table.
- **Energy (Tables 7–9, A.1)** uses all recorded calls (101.15 h loading, 46.15 h unloading)
  and the four berth-average combined calls (34.28 h); see the energy model below.
- **Stopping distance.** The solver works backward from the destination. At each
  boundary it limits speed to √(2bR), where b is the positive braking magnitude
  and R is the remaining distance in metres. The vehicle can begin braking
  several segments before the stop. For intermediate limits, the reference
  rule (`flexsim`) starts slowing on entry, so speed may temporarily exceed a
  lower limit. The alternative (`anticipate`) applies the limit before entry.
  The checks cover 128 combinations of route, direction and scenario per rule.
- **Working time (Equation 4).** A phase with N cycles includes N laden trips,
  N − 1 empty returns and N pick-up and set-down pairs. Travel time already
  includes all of these trips. Tables 2–4 add six minutes of charging for each
  complete 45 minutes of work. Combined calls sum the work of both phases
  before adding charging. The `workload_pct` field in the energy CSVs is
  100 × B/T, the busy-time percentage in Table A.1. It excludes charging and waiting.

## Energy model (Section 10, Tables 7–9 and A.1)

In the central case, idle power is zero. The energy model uses the following
equations for battery and grid energy.

```
E_battery = P_ALV · B + P_idle · (n_ALV · T − B)        E_grid = E_battery / η_charge
```

where *B* is the ALV busy time of the call (pick-up, set-down, laden and empty travel,
Scenario 1), *T* the recorded net operation time and *n_ALV* = ⌈*B*/*T*⌉ the number of ALVs
the call needs. With zero idle power and no interference, the battery energy
depends only on total working time. The conventional system keeps the article's method. Results are
given per TEU, tank-to-wheel and well-to-wheel, for central inputs and for low/high cases
that bound the ratios. Inputs and sources (`energy/parameters.json`):

| Input | Value | Source |
|---|---|---|
| ALV power while working | 87.60 kW | Article Section 10.2 (Kalmar reach stacker 587 kWh / 7.5 h, conservative; TX12 tractor 112 kWh / 12 h) |
| ALV idle power | 0 (0–5) kW | assumption |
| Charging efficiency | 0.90 (0.85–0.95) | assumption |
| Truck / stacker fuel use | 5.66 / 15.16 / 12.0 L/h (ranges 5.5–5.83, 12.0–18.33) | Article Section 10.1 |
| Diesel TtW / WTT | 2.659 / 0.624 kg CO2e/L | UK DESNZ/DEFRA conversion factors 2023, diesel (100% mineral) |
| Grid emission factor | 0.478 (0.445–0.478) kg CO2e/kWh | Türkiye ETKB consumption point factors 2022 (distribution / transmission) |

## Licence and citation

Code: MIT (see `LICENSE`). Data: CC BY 4.0. Please cite the article using the metadata
in `CITATION.cff`.
