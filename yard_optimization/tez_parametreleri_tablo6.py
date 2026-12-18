"""Tablo 6'yı tezdeki saha parametreleriyle yeniden üretir (v3, toleranslı arama: 2 cm / ±0.01°).

Değişkenler
  RIHTIM_BOYU   : saha uzunluğu Lf (makale/Excel 200 m, tez metni 295 m)
  sıra aralığı  : dik doğrultuda konteyner sırası merkezleri arası
                  makale (v1.0.4+): 4.22 m, her yanda 0.50 m açıklık (5.0 m ALV, 2.44 m konteyner)
                  tez Excel/VBA: 4.2 m (VBA 42/cos α/2, ek pay yok)
                  tez Denk. 7.10: Wv + 2S + Wc = 5.0 + 1.4 + 2.438 = 8.838 m (6.4 m şerit)
Kullanım: python tez_parametreleri_tablo6.py <Lf> <sıra_aralığı> [pencere_m]
Çıktı:    tablo6_Lf<Lf>_D<aralık>.json
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
import konteyner_optimizer_v3 as K   # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
Lf = float(sys.argv[1])
D = float(sys.argv[2])
pencere = float(sys.argv[3]) if len(sys.argv) > 3 else 8.0

K.RIHTIM_BOYU = Lf
K.ARAÇ_GENİŞLİĞİ = D   # W_lane = (D + 2·S)/cos α, S = 0
K.S = 0.0

satir = []
for lo in range(0, 45, 5):
    r = K.toleransli_en_iyi_ara(lo, lo + 5, tol_m=0.02, tol_alfa=0.01, pencere_m=pencere)
    satir.append({"aralik": f"{lo}-{lo + 5}", **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()}})
    print(f"Lf={Lf:g} D={D:g}  {lo:2d}-{lo + 5:2d}°: {r['N']:4d} TEU @ {r['alfa']:.2f}°  a={r['a']:.2f} x={r['x']:.2f}", flush=True)
json.dump(satir, open(f"tablo6_Lf{Lf:g}_D{D:g}.json", "w", encoding="utf-8"), indent=1)
