"""Makale Tablo 2-4: Sim23 ile URALV ve tezdeki FlexTerm sonuçlarıyla (Tablo 8.1-8.3) karşılaştırma.

Girdiler
  all_configs.json                 : araç, vinç, batarya ve rota ayarları
                                     (ivme 0.64 / fren 1.55 m/s², boş ve yüklü; kinematics = "flexsim")
  recorded_operation_batches.json  : kayıtlı seferler (TEU, gerçek süre saat), kalibrasyon yok

URALV (tezle aynı yöntem)
  - her sefer ayrı simüle edilir; ALV iş süresi H = boş seyir + alma + yüklü seyir + bırakma
  - şarj: H + INT(H / 2700) * 360   (her tam 45 dk için 6 dk)
  - yükleme / tahliye: URALV = Σ(şarjlı süre) / Σ(kayıtlı süre)
  - karma: rıhtımın ortalama seferi (ort. yükleme TEU + ort. tahliye TEU, ort. süre)

Ayarlar
  makale        : all_configs.json olduğu gibi
  onceden_fren  : aynısı, ama hız değişimi bir sonraki segmentten önce tamamlanır (kinematics="anticipate")

Kullanım: python tez_yontemi_karsilastirma.py
Çıktı:    tez_yontemi_sonuclari.json
"""
import copy, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
import Sim23 as S                             # noqa: E402
import run_simulation_json_batches as R       # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
MODLAR = ("makale", "onceden_fren")
AD = {"loading": "Tablo 2 / tez 8.1 Yükleme", "discharge": "Tablo 3 / tez 8.2 Tahliye",
      "mixed": "Tablo 4 / tez 8.3 Karma"}


def ayarla(c, mod):
    c = copy.deepcopy(c)
    if mod == "onceden_fren":
        c["forklift"]["kinematics"] = "anticipate"
    return c


def mesgul(c, teu, saat):
    """Bataryasız tek sefer; ALV iş süresi (s)."""
    p = R.to_params(c)
    p["battery_work_time"] = float("inf")
    p["battery_charge_time"] = 0.0
    p["crane_lift_time"] = saat * 3600.0 / teu
    segs = [S.Segment(s["name"], float(s["distance"]), float(s["v_empty"]), float(s["v_loaded"]))
            for s in c["segments"]]
    fl, _ = S.run_headless(p, segs, False, 1, teu, c["crane"]["buffer_size"])
    st, V = fl["state_times"], S.VehicleState
    return st[V.EMPTY_TRAVEL] + st[V.LOADING] + st[V.LADEN_TRAVEL] + st[V.UNLOADING]


def sarjli(h):
    return h + int(h / 2700) * 360


def hesapla(cfg, kayit, mod):
    out = {"loading": {}, "discharge": {}, "mixed": {}}
    for op, uyg in (("loading", R.apply_loading_scenario), ("discharge", R.apply_discharge_scenario)):
        for q in R.QUAYS:
            k = R.quay_key(q)
            rows = kayit[op][k]
            base = ayarla(cfg[op][k], mod)
            den = sum(r["time_hours"] * 3600 for r in rows)
            out[op][q] = [100 * sum(sarjli(mesgul(uyg(base, sc), r["teu"], r["time_hours"])) for r in rows) / den
                          for sc in R.SCENARIOS]
    for q in R.QUAYS:
        k = R.quay_key(q)
        m = kayit["mixed_average"][k]
        tl, td, e = m["load_teu"], m["discharge_teu"], m["time_hours"]
        vals = []
        for sc in R.SCENARIOS:
            cl = R.apply_loading_scenario(ayarla(cfg["loading"][k], mod), sc)
            cd = R.apply_discharge_scenario(ayarla(cfg["discharge"][k], mod), sc)
            h = mesgul(cl, tl, e * tl / (tl + td)) + mesgul(cd, td, e * td / (tl + td))
            vals.append(100 * sarjli(h) / (e * 3600))
        out["mixed"][q] = vals
    return out


def main():
    cfg = json.load(open("all_configs.json", encoding="utf-8"))
    kayit = json.load(open("recorded_operation_batches.json", encoding="utf-8"))

    print("Senaryo 1, seferlerin toplam ALV iş süresi: Python / tezdeki FlexTerm")
    for op in ("loading", "discharge"):
        for q in R.QUAYS:
            k = R.quay_key(q)
            rows = kayit[op][k]
            fx = sum(r["flexterm_alv_s"] for r in rows)
            hat = []
            for m in MODLAR:
                py = sum(mesgul(ayarla(cfg[op][k], m), r["teu"], r["time_hours"]) for r in rows)
                hat.append(f"{m} {100 * (py - fx) / fx:+5.1f}%")
            print(f"  {op:9} R{q} ({len(rows)} sefer): " + " | ".join(hat))

    sonuc = {m: hesapla(cfg, kayit, m) for m in MODLAR}
    for m in MODLAR:
        print(f"\n##### {m}")
        for op in ("loading", "discharge", "mixed"):
            print(f"== {AD[op]}: Python / Tez / Fark (yp), senaryo 1..8 ==")
            e = []
            for q in R.QUAYS:
                cells = []
                for v, r in zip(sonuc[m][op][q], R.REFERENCES[op][q]):
                    cells.append(f"{v:6.2f}/{r:6.2f}/{v - r:+5.2f}")
                    e.append(abs(v - r))
                print(q, " ".join(cells))
            print(f"  ort. mutlak fark {sum(e) / len(e):.2f} yp, en büyük {max(e):.2f} yp, ≤1 yp: {sum(x <= 1 for x in e)}/32")
    json.dump(sonuc, open("tez_yontemi_sonuclari.json", "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
