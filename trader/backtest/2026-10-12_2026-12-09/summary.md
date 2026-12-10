```
Backtest: 2026-10-12 - 2026-12-09 (42 işlem günü)
Modelin seçimi her gün o sabahki veriyle: günlük tarama → ilk 40 → açılış aralığı kırılımı. Veri Alpaca (SIP), 5 dakikalık bar.
887 sinyal bulundu, 0 planı reddedildi (stop çok dar); bir turda 12 sınırıyla 867 tanesi deftere girerdi.

Deftere girecek sinyaller: 867 işlem · ort. −0,10R · kazanan %37 · toplam −82,77R (~−4138$)
  hedef 105 · stop 392 · gün sonu 370
Günün ilk 3 sinyali: 126 işlem · ort. −0,08R · kazanan %37 · toplam −9,85R (~−492$)
12 sınırı olmasaydı (tümü): 887 işlem · ort. −0,08R · kazanan %38 · toplam −73,27R (~−3664$)

Dört çıkış yöntemi, bütün sinyallerde (gün içi bitenler aynen, gün sonunda açık kalanlara yöntem uygulanır):
  gün içi kapanış                      toplam −82,77R · ort. −0,10R
  2R hedefle bekleme (en çok 5 seans)  toplam −67,69R · ort. −0,08R
  sabit stop, hedefsiz                 toplam −269,18R · ort. −0,31R
  takip eden stop                      toplam −99,69R · ort. −0,11R
  (2R beklemede 48 işlemin 5 seansı dolmadı; onlarda gün içi sonuç kullanıldı)
Gün sonunda açık kalan 370 işlemde: gün içi +99,23R · 2R bekleme +114,31R · sabit stop −87,18R · takip eden +82,31R

Sinyal olan 42 günün 16'i artıda (%38). En iyi gün 2026-12-01 +19,63R, en kötü gün 2026-11-20 −19,21R.

Piyasaya göre (SPY o gün):
  SPY yükselen günler         19 gün ·  463 işlem · ort. +0,10R · kazanan %45 · 2R beklemeyle ort. +0,20R
  SPY düşen günler            23 gün ·  404 işlem · ort. −0,32R · kazanan %28 · 2R beklemeyle ort. −0,40R
  SPY %1'den fazla oynayan    15 gün ·  254 işlem · ort. −0,24R · kazanan %33 · 2R beklemeyle ort. −0,35R

Haber günleri (2026-10-12 - 2026-12-09):
  Fed karar günü               2 gün ·   45 işlem · ort. −0,04R · kazanan %40 · 2R beklemeyle ort. +0,08R
    karardan önce (14:00)      2 gün ·   42 işlem · ort. −0,10R · kazanan %35 · 2R beklemeyle ort. +0,12R
    karardan sonra             2 gün ·    3 işlem · ort. +0,84R · kazanan %100 · 2R beklemeyle ort. −0,50R
  TÜFE günü                    2 gün ·   42 işlem · ort. −0,38R · kazanan %28 · 2R beklemeyle ort. +0,02R
  Diğer günler                38 gün ·  780 işlem · ort. −0,08R · kazanan %38 · 2R beklemeyle ort. −0,09R
  dönemde 2 Fed ve 2 TÜFE günü vardı.

Aylar (gün içi): 26/10 +10,72R · 26/11 −77,70R · 26/12 −15,79R
3 ayın 1'i artıda.

Canlı kayıtla karşılaştırma (2026-11-24 - 2026-12-09, 191 canlı sinyal):
  ikisinde de: 189 · yalnızca canlıda: 2 · yalnızca backtestte (deftere girecek): 54
  ortak olanlarda: aynı sinyal saati 180 · giriş fiyatı ‰2 içinde 185 · aynı sonuç 187
  ortak olanların toplamı: canlı +1,68R · backtest −2,03R
  yalnızca canlıda: 11-25 COF, 12-03 SNDK
  yalnızca backtestte: 11-24 AAPL, 11-24 BA, 11-24 BAC, 11-24 GS, 11-24 HD, 11-24 INTU, 11-24 LIN, 11-24 MS, 11-24 NFLX, 11-24 NOW, 11-24 PLTR, 11-24 UNH, 11-25 SCHW, 11-25 VRTX, 11-25 VZ ...

Notlar: evren bugünkü hisse listesi (o dönemde işlem görüp sonra borsadan çıkanlar yok); giriş ve çıkışlar bar fiyatından, kayma ve komisyon yok; sabit ve takip eden stop en çok 20 seans tutulur, sonra son kapanışla değerlenir; Time Machine filtresi backtestte yok. Geçmiş sonuç geleceği göstermez, yatırım tavsiyesi değildir.
```
