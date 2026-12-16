# -*- coding: utf-8 -*-
"""
Konteyner Terminali Açı Optimizasyonu
Orijinal: Excel VBA + Solver (açı çözücü36.xlsm)
Python karşılığı: SciPy optimizasyon + Matplotlib görselleştirme

Koordinat sistemi: metre cinsinden
Konteyner: 6.09m (uzun kenar) x 2.44m (kısa kenar)

Düzeltmeler (v2):
  - alt_koridor_overhang_hesapla: f3 = cos(α)*1.22 bileşeni eklendi.
    VBA Overhang_işlemlerini_yap incelemesiyle doğrulandı:
      f1 = (y_1_at_270 - (y2+y3)/2_at_270-α) / 10   [ham ALV overhang]
      f3 = cos(α) * 1.22                              [konteyner kısa kenar katkısı]
      f4 = f1 + f3                                    [toplam, ikinci_yitik yoksa]
      if ikinci_yitik and f4 >= minimum: f4 = f4-f3  [ikinci_yitik varsa net=f1]
    b_first = 36.3 + 61.3*cos(α) - 92*sin(α) analitik olarak doğru —
    VBA y_2, y_3 koordinatlarından türetildi.

Düzeltmeler (v3, konteyner_optimizer.py'nin ayrı kopyası):
  - S = 0.0: VBA'da sıra aralığı 42 / cos(α) / 2 (pt*10) = 4.2 / cos(α) / 2 m.
    Bu, ARAÇ_GENİŞLİĞİ = 4.2 m ve ek güvenlik payı olmaması demektir.
    v2'deki S = 0.30 Excel referans çözümünü 140 yerine 116 TEU veriyordu.
  - Arama yöntemi: konteyner sayısı (a, b, x)'e göre basamaklı (tam sayılı)
    bir fonksiyon olduğundan differential_evolution dar 140'lık bölgeleri
    kaçırıyordu. optimize_et artık kaba ızgara + en iyi adaylar çevresinde
    ince ızgara araması yapar (deterministik, tekrarlanabilir).
  - µ(α) ve γ(α) her açıda yeniden hesaplanır (v2 ile aynı). Excel'de bu
    değerler makrolarla bir kez hesaplanıp Solver çalışırken sabit kalır;
    bu yüzden Excel çözümü (α = 44.29°, a = 47.957 m) dinamik µ ile
    a ≤ 47.76 m sınırını 0.19 m aşar. excel_modu=True bu davranışı taklit eder.
  - toleransli_en_iyi_ara(): a, x'te 2 cm ve α'da ±0.01° sapmaya dayanıklı
    en yüksek kapasite (sahada milimetrik ayar gerektiren dar tepeleri eler).
  - tablo6_ciz(): Tablo 6'yı nokta grafiği olarak tablo6_v3.png'ye çizer.
  - tablo6_uret(): 9 açı aralığı için Excel, toleranssız tepe ve toleranslı
    (makaledeki güncel Tablo 6) sonuçları yazdırır ve CSV'ye kaydeder.
"""

import sys
import io
# Windows terminallerde UTF-8 çıktısı için
if sys.stdout and sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                                  errors="replace", line_buffering=True)

import math
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyArrowPatch
from scipy.optimize import differential_evolution, minimize, NonlinearConstraint

# ─── Sabit Boyutlar ───────────────────────────────────────────────────────────
KONTEYNER_BOY   = 6.09   # metre (20-foot container)
KONTEYNER_EN    = 2.44   # metre
ARAÇ_GENİŞLİĞİ = 4.20   # metre (sıralar arası merkez-merkez mesafe)
# W_lane formülündeki güvenlik payı.
# v3: Excel/VBA ile uyum için 0 (VBA: 42 / cos(α) / 2 → 4.2 m, ek pay yok)
S               = 0.0    # metre
ALV_KÜÇÜK_R     = 3.63   # metre (küçük dönüş çemberi yarıçapı)
ALV_BÜYÜK_R     = 9.55   # metre (büyük dönüş çemberi yarıçapı)
ALV_UZUN_KENAR  = 9.20   # metre
ALV_KISA_KENAR  = 5.00   # metre

# Rıhtım sınırları
# B34: 3*µ + 2*a = 130  →  a_maks = (130 - 3*µ) / 2 = 65 - 1.5*µ
# B35: 2*(b+x) + 3*γ = 200  →  bx_maks = (200 - 3*γ) / 2 = 100 - 1.5*γ
RIHTIM_ENİ      = 130.0  # metre (toplam rıhtım eni,  3 koridor + 2 saha)
RIHTIM_BOYU     = 200.0  # metre (toplam rıhtım boyu, 3 koridor + 2 saha)


# ─── ALV Overhang Hesabı ─────────────────────────────────────────────────────

def alt_koridor_overhang_hesapla(alpha_deg: float,
                                  ikinci_yitik_var: bool = False) -> float:
    """
    γ (alt koridor dönüş boşluğu) metre cinsinden.

    VBA Overhang_işlemlerini_yap'tan türetilen formül:
      f1 = (y_1_at_270 − (y2+y3)/2_at_270−α) / 10
         = (122.6 − (36.3 + 61.3·cos α − 92·sin α)) / 10
      f3 = cos(α) · 1.22          [konteyner kısa kenar/2/10 katkısı]
      f4 = f1 + f3                 [toplam]

      minimum = 1.22·cos(α) + 5.0  [= (12.2·cos α + 50) / 10]

      if ikinci_yitik_var:
          if f4 < minimum : f4 = minimum
          else            : f4 = f4 − f3   # net = f1

    Parametreler
    ------------
    alpha_deg       : α açısı (derece)
    ikinci_yitik_var: ikinci yitik bölgesinde konteyner oluştu mu
    """
    α     = math.radians(alpha_deg)
    cos_α = math.cos(α)
    sin_α = math.sin(α)

    # f1: ham ALV overhang (b_first analitik olarak doğru — VBA'dan türetildi)
    b_first = 36.3 + 61.3 * cos_α - 92.0 * sin_α
    f1 = (122.6 - b_first) / 10.0

    # f3: konteyner kısa kenar katkısı (VBA: f3 = cos(α) * 1.22)
    f3 = cos_α * 1.22

    f4 = f1 + f3

    # Minimum sınır: araç genişliği 5m + konteyner katkısı
    minimum = 1.22 * cos_α + 5.0   # = (12.2*cos(α) + 50) / 10

    if ikinci_yitik_var:
        if f4 < minimum:
            f4 = minimum
        else:
            f4 = f4 - f3   # ikinci yitik varsa f3 geri alınır → net = f1

    return max(f4, 5.61)


def sira_cikis_overhang_hesapla(alpha_deg: float) -> float:
    """
    µ (sıra çıkış / üst koridor dönüş boşluğu) metre cinsinden.
    ALV'nin sağ dönüş sırasında üst koridora taşması.

    Parametreler
    ------------
    alpha_deg : α açısı (derece)
    """
    α = math.radians(alpha_deg)
    cos_α, sin_α, tan_α = math.cos(α), math.sin(α), math.tan(α)
    b_first = 36.3 + 36.3 * sin_α - 92.0 * cos_α
    c_last  = 122.6
    f1 = (c_last - b_first) / 10.0
    overhang = f1 - 1.22 * tan_α
    return max(overhang, 5.0)


def saha_sinirlarini_hesapla(alpha_deg: float):
    """
    α açısına bağlı saha sınırlarını hesaplar.

      a_maks  = 65  − 1.5·µ(α)
      bx_maks = 100 − 1.5·γ(α)

    Döndürür
    --------
    a_maks  : a boyutunun üst sınırı (m)
    bx_maks : b+x boyutunun üst sınırı (m)
    mu      : ALV üst koridor sıra çıkış boşluğu µ (m)
    gamma   : ALV alt koridor dönüş boşluğu γ (m)
    """
    mu    = sira_cikis_overhang_hesapla(alpha_deg)
    # ikinci_yitik_var=True: optimizer ve UI'nın çalıştığı
    # 44-45° aralığında her zaman ikinci yitik oluşur → f3 geri alınır → f1
    # Bu, bx_maks'ı biraz daha geniş tutar ve konteyner sayısını doğru verir
    gamma = alt_koridor_overhang_hesapla(alpha_deg, ikinci_yitik_var=True)
    a_maks  = RIHTIM_ENİ  / 2.0 - 1.5 * mu
    bx_maks = RIHTIM_BOYU / 2.0 - 1.5 * gamma
    return a_maks, bx_maks, mu, gamma


# ─── Konteyner Sayısı Hesabı ──────────────────────────────────────────────────

def konteyner_say(bul_x: float, bul_y: float, end_x: float, end_y: float) -> int:
    """İki nokta arasına kaç konteyner sığar (hipotenüs üzerinde)."""
    uzunluk = math.sqrt((end_x - bul_x) ** 2 + (end_y - bul_y) ** 2)
    return int(uzunluk / KONTEYNER_BOY)


def hipotenüs_konteyner_sayısı(a: float, b: float) -> int:
    """Ana hipotenüs üzerindeki konteyner sayısı."""
    return konteyner_say(0, 0, a, b)


def birinci_yitik_konteyner_sayısı(a: float, b: float,
                                    cos_α: float, tan_α: float) -> int:
    """
    Birinci yitik üçgenindeki konteyner sayısı.
    Her 2. çizgide konteynerleri sayar (araç geçiş koridoru).
    """
    x_max = a
    y_max = b
    W_lane = (ARAÇ_GENİŞLİĞİ + 2*S) / cos_α
    dy = W_lane / 2

    i = 0
    t = 0.0
    toplam = 0

    while y_max - t > dy:
        i += 1
        t = dy * i
        dx = x_max - (y_max - t) / tan_α

        if i % 2 == 0:
            toplam += konteyner_say(dx, 0, x_max, y_max - t)

    return toplam


def diğer_hipotenüsler_ve_sayısı(a: float, b: float,
                                   cos_α: float, tan_α: float,
                                   x: float, overhang: float):
    """
    İkinci bölgedeki tam hipotenüs çizgilerindeki konteyner sayısı.
    Aynı zamanda çizgi adedini de döndürür (ikinci yitik için gerekli).
    """
    y_max  = b + x
    W_lane = (ARAÇ_GENİŞLİĞİ + 2*S) / cos_α
    dy     = W_lane / 2
    kreyn_önü = y_max - overhang / 2

    toplam     = 0
    çizgi_adedi = 0
    j          = 0

    for _ in range(1, int(kreyn_önü / dy) + 1):
        j += 1
        hipo_end_y = b + j * dy

        if hipo_end_y < kreyn_önü:
            if j % 2 == 0:
                toplam += konteyner_say(0, 0, a, b)
            çizgi_adedi += 1

    return toplam, çizgi_adedi


def ikinci_yitik_konteyner_sayısı(a: float, b: float,
                                   cos_α: float, tan_α: float,
                                   x: float, overhang: float,
                                   ilk_hipot_harici_çizgi_adedi: int) -> int:
    """İkinci yitik üçgenindeki konteyner sayısı."""
    W_lane  = (ARAÇ_GENİŞLİĞİ + 2*S) / cos_α
    dy      = W_lane / 2
    y_max   = b + x
    y_gidebileceğimiz = y_max - overhang / 2

    bul_y   = (ilk_hipot_harici_çizgi_adedi + 1) * dy

    s = 0.0
    c = 0
    toplam = 0

    while y_gidebileceğimiz - (bul_y + s) > dy:
        c += 1
        s = dy * c
        g = (y_gidebileceğimiz - (bul_y + s)) / tan_α

        if c % 2 != 0:
            toplam += konteyner_say(0, bul_y + s, g, y_gidebileceğimiz)

    return toplam


def toplam_konteyner_sayısı(a: float, b: float, x: float,
                            overhang: float = None) -> int:
    """
    Tüm bölgeler dahil toplam konteyner sayısı.

    Parametreler
    ------------
    a        : Sıra üçgeninin x-boyutu (m)
    b        : Sıra üçgeninin y-boyutu (m)
    x        : İkinci üçgenin ek y-derinliği (m)
    overhang : Alt koridor dönüş boşluğu γ (m).
               None ise α'dan otomatik hesaplanır.
    """
    if a <= 0 or b <= 0 or x <= 0:
        return 0

    α_rad = math.atan2(b, a)
    cos_α = math.cos(α_rad)
    tan_α = math.tan(α_rad)

    if cos_α <= 0 or tan_α <= 0:
        return 0

    hipo   = hipotenüs_konteyner_sayısı(a, b)
    yitik1 = birinci_yitik_konteyner_sayısı(a, b, cos_α, tan_α)

    if overhang is None:
        α_deg = math.degrees(α_rad)
        # Adım 1: ikinci yitik bilinmiyor → f3 dahil γ ile hesapla
        ov1 = alt_koridor_overhang_hesapla(α_deg, ikinci_yitik_var=False)
        diğer_hipo, çizgi_adedi = diğer_hipotenüsler_ve_sayısı(
            a, b, cos_α, tan_α, x, ov1)
        yitik2 = ikinci_yitik_konteyner_sayısı(
            a, b, cos_α, tan_α, x, ov1, çizgi_adedi)
        # Adım 2: ikinci yitik oluştuysa → f3 geri alınan γ ile yeniden hesapla
        if yitik2 > 0:
            ov2 = alt_koridor_overhang_hesapla(α_deg, ikinci_yitik_var=True)
            diğer_hipo, çizgi_adedi = diğer_hipotenüsler_ve_sayısı(
                a, b, cos_α, tan_α, x, ov2)
            yitik2 = ikinci_yitik_konteyner_sayısı(
                a, b, cos_α, tan_α, x, ov2, çizgi_adedi)
    else:
        diğer_hipo, çizgi_adedi = diğer_hipotenüsler_ve_sayısı(
            a, b, cos_α, tan_α, x, overhang)
        yitik2 = ikinci_yitik_konteyner_sayısı(
            a, b, cos_α, tan_α, x, overhang, çizgi_adedi)

    return hipo + yitik1 + diğer_hipo + yitik2


# ─── Optimizasyon ─────────────────────────────────────────────────────────────

def _sinir_fonksiyonu(excel_modu: bool, mu_gamma_acısı: float):
    """
    α → (a_maks, bx_maks, µ, γ, γ_sayım) döndüren fonksiyon.

    excel_modu=False : µ(α), γ(α) her açıda yeniden hesaplanır (fiziksel olarak tutarlı).
    excel_modu=True  : µ, γ tek bir açıda (mu_gamma_acısı) hesaplanıp sabit tutulur;
                       Excel'de makroların B29/B30'a yazdığı değerlerle Solver'ın
                       çalışmasını taklit eder.
    γ_sayım: toplam_konteyner_sayısı'na verilecek overhang (None = otomatik).
    """
    if not excel_modu:
        def f(α_deg):
            a_maks, bx_maks, mu, gamma = saha_sinirlarini_hesapla(α_deg)
            return a_maks, bx_maks, mu, gamma, None
        return f
    mu_s = sira_cikis_overhang_hesapla(mu_gamma_acısı)
    ga_s = alt_koridor_overhang_hesapla(mu_gamma_acısı, ikinci_yitik_var=True)
    a_maks = RIHTIM_ENİ / 2.0 - 1.5 * mu_s
    bx_maks = RIHTIM_BOYU / 2.0 - 1.5 * ga_s
    return lambda α_deg: (a_maks, bx_maks, mu_s, ga_s, ga_s)


def en_iyi_ara(alfa_min: float, alfa_max: float,
               excel_modu: bool = False, mu_gamma_acısı: float = None,
               kaba_adim_alfa: float = 0.1, kaba_adim_m: float = 0.5,
               ince_adim_alfa: float = 0.005, ince_adim_m: float = 0.05,
               aday_sayisi: int = 15):
    """
    Toplam konteyner sayısını [alfa_min, alfa_max] aralığında maksimize eder.

    Konteyner sayısı tam sayılı, basamaklı bir fonksiyon olduğu için türev ya da
    popülasyon tabanlı yöntemler dar en iyi bölgeleri kaçırabilir. Bu fonksiyon:
      1) α, a, x üzerinde kaba bir ızgara tarar (b = a·tan α),
      2) en iyi `aday_sayisi` noktanın çevresinde ince ızgara ile arar.
    Kısıtlar: a ≤ a_maks(α), b + x ≤ bx_maks(α), alfa_min ≤ α ≤ alfa_max.

    Döndürür: dict(N, alfa, a, b, x, mu, gamma)
    """
    if mu_gamma_acısı is None:
        mu_gamma_acısı = (alfa_min + alfa_max) / 2.0
    sinir = _sinir_fonksiyonu(excel_modu, mu_gamma_acısı)
    lo = max(alfa_min, 0.01)

    def değerlendir(α_deg, a, x):
        a_maks, bx_maks, _, _, ga = sinir(α_deg)
        b = a * math.tan(math.radians(α_deg))
        if a <= 0.5 or a > a_maks + 1e-9 or x < 5.0 or b + x > bx_maks + 1e-9:
            return -1, b
        return toplam_konteyner_sayısı(a, b, x, ga), b

    # 1) Kaba ızgara
    adaylar = []
    for α_deg in np.arange(lo, alfa_max + 1e-9, kaba_adim_alfa):
        a_maks, bx_maks, _, _, _ = sinir(α_deg)
        t = math.tan(math.radians(α_deg))
        a_değerleri = np.unique(np.append(np.arange(a_maks, 0.5, -kaba_adim_m), a_maks))
        for a in a_değerleri:
            b = a * t
            x_üst = bx_maks - b
            if x_üst < 5.0:
                continue
            for x in np.unique(np.append(np.arange(x_üst, 5.0 - 1e-9, -kaba_adim_m), x_üst)):
                n, _ = değerlendir(α_deg, a, x)
                if n > 0:
                    adaylar.append((n, α_deg, a, x))
    if not adaylar:
        return None
    adaylar.sort(key=lambda r: -r[0])

    # 2) İnce ızgara (en iyi adayların çevresi)
    en_iyi = adaylar[0]
    for _, α0, a0, x0 in adaylar[:aday_sayisi]:
        for α_deg in np.arange(max(lo, α0 - kaba_adim_alfa),
                               min(alfa_max, α0 + kaba_adim_alfa) + 1e-9, ince_adim_alfa):
            a_maks, bx_maks, _, _, _ = sinir(α_deg)
            t = math.tan(math.radians(α_deg))
            a_list = np.arange(a0 - kaba_adim_m, a0 + kaba_adim_m + 1e-9, ince_adim_m)
            a_list = np.unique(np.append(np.clip(a_list, 0.5, a_maks), a_maks))
            for a in a_list:
                x_üst = bx_maks - a * t
                x_list = np.arange(x0 - kaba_adim_m, x0 + kaba_adim_m + 1e-9, ince_adim_m)
                x_list = np.unique(np.append(np.clip(x_list, 5.0, x_üst), x_üst))
                for x in x_list:
                    n, _ = değerlendir(α_deg, a, x)
                    if n > en_iyi[0]:
                        en_iyi = (n, α_deg, a, x)

    n, α_deg, a, x = en_iyi
    _, _, mu, gamma, _ = sinir(α_deg)
    return {"N": n, "alfa": α_deg, "a": a, "b": a * math.tan(math.radians(α_deg)),
            "x": x, "mu": mu, "gamma": gamma}


def optimize_et(
    alfa_min: float = 44.0,
    alfa_max: float = 45.0,
):
    """
    Toplam konteyner sayısını maksimize eden a, b, x değerlerini bulur
    (v3: ızgara + ince arama; bkz. en_iyi_ara).

    Dinamik kısıtlar (α'ya bağlı):
      a   ≤ 65  − 1.5·µ(α)
      b+x ≤ 100 − 1.5·γ(α)
      alfa_min ≤ α ≤ alfa_max
    """
    print("Optimizasyon başlıyor (ızgara + ince arama, dinamik saha sınırları)...")
    s = en_iyi_ara(alfa_min, alfa_max)
    a_opt, b_opt, x_opt = s["a"], s["b"], s["x"]
    α_opt = s["alfa"]
    a_maks_opt, bx_maks_opt, mu_opt, gamma_opt = saha_sinirlarini_hesapla(α_opt)

    print(f"\n─── Optimizasyon Sonuçları ───")
    print(f"  α           = {α_opt:.4f}°")
    print(f"  µ (sıra çıkış)   = {mu_opt:.4f} m")
    print(f"  γ (alt koridor)  = {gamma_opt:.4f} m")
    print(f"  a_maks(α)   = {a_maks_opt:.4f} m  [65 - 1.5*µ]")
    print(f"  bx_maks(α)  = {bx_maks_opt:.4f} m  [100 - 1.5*γ]")
    print(f"  a           = {a_opt:.4f} m")
    print(f"  b           = {b_opt:.4f} m")
    print(f"  x           = {x_opt:.4f} m")
    print(f"  b + x       = {b_opt + x_opt:.4f} m  (≤ {bx_maks_opt:.4f} m)")
    print(f"  Toplam konteyner = {s['N']}")
    return a_opt, b_opt, x_opt, mu_opt, gamma_opt


# Makale Tablo 6 (Excel Solver sonuçları)
EXCEL_TABLO6 = [
    ((0, 5), 2.19, 126), ((5, 10), 8.98, 124), ((10, 15), 12.91, 122),
    ((15, 20), 16.52, 139), ((20, 25), 20.50, 136), ((25, 30), 29.53, 135),
    ((30, 35), 34.76, 135), ((35, 40), 35.95, 137), ((40, 45), 44.54, 140),
]


def toleransli_en_iyi_ara(alfa_min: float, alfa_max: float,
                          tol_m: float = 0.02, tol_alfa: float = 0.01,
                          adim_alfa: float = 0.05, adim_m: float = 0.1,
                          pencere_m: float = 4.0):
    """
    Sahada uygulanabilir (ölçü sapmasına dayanıklı) en yüksek kapasiteyi arar.

    Konteyner sayısı basamaklı olduğundan bazı en iyi noktalar yalnızca çok dar
    pencerelerde oluşur (ör. 141 TEU yalnızca 34.685°–34.715° arasında). Bu
    fonksiyon bir (α, a, x) noktasının kapasitesini şu sapmaların hepsinde
    korunan en düşük değer olarak alır:
      - a ve/veya x'in tol_m kadar kısaltılması,
      - α'nın ±tol_alfa kaydırılması (b + x sabit tutularak).
    Arama: α ızgarası (adim_alfa), a ∈ [a_maks − pencere_m, a_maks],
    x ∈ [x_üst − pencere_m, x_üst] (adim_m). µ(α), γ(α) dinamik.

    Makale Tablo 6 bu fonksiyonla (tol_m = 0.02 m, tol_alfa = 0.01°) üretilmiştir.
    Döndürür: dict(N, alfa, a, b, x, mu, gamma)
    """
    N = toplam_konteyner_sayısı
    sapmalar = [(tol_m, 0.0), (0.0, tol_m), (tol_m, tol_m)]
    en_iyi = (0, None, None, None)
    for α_deg in np.arange(max(alfa_min, adim_alfa), alfa_max + 1e-9, adim_alfa):
        t = math.tan(math.radians(α_deg))
        a_maks, bx_maks, _, _ = saha_sinirlarini_hesapla(α_deg)
        for a in np.arange(a_maks, a_maks - pencere_m, -adim_m):
            x_üst = bx_maks - a * t
            for x in np.arange(x_üst, max(5.0, x_üst - pencere_m), -adim_m):
                m = N(a, a * t, x, None)
                if m <= en_iyi[0]:
                    continue
                for da, dx in sapmalar:
                    m = min(m, N(a - da, (a - da) * t, x - dx, None))
                    if m <= en_iyi[0]:
                        break
                for dα in (-tol_alfa, tol_alfa):
                    if m <= en_iyi[0]:
                        break
                    t2 = math.tan(math.radians(α_deg + dα))
                    m = min(m, N(a, a * t2, x - (a * t2 - a * t), None))
                if m > en_iyi[0]:
                    en_iyi = (m, α_deg, a, x)
    n, α_deg, a, x = en_iyi
    _, _, mu, gamma = saha_sinirlarini_hesapla(α_deg)
    return {"N": n, "alfa": α_deg, "a": a, "b": a * math.tan(math.radians(α_deg)),
            "x": x, "mu": mu, "gamma": gamma}


def tablo6_ciz(csv_yolu: str = "tablo6_v3.csv", png_yolu: str = "tablo6_v3.png"):
    """
    Tablo 6'yı (toleranslı sonuçlar) nokta grafiği olarak çizer.
    tablo6_uret()'in yazdığı CSV'yi okur; hesap tekrarlanmaz.
    Maksimum kapasiteye (140 TEU) ulaşan aralıklar koyu mavi, diğerleri açık mavi.
    """
    import csv
    satırlar = list(csv.DictReader(open(csv_yolu, encoding="utf-8")))
    etiketler = [r["aralik_derece"].replace("-", "–") + "°" for r in satırlar]
    N = [int(r["makale_N"]) for r in satırlar]
    α = [float(r["makale_alfa"]) for r in satırlar]
    n_maks = max(N)

    MAVI, ACIK, YAZI, IKINCIL, IZGARA = "#257de0", "#a8c9f0", "#191919", "#666666", "#e6e6e6"
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
    fig, ax = plt.subplots(figsize=(8.0, 4.2), dpi=200)
    xs = np.arange(len(N))
    renkler = [MAVI if n == n_maks else ACIK for n in N]
    ax.scatter(xs, N, s=90, c=renkler, edgecolors="white", linewidths=2, zorder=3)
    for x, n, a in zip(xs, N, α):
        ax.text(x, n + 0.9, f"{n}", ha="center", va="bottom", fontsize=10,
                color=YAZI, fontweight="bold" if n == n_maks else "normal")
    ax.set_xticks(xs, [f"{e}\nα = {a:.2f}°" for e, a in zip(etiketler, α)], fontsize=9)
    ax.set_ylim(120, 144)
    ax.set_xlim(-0.6, len(N) - 0.4)
    ax.set_xlabel("Placement angle range and optimum angle α", color=IKINCIL)
    ax.set_ylabel("Maximum number of containers (TEU)", color=IKINCIL)
    ax.yaxis.grid(True, color=IZGARA, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    for k in ("top", "right", "left"):
        ax.spines[k].set_visible(False)
    ax.spines["bottom"].set_color("#bbbbbb")
    ax.tick_params(colors=IKINCIL, length=0)
    eller = [plt.Line2D([], [], marker="o", ls="", color=MAVI, markersize=8,
                        label=f"Maximum capacity ({n_maks} TEU)"),
             plt.Line2D([], [], marker="o", ls="", color=ACIK, markersize=8,
                        label="Other angle ranges")]
    ax.legend(handles=eller, loc="upper left", frameon=False, fontsize=9, ncol=2,
              bbox_to_anchor=(0, 1.08))
    fig.tight_layout()
    fig.savefig(png_yolu, facecolor="white")
    plt.close(fig)
    print(f"Grafik kaydedildi: {png_yolu}")
    return png_yolu


def tablo6_uret(csv_yolu: str = "tablo6_v3.csv", tol_m: float = 0.02, tol_alfa: float = 0.01):
    """
    9 açı aralığı için üç sonucu yan yana verir:
      Excel   : makalenin ilk sürümündeki Solver sonuçları,
      Tepe    : toleranssız en yüksek değer (en_iyi_ara; dar tepeleri de bulur),
      Makale  : toleranslı en yüksek değer (toleransli_en_iyi_ara) → güncel Tablo 6.
    """
    import csv
    satırlar = []
    başlık = (f"{'Aralık':>8} | {'Excel α':>8} {'N':>4} | {'Tepe α':>7} {'N':>4} | "
              f"{'Makale α':>8} {'N':>4} | {'a':>6} {'b':>6} {'x':>6} {'µ':>6} {'γ':>6}")
    print(f"Tolerans: a, x −{tol_m * 100:.0f} cm; α ±{tol_alfa}°")
    print(başlık); print("-" * len(başlık))
    for (lo, hi), ex_α, ex_n in EXCEL_TABLO6:
        p = en_iyi_ara(lo, hi)
        s = toleransli_en_iyi_ara(lo, hi, tol_m=tol_m, tol_alfa=tol_alfa)
        print(f"{lo:>3}-{hi:<4} | {ex_α:>8.2f} {ex_n:>4d} | {p['alfa']:>7.2f} {p['N']:>4d} | "
              f"{s['alfa']:>8.2f} {s['N']:>4d} | {s['a']:>6.2f} {s['b']:>6.2f} {s['x']:>6.2f} "
              f"{s['mu']:>6.2f} {s['gamma']:>6.2f}", flush=True)
        satırlar.append([f"{lo}-{hi}", ex_α, ex_n, round(p["alfa"], 3), p["N"],
                         round(s["alfa"], 2), s["N"], round(s["a"], 3), round(s["b"], 3),
                         round(s["x"], 3), round(s["mu"], 3), round(s["gamma"], 3)])
    with open(csv_yolu, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["aralik_derece", "excel_alfa", "excel_N", "tepe_alfa", "tepe_N",
                    "makale_alfa", "makale_N", "a_m", "b_m", "x_m", "mu_m", "gamma_m"])
        w.writerows(satırlar)
    print(f"\nCSV kaydedildi: {csv_yolu}")
    return satırlar


def izgara_araması(alfa_min=44.0, alfa_max=45.0, adım=0.5):
    """
    Basit grid search — dinamik α-bağımlı saha sınırları ile.
    """
    tan_min = math.tan(math.radians(alfa_min))
    tan_max = math.tan(math.radians(alfa_max))
    en_iyi, en_iyi_params = 0, None

    a = 5.0
    while a <= 65.0:
        α_deg = math.degrees(math.atan2(a * tan_min, a))
        a_maks, bx_maks, _, _ = saha_sinirlarini_hesapla(α_deg)
        if a > a_maks:
            a += adım
            continue
        b_min = a * tan_min
        b_max = a * tan_max
        b = b_min
        while b <= b_max:
            α_deg = math.degrees(math.atan2(b, a))
            a_maks_b, bx_maks_b, _, gamma = saha_sinirlarini_hesapla(α_deg)
            if a > a_maks_b:
                b += adım
                continue
            x = 5.0
            while b + x <= bx_maks_b:
                say = toplam_konteyner_sayısı(a, b, x, gamma)
                if say > en_iyi:
                    en_iyi = say
                    en_iyi_params = (a, b, x)
                x += adım
            b += adım
        a += adım

    if en_iyi_params:
        a, b, x = en_iyi_params
        α = math.degrees(math.atan2(b, a))
        a_maks, bx_maks, mu, gamma = saha_sinirlarini_hesapla(α)
        print(f"\n─── Izgara Araması Sonuçları ───")
        print(f"  a={a:.2f}m, b={b:.2f}m, x={x:.2f}m")
        print(f"  α={α:.3f}°, µ={mu:.3f}m, γ={gamma:.3f}m")
        print(f"  a+µ={a+mu:.2f}m  b+x={b+x:.2f}m  (bx_maks={bx_maks:.2f}m)")
        print(f"  Toplam konteyner = {en_iyi}")
    return en_iyi_params, en_iyi


# ─── Görselleştirme ───────────────────────────────────────────────────────────

def konteynerleri_hesapla(a, b, x, overhang):
    """
    Tüm konteyner çizgilerinin koordinatlarını döndürür.
    Her çizgi (bul_x, bul_y, end_x, end_y, renk, etiket, kalınlık) tuple'ı.
    """
    α_rad  = math.atan2(b, a)
    cos_α  = math.cos(α_rad)
    tan_α  = math.tan(α_rad)
    W_lane = (ARAÇ_GENİŞLİĞİ + 2*S) / cos_α
    dy     = W_lane / 2

    çizgiler = []

    # 1) Ana hipotenüs
    çizgiler.append((0, 0, a, b, "red", "Ana hipotenüs", 2.0))

    # 2) Birinci yitik çizgileri
    x_max = a
    y_max = b
    i, t = 0, 0.0
    while y_max - t > dy:
        i += 1
        t = dy * i
        dx = x_max - (y_max - t) / tan_α
        if i % 2 == 0:
            çizgiler.append((dx, 0, x_max, y_max - t, "green", "1. yitik", 1.0))

    # 3) Diğer hipotenüsler (ikinci bölge)
    kreyn_önü = b + x - overhang / 2
    j = 0
    line_count = 0
    for _ in range(1, int(kreyn_önü / dy) + 1):
        j += 1
        hipo_end_y = b + j * dy
        if hipo_end_y < kreyn_önü:
            if j % 2 == 0:
                çizgiler.append((0, j * dy, a, b + j * dy,
                                 "orange", "Paralel hipot.", 1.0))
            line_count += 1

    # 4) İkinci yitik çizgileri
    y_gidebileceğimiz = b + x - overhang / 2
    bul_y = (line_count + 1) * dy
    s, c = 0.0, 0
    while y_gidebileceğimiz - (bul_y + s) > dy:
        c += 1
        s = dy * c
        g = (y_gidebileceğimiz - (bul_y + s)) / tan_α
        if c % 2 != 0:
            çizgiler.append((0, bul_y + s, g, y_gidebileceğimiz,
                             "lightseagreen", "2. yitik", 1.0))

    return çizgiler


def _kirp_x0(köşeler: np.ndarray):
    """
    Konveks poligonu x≥0 yarı-düzlemine kırpar (Sutherland-Hodgman).
    Döndürür: kırpılmış köşe dizisi veya None (tümü x<0 ise).
    """
    sonuç = []
    n = len(köşeler)
    for i in range(n):
        curr = köşeler[i]
        sonraki = köşeler[(i + 1) % n]
        curr_içeri  = curr[0] >= 0
        sonraki_içeri = sonraki[0] >= 0

        if curr_içeri:
            sonuç.append(curr)

        if curr_içeri != sonraki_içeri:
            # Kenarın x=0 ile kesişim noktası
            dx = sonraki[0] - curr[0]
            dy = sonraki[1] - curr[1]
            t  = -curr[0] / dx
            sonuç.append([0.0, curr[1] + t * dy])

    return np.array(sonuç) if sonuç else None


def konteynerleri_çiz_çizgi_üzerinde(ax, bul_x, bul_y, end_x, end_y,
                                      renk, alfa_açısı):
    """
    Bir hipotenüs üzerindeki konteynerleri dikdörtgen olarak çizer.

    VBA konteyner_çiz_2 mantığıyla uyumlu:
      - Dizilim END noktasından (ALV arkası) başlar, başlangıca doğru gider
      - İlk konteyner ALV'ye tam dayalıdır
      - Konteynerler y eksenine paralel düzlemde kesilir (x=0 sınırında kırpılır)
    """
    n = konteyner_say(bul_x, bul_y, end_x, end_y)
    if n == 0:
        return

    dx = end_x - bul_x
    dy = end_y - bul_y
    mesafe = math.sqrt(dx ** 2 + dy ** 2)
    if mesafe == 0:
        return

    # Birim vektör: bul_x→end_x yönü
    ux = dx / mesafe
    uy = dy / mesafe
    # Dik vektör (konteyner eni yönü)
    px = -uy * KONTEYNER_EN / 2
    py =  ux * KONTEYNER_EN / 2

    for k in range(n):
        # VBA gibi end noktasından geriye say (k=0 → ALV'ye en yakın)
        cx = end_x - ux * KONTEYNER_BOY * (k + 0.5)
        cy = end_y - uy * KONTEYNER_BOY * (k + 0.5)

        # Ham köşeler
        köşeler = np.array([
            [cx - ux * KONTEYNER_BOY / 2 + px, cy - uy * KONTEYNER_BOY / 2 + py],
            [cx + ux * KONTEYNER_BOY / 2 + px, cy + uy * KONTEYNER_BOY / 2 + py],
            [cx + ux * KONTEYNER_BOY / 2 - px, cy + uy * KONTEYNER_BOY / 2 - py],
            [cx - ux * KONTEYNER_BOY / 2 - px, cy - uy * KONTEYNER_BOY / 2 - py],
        ])

        # x=0 düzleminde doğru polygon kırpma (Sutherland-Hodgman)
        kırpılmış = _kirp_x0(köşeler)
        if kırpılmış is None or len(kırpılmış) < 3:
            continue

        poly = plt.Polygon(kırpılmış, closed=True,
                           facecolor=renk, edgecolor="navy",
                           linewidth=0.3, alpha=0.75)
        ax.add_patch(poly)


def alv_sira_cikis_ciz(ax, a: float, b: float, alfa_rad: float) -> None:
    """
    Her açı için ALV aracını sıradan çıkış pozisyonunda çizer.

    - Üst koridor sıradan çıkış (altın sarı): arka kısa kenar ana hipotenüs
      üzerindeki son konteynerin bitiş hizasında, araç koridor yönünde uzanır.

    Args:
        ax       : matplotlib Axes nesnesi
        a, b     : saha boyutları (m)
        alfa_rad : sıra açısı (radyan)
    """
    ux = math.cos(alfa_rad)   # sıra yönü birim vektörü
    uy = math.sin(alfa_rad)
    px = -uy                  # sıraya dik (sol)
    py =  ux

    half_w = ALV_KISA_KENAR / 2   # 2.5 m
    L      = ALV_UZUN_KENAR        # 9.20 m

    # Konteynerler (a,b)'den geriye doğru çizildiğinden ALV arka kenarı (a,b)'de
    cend_x = a
    cend_y = b

    def _corners(ox, oy, fx, fy):
        """Dikdörtgen köşeleri: arka kenar (ox,oy) → ön kenar (fx,fy)."""
        return np.array([
            [ox + px * (-half_w), oy + py * (-half_w)],
            [ox + px *   half_w,  oy + py *   half_w],
            [fx + px *   half_w,  fy + py *   half_w],
            [fx + px * (-half_w), fy + py * (-half_w)],
        ])

    # Üst koridor sıradan çıkış (altın sarı)
    ax.add_patch(plt.Polygon(
        _corners(cend_x, cend_y,
                 cend_x + L * ux, cend_y + L * uy),
        closed=True,
        facecolor="#FFD700", edgecolor="#8B6914",
        linewidth=1.0, alpha=0.75, zorder=6,
    ))
    ax.plot(
        [cend_x + px * (-half_w), cend_x + px * half_w],
        [cend_y + py * (-half_w), cend_y + py * half_w],
        color="#8B6914", linewidth=1.8, zorder=7,
    )


def alv_donus_fani_ciz(ax, a: float, b: float, alfa_rad: float,
                        adim_deg: int = 5) -> None:
    """
    ALV'nin sıradan çıkış dönüş fanını çizer.

    Üst koridor için (CCW):
      - 5'er derece aralıklı ALV dikdörtgenleri (0° → 90°-α dönüş yayı)
      - Küçük çember: ön iç tekerin dönüş merkezi (ALV_KÜÇÜK_R)
      - Büyük çember: aynı merkez, ALV_BÜYÜK_R yarıçapıyla

    Args:
        ax       : matplotlib Axes nesnesi
        a, b     : saha boyutları (m)
        alfa_rad : sıra açısı (radyan)
        adim_deg : dönüş adımı (derece)
    """
    ux = math.cos(alfa_rad)
    uy = math.sin(alfa_rad)
    px_v = -uy   # sıraya dik, kreyne bakan iç yön
    py_v =  ux

    half_w = ALV_KISA_KENAR / 2
    L      = ALV_UZUN_KENAR

    # Konteynerler (a,b)'den geriye doğru çizildiğinden ALV arka kenarı (a,b)'de
    cend_x = a
    cend_y = b

    def _fan(back_cx, back_cy, vx, vy, turn_sign, face_col, edge_col):
        """
        Tek bir koridor için fan + çemberler.

        back_cx/cy : arka kenar merkezi (sıra çıkış noktası)
        vx, vy     : araç ön yönü (normalize)
        turn_sign  : +1 = CCW (sola),  -1 = CW (sağa)
        """
        fc_x = back_cx + L * vx
        fc_y = back_cy + L * vy
        fi_x = fc_x + half_w * px_v
        fi_y = fc_y + half_w * py_v

        # Pivot: ön iç köşeden iç perp yönünde ALV_KÜÇÜK_R kadar
        P_x = fi_x + ALV_KÜÇÜK_R * px_v
        P_y = fi_y + ALV_KÜÇÜK_R * py_v

        theta0    = math.atan2(fi_y - P_y, fi_x - P_x)
        sweep_deg = 90.0 - math.degrees(alfa_rad)
        deg_list  = list(range(0, int(sweep_deg), adim_deg))
        if not deg_list or deg_list[-1] < sweep_deg - 1e-9:
            deg_list.append(sweep_deg)

        for i in deg_list:
            theta = theta0 + turn_sign * math.radians(i)
            cos_t, sin_t = math.cos(theta), math.sin(theta)

            r = (cos_t, sin_t)
            t = (-sin_t * turn_sign, cos_t * turn_sign)

            fi = (P_x + ALV_KÜÇÜK_R * r[0],
                  P_y + ALV_KÜÇÜK_R * r[1])

            corners = np.array([
                [fi[0],                        fi[1]],
                [fi[0] + L * (-t[0]),           fi[1] + L * (-t[1])],
                [fi[0] + L * (-t[0]) + ALV_KISA_KENAR * r[0],
                 fi[1] + L * (-t[1]) + ALV_KISA_KENAR * r[1]],
                [fi[0] + ALV_KISA_KENAR * r[0],
                 fi[1] + ALV_KISA_KENAR * r[1]],
            ])
            ax.add_patch(plt.Polygon(
                corners, closed=True,
                facecolor=face_col, edgecolor=edge_col,
                linewidth=0.5, alpha=0.18, zorder=5,
            ))

        # Küçük çember
        ax.add_patch(plt.Circle(
            (P_x, P_y), ALV_KÜÇÜK_R,
            color=edge_col, fill=False,
            linewidth=1.8, linestyle="-", alpha=0.9, zorder=8,
        ))
        # Büyük çember
        ax.add_patch(plt.Circle(
            (P_x, P_y), ALV_BÜYÜK_R,
            color=edge_col, fill=False,
            linewidth=1.2, linestyle="--", alpha=0.7, zorder=8,
        ))

    # Üst koridor: araç sıra yönünde (ux, uy), CCW
    _fan(cend_x, cend_y, ux, uy, +1, "#FFD700", "#8B6914")


def görselleştir(a, b, x, y, overhang, başlık="Konteyner Terminali Optimizasyonu"):
    """Sahayı, çizgileri ve konteynerleri çizer."""
    α_rad    = math.atan2(b, a)
    α_derece = math.degrees(α_rad)

    fig, ax = plt.subplots(figsize=(14, 10))
    ax.set_aspect("equal")
    ax.set_facecolor("#f0f4f8")

    saha_eni  = a + y        # a + µ
    saha_boyu = b + x

    # Saha sınırı
    saha = plt.Rectangle((0, 0), saha_eni, saha_boyu,
                          linewidth=2, edgecolor="purple",
                          facecolor="none", zorder=3)
    ax.add_patch(saha)

    # Kreyn
    kreyn = plt.Rectangle((saha_eni - 2.5, saha_boyu - 2.5), 5, 5,
                           linewidth=1.5, edgecolor="black",
                           facecolor="lightgray", zorder=4)
    ax.add_patch(kreyn)
    ax.text(saha_eni - 2.5, saha_boyu + 0.5, "Kreyn", fontsize=8)

    # Alt koridor sınırı
    kreyn_on = saha_boyu - overhang / 2
    ax.axhline(kreyn_on, color="blueviolet", linestyle="--",
               linewidth=1, alpha=0.6,
               label=f"Alt koridor sınırı (γ/2={overhang/2:.2f}m)")

    # Çizgiler ve konteynerler
    renkler_legend = {}
    for bx, by, ex, ey, renk, etiket, kalınlık in konteynerleri_hesapla(
            a, b, x, overhang):
        ax.plot([bx, ex], [by, ey], color=renk,
                linewidth=kalınlık, alpha=0.5)
        konteynerleri_çiz_çizgi_üzerinde(ax, bx, by, ex, ey, renk, α_rad)
        renkler_legend.setdefault(etiket, renk)

    # ALV dönüş çemberleri
    alv_cx = a + y / 2
    alv_cy = b + x / 2
    ax.add_patch(plt.Circle((alv_cx, alv_cy), ALV_KÜÇÜK_R,
                             color="cyan", fill=False,
                             linewidth=1, linestyle=":", alpha=0.5))
    ax.add_patch(plt.Circle((alv_cx, alv_cy), ALV_BÜYÜK_R,
                             color="deepskyblue", fill=False,
                             linewidth=1, linestyle=":", alpha=0.5))

    # Boyut okları
    ax.annotate("", xy=(saha_eni, -1.5), xytext=(0, -1.5),
                arrowprops=dict(arrowstyle="<->", color="dimgray"))
    ax.text(saha_eni / 2, -2.5, f"a+µ = {saha_eni:.2f} m",
            ha="center", fontsize=9, color="dimgray")

    ax.annotate("", xy=(-2.5, saha_boyu), xytext=(-2.5, 0),
                arrowprops=dict(arrowstyle="<->", color="dimgray"))
    ax.text(-5.5, saha_boyu / 2, f"b+x = {saha_boyu:.2f} m",
            ha="center", fontsize=9, color="dimgray", rotation=90)

    # Açı yayı
    ax.add_patch(mpatches.Arc((0, 0), 8, 8, angle=0,
                               theta1=0, theta2=α_derece,
                               color="red", linewidth=1.5))
    ax.text(4.5, 1.5, f"α = {α_derece:.2f}°", fontsize=9, color="red")

    # Legend
    lejant = [mpatches.Patch(color=r, label=e)
              for e, r in renkler_legend.items()]
    lejant.append(mpatches.Patch(color="blueviolet", linestyle="--",
                                  fill=False,
                                  label=f"Alt koridor (γ={overhang:.2f}m)"))
    ax.legend(handles=lejant, loc="upper left", fontsize=8)

    toplam = toplam_konteyner_sayısı(a, b, x, overhang)
    ax.set_xlim(-8, saha_eni + 5)
    ax.set_ylim(-5, saha_boyu + 5)
    ax.set_xlabel("x (metre)")
    ax.set_ylabel("y (metre)")
    ax.set_title(
        f"{başlık}\n"
        f"a={a:.2f}m  b={b:.2f}m  x={x:.2f}m  µ={y:.2f}m  γ={overhang:.2f}m  "
        f"α={α_derece:.2f}°  →  Toplam: {toplam}",
        fontsize=11)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    return fig


def açı_duyarlılık_analizi(a, b, x, overhang, açı_aralığı=(40, 50), adım=0.5):
    """α açısına göre konteyner sayısını gösterir (duyarlılık analizi)."""
    açılar  = np.arange(*açı_aralığı, adım)
    sayılar = []
    hipo_uz = math.sqrt(a**2 + b**2)

    for α_d in açılar:
        α_r  = math.radians(α_d)
        a_y  = hipo_uz * math.cos(α_r)
        b_y  = hipo_uz * math.sin(α_r)
        sayı = toplam_konteyner_sayısı(a_y, b_y, x, overhang)
        sayılar.append(sayı)

    fig, ax = plt.subplots(figsize=(10, 5))
    ax.plot(açılar, sayılar, "b-o", markersize=4)
    ax.axvline(math.degrees(math.atan2(b, a)), color="red",
               linestyle="--",
               label=f"Optimal α ≈ {math.degrees(math.atan2(b, a)):.2f}°")
    ax.set_xlabel("α açısı (derece)")
    ax.set_ylabel("Toplam konteyner sayısı")
    ax.set_title("Açıya Göre Konteyner Sayısı Duyarlılığı")
    ax.legend()
    ax.grid(True, alpha=0.3)
    plt.tight_layout()
    return fig


# ─── Ana program ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("=" * 55)
    print("  Konteyner Terminali Optimizasyonu  (v3)")
    print("  (Excel Solver -> Python, ızgara + ince arama)")
    print("=" * 55)

    # 1. Excel referans çözümü (açı çözücü36.xlsm, Solver sayfası)
    #    µ ve γ Excel'de makrolarla α = 44.935°'de hesaplanıp sabit tutulmuş
    #    (Solver!B29, B30); Solver bu değerlerle α'yı 44.29°'ye taşımış.
    print("\n─── Excel (Solver) referans çözümü ───")
    a_ref, b_ref = 47.957497795089566, 46.77993677872316
    mu_ref, gamma_ref = 11.361668136606953, 10.78848876953125
    x_ref = (RIHTIM_BOYU / 2.0 - 1.5 * gamma_ref) - b_ref
    α_ref = math.degrees(math.atan2(b_ref, a_ref))
    print(f"  α={α_ref:.3f}°  a={a_ref:.3f}  b={b_ref:.3f}  x={x_ref:.3f}  "
          f"µ={mu_ref:.4f}  γ={gamma_ref:.4f}")
    print(f"  Toplam konteyner (Excel µ/γ ile) = "
          f"{toplam_konteyner_sayısı(a_ref, b_ref, x_ref, gamma_ref)}  (Excel: 140)")
    a_maks_dyn, _, mu_dyn, _ = saha_sinirlarini_hesapla(α_ref)
    print(f"  Dinamik µ({α_ref:.2f}°) = {mu_dyn:.4f} m → a_maks = {a_maks_dyn:.3f} m "
          f"(Excel a = {a_ref:.3f} m; sınırı {a_ref - a_maks_dyn:.3f} m aşıyor)")

    # 2. Tablo 6'nın yeniden üretimi
    print("\n─── Tablo 6: Excel, toleranssız tepe ve toleranslı (makale) sonuçlar ───")
    tablo6_uret()
    tablo6_ciz()

    # 3. Görselleştirme (isteğe bağlı: python konteyner_optimizer_v3.py --ciz)
    if "--ciz" in sys.argv:
        s = en_iyi_ara(44.0, 45.0)
        görselleştir(s["a"], s["b"], s["x"], s["mu"], s["gamma"],
                     "Konteyner Terminali – v3 Optimize Edilmiş Düzenleme")
        görselleştir(a_ref, b_ref, x_ref, mu_ref, gamma_ref,
                     "Konteyner Terminali – Excel Referans Değerleri")
        plt.show()
