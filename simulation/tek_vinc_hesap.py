"""Tablo 2-4'ü yalnız tek vinçli seferlerle yeniden hesaplar.

Kaynak: liman işletmecisinin ham Excel kaydı (yayımlanmadı), sayfa "konteyner net"
  (Rıhtım, Vinç Sayısı, Net Opr. Süre [saat.dakika], tahliye/yükleme TEU).
recorded_operation_batches.json'daki her yükleme/tahliye seferi Excel'deki satırıyla
(TEU ve süre) eşleştirilir; vinç sayısı 1 olmayanlar çıkarılır. Karma ortalama, rıhtımın
tek vinçli karma seferlerinden yeniden hesaplanır (TEU tam sayıya, süre 2 haneye yuvarlanır).
URALV yöntemi tez_yontemi_karsilastirma.py ile aynıdır.

Gerekli: xlrd (pip install xlrd). Excel yolu ilk argümanla verilebilir; Excel yoksa
recorded_operation_batches_tek_vinc.json olduğu gibi kullanılır.
Çıktılar: recorded_operation_batches_tek_vinc.json, tek_vinc_sonuclari.json
"""
import copy, json, os, statistics, sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
import run_simulation_json_batches as R       # noqa: E402
import tez_yontemi_karsilastirma as T         # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
XLS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    HERE, "..", "data", "raw_port_records.xls")


def saat(x):
    """Excel'deki saat.dakika (ör. 2.49 = 2 sa 49 dk) -> ondalık saat."""
    h = int(x)
    return h + round((x - h) * 100) / 60


def excel_seferleri():
    import xlrd
    s = xlrd.open_workbook(XLS).sheet_by_name("konteyner net")
    out = []
    for r in range(2, s.nrows):
        v = [s.cell_value(r, c) for c in range(s.ncols)]
        if not v[0] or v[19] in ("", 0, 0.0):
            continue
        t_teu, y_teu = int(v[33] or 0), int(v[36] or 0)
        tip = "loading" if t_teu == 0 else "discharge" if y_teu == 0 else "mixed"
        out.append(dict(gemi=v[0], sefer=v[7], rihtim=int(v[10]), vinc=int(v[21] or 0),
                        saat=saat(v[19]), tip=tip, t_teu=t_teu, y_teu=y_teu))
    return out


def kayit_olustur():
    ex = excel_seferleri()
    kayit = json.load(open("recorded_operation_batches.json", encoding="utf-8"))
    yeni = {"_aciklama": "Yalnız tek vinçli seferler (Excel 'konteyner net', Vinç Sayısı = 1). "
                         + kayit["_aciklama"],
            "loading": {}, "discharge": {}, "mixed_average": {}}
    for op in ("loading", "discharge"):
        for q in R.QUAYS:
            k = R.quay_key(q)
            aday = [e for e in ex if e["tip"] == op and e["rihtim"] == q]
            tut = []
            for r in kayit[op][k]:
                teu_k = "y_teu" if op == "loading" else "t_teu"
                m = [e for e in aday if e[teu_k] == r["teu"] and abs(e["saat"] - r["time_hours"]) < 0.02]
                if len(m) != 1:
                    raise SystemExit(f"eşleşmedi: {op} {k} {r}")
                aday.remove(m[0])
                if m[0]["vinc"] == 1:
                    # süre ham Excel'den alınır (kayıtlı JSON'da iki sefer 1 dk farklı)
                    tut.append({**r, "time_hours": m[0]["saat"]})
                else:
                    print(f"çıkarıldı: {op} R{q} {r['teu']} TEU {r['time_hours']:.2f} sa ({m[0]['vinc']} vinç, {m[0]['gemi']})")
            yeni[op][k] = tut
    for q in R.QUAYS:
        g = [e for e in ex if e["tip"] == "mixed" and e["rihtim"] == q and e["vinc"] == 1]
        yeni["mixed_average"][R.quay_key(q)] = {
            "load_teu": round(statistics.mean(e["y_teu"] for e in g)),
            "discharge_teu": round(statistics.mean(e["t_teu"] for e in g)),
            "time_hours": round(statistics.mean(e["saat"] for e in g), 2),
            "seferler": len(g)}
        print(f"karma R{q}: tüm {kayit['mixed_average'][R.quay_key(q)]} -> tek vinç {yeni['mixed_average'][R.quay_key(q)]}")
    json.dump(yeni, open("recorded_operation_batches_tek_vinc.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return yeni


def main():
    if os.path.exists(XLS):
        yeni = kayit_olustur()
    else:
        print(f"Excel bulunamadı ({XLS}); recorded_operation_batches_tek_vinc.json kullanılıyor.")
        yeni = json.load(open("recorded_operation_batches_tek_vinc.json", encoding="utf-8"))

    cfg = json.load(open("all_configs.json", encoding="utf-8"))
    eski = json.load(open("tez_yontemi_sonuclari.json", encoding="utf-8"))
    sonuc = {m: T.hesapla(cfg, yeni, m) for m in T.MODLAR}
    for op in ("loading", "discharge", "mixed"):
        print(f"\n== {T.AD[op]}: tek vinç / tüm seferler (makale), senaryo 1..8 ==")
        for q in R.QUAYS:
            a, b = sonuc["makale"][op][q], eski["makale"][op][str(q)]
            print(q, " ".join(f"{x:6.2f}/{y:6.2f}" for x, y in zip(a, b)))
    json.dump(sonuc, open("tek_vinc_sonuclari.json", "w", encoding="utf-8"), indent=1)


if __name__ == "__main__":
    main()
