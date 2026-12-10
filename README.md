# trader-telegram

day-trader-skill taramalarini GitHub Actions ile calistirir ve Telegram'a mesaj atar.
Hicbir emir vermez. Yatirim tavsiyesi degildir.

- `.github/workflows/trader.yml`: zamanlama (hafta ici, UTC) ve gizli degerlerin aktarimi
- `telegram_notify.py`: her turda ne yapilacagina karar verir; haftalik raporu yazar ve e-postalar
- `weekly_pdf.py`: haftalik raporun ayrintili PDF'ini cizer (matplotlib; is akisi gerekince kendisi kurar)
- `backtest.py` + `.github/workflows/backtest.yml`: geriye donuk test. Canli modelin secimini (gunluk
  tarama, ilk 40, acilis araligi kirilimi, ayni stop/hedef ve dort cikis yontemi) gecmis gunlerde o
  gunun verisiyle tekrar eder; veri Alpaca'dan. Elle calistirilir (Actions > Backtest > Run workflow,
  tarihler bos = son 60 gun). Ozet Telegram'a ve e-postaya gelir, ayrinti `backtest` dalinda
  `trader/backtest/<baslangic>_<bitis>/` altinda (trades.csv, summary.md)
- `trader-scanner/`, `trader-alerts/`, `trader-exit/`, `trader-timemachine/`: day-trader-skill paketinden
  (MIT, bkz. LICENSE-day-trader-skill)
- `trader/`: izleme listesi, sinyal kaydi (`journal.csv`), gunluk durum ve haftalik raporlar
  (`reports/`); is akisi kendisi gunceller

Gizli degerler (Settings > Secrets and variables > Actions):

- Zorunlu: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`
- Haftalik PDF raporunun e-postasi icin: `SMTP_USER` (gonderen Gmail adresi), `SMTP_PASS`
  (o hesabin uygulama sifresi), `MAIL_TO` (alici; birden fazlaysa virgulle)
- Gmail disinda bir sunucu icin ayrica: `SMTP_HOST`, `SMTP_PORT`
- Backtest icin: `ALPACA_KEY_ID`, `ALPACA_SECRET_KEY` (ucretsiz Alpaca paper hesabinin anahtarlari)
