```
Backtest: 2021-01-04 - 2026-12-09 (1491 işlem günü)
Modelin seçimi her gün o sabahki veriyle: günlük tarama → ilk 40 → açılış aralığı kırılımı. Veri Alpaca (SIP), 5 dakikalık bar.
33776 sinyal bulundu, 1 planı reddedildi (stop çok dar); bir turda 12 sınırıyla 33543 tanesi deftere girerdi.

Deftere girecek sinyaller: 33543 işlem · ort. −0,01R · kazanan %40 · toplam −379,47R (~−18974$)
  hedef 5643 · stop 15904 · gün sonu 11996
Günün ilk 3 sinyali: 4470 işlem · ort. −0,00R · kazanan %39 · toplam −16,91R (~−846$)
12 sınırı olmasaydı (tümü): 33775 işlem · ort. −0,01R · kazanan %40 · toplam −388,13R (~−19406$)

Dört çıkış yöntemi, bütün sinyallerde (gün içi bitenler aynen, gün sonunda açık kalanlara yöntem uygulanır):
  gün içi kapanış                      toplam −379,47R · ort. −0,01R
  2R hedefle bekleme (en çok 5 seans)  toplam +284,57R · ort. +0,01R
  sabit stop, hedefsiz                 toplam +1891,20R · ort. +0,06R
  takip eden stop                      toplam −160,76R · ort. −0,00R
  (2R beklemede 48 işlemin 5 seansı dolmadı; onlarda gün içi sonuç kullanıldı)
Gün sonunda açık kalan 11996 işlemde: gün içi +4238,53R · 2R bekleme +4902,57R · sabit stop +6509,20R · takip eden +4457,24R

Sinyal olan 1490 günün 642'i artıda (%43). En iyi gün 2022-10-03 +50,95R, en kötü gün 2023-08-10 −29,00R.
1 günde hiç sinyal yoktu.

Piyasaya göre (SPY o gün):
  SPY yükselen günler        801 gün · 19665 işlem · ort. +0,16R · kazanan %48 · 2R beklemeyle ort. +0,19R
  SPY düşen günler           689 gün · 13878 işlem · ort. −0,26R · kazanan %30 · 2R beklemeyle ort. −0,24R
  SPY %1'den fazla oynayan   397 gün · 9116 işlem · ort. +0,04R · kazanan %42 · 2R beklemeyle ort. +0,06R

Haber günleri (2021-01-04 - 2026-12-09):
  Fed karar günü              48 gün · 1246 işlem · ort. −0,08R · kazanan %35 · 2R beklemeyle ort. −0,09R
    karardan önce (14:00)     48 gün · 1070 işlem · ort. −0,07R · kazanan %34 · 2R beklemeyle ort. −0,07R
    karardan sonra            39 gün ·  176 işlem · ort. −0,09R · kazanan %38 · 2R beklemeyle ort. −0,16R
  TÜFE günü                   70 gün · 1485 işlem · ort. −0,11R · kazanan %37 · 2R beklemeyle ort. +0,02R
  Diğer günler               1373 gün · 30837 işlem · ort. −0,00R · kazanan %41 · 2R beklemeyle ort. +0,01R
  dönemde 48 Fed ve 70 TÜFE günü vardı.

Aylar (gün içi): 21/01 +19,49R · 21/02 −1,76R · 21/03 +14,62R · 21/04 +17,75R · 21/05 +0,61R · 21/06 +48,77R · 21/07 +25,68R · 21/08 +17,78R · 21/09 −53,62R · 21/10 −11,76R · 21/11 −60,03R · 21/12 +1,67R · 22/01 +17,68R · 22/02 −9,76R · 22/03 −64,05R · 22/04 −66,71R · 22/05 +7,42R · 22/06 −100,46R · 22/07 +53,70R · 22/08 −95,10R · 22/09 −35,49R · 22/10 +56,17R · 22/11 −27,71R · 22/12 −37,32R · 23/01 +89,18R · 23/02 −56,83R · 23/03 −38,84R · 23/04 +0,46R · 23/05 +31,79R · 23/06 +50,67R · 23/07 +26,21R · 23/08 −66,78R · 23/09 −104,09R · 23/10 −38,35R · 23/11 +24,47R · 23/12 −20,02R · 24/01 +42,26R · 24/02 +24,10R · 24/03 +29,04R · 24/04 +27,13R · 24/05 +94,91R · 24/06 +17,58R · 24/07 −5,15R · 24/08 −10,39R · 24/09 −35,37R · 24/10 +6,36R · 24/11 +29,10R · 24/12 +22,99R · 25/01 −36,75R · 25/02 +24,86R · 25/03 −6,97R · 25/04 +61,13R · 25/05 +4,57R · 25/06 −35,99R · 25/07 −14,94R · 25/08 −46,72R · 25/09 −31,72R · 25/10 −44,00R · 25/11 +2,52R · 25/12 +7,08R · 26/01 +46,95R · 26/02 −16,84R · 26/03 −85,27R · 26/04 +85,09R · 26/05 +67,11R · 26/06 −83,18R · 26/07 −50,40R · 26/08 −8,23R · 26/09 −3,62R · 26/10 +21,34R · 26/11 −77,70R · 26/12 −15,79R
72 ayın 36'i artıda.

Canlı kayıtla karşılaştırma (2026-11-24 - 2026-12-09, 191 canlı sinyal):
  ikisinde de: 189 · yalnızca canlıda: 2 · yalnızca backtestte (deftere girecek): 54
  ortak olanlarda: aynı sinyal saati 180 · giriş fiyatı ‰2 içinde 185 · aynı sonuç 187
  ortak olanların toplamı: canlı +1,68R · backtest −2,03R
  yalnızca canlıda: 11-25 COF, 12-03 SNDK
  yalnızca backtestte: 11-24 AAPL, 11-24 BA, 11-24 BAC, 11-24 GS, 11-24 HD, 11-24 INTU, 11-24 LIN, 11-24 MS, 11-24 NFLX, 11-24 NOW, 11-24 PLTR, 11-24 UNH, 11-25 SCHW, 11-25 VRTX, 11-25 VZ ...

Notlar: evren bugünkü hisse listesi (o dönemde işlem görüp sonra borsadan çıkanlar yok); giriş ve çıkışlar bar fiyatından, kayma ve komisyon yok; sabit ve takip eden stop en çok 20 seans tutulur, sonra son kapanışla değerlenir; Time Machine filtresi backtestte yok. Geçmiş sonuç geleceği göstermez, yatırım tavsiyesi değildir.
```
