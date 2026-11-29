# KO Upgrade

Knight Online anvil'inde item'lari hizli basmak icin arayuzlu yardimci.

- **Ag dinlemez**, ekran goruntusu almaz, oyun dosyalarina veya bellegine dokunmaz.
- Sadece ayarladigin ekran noktalarina sirayla fare tiklamasi ve ESC gonderir.
- Bir tur = secili her item'a birer kez: NPC'ye sag tik -> Upgrade Item -> item -> scroll -> Confirm (-> OK) -> ESC.

> Resmi sunucularda otomasyon kullanim sartlarina aykiridir; risk sana aittir.

## Calistirma

Python ile: `baslat.bat` (gerekli tek paket `pynput`'u kurar ve uygulamayi acar).

Tek dosya .exe: `build_exe.bat` -> `dist\KOUpgrade.exe`. Exe acilirken otomatik yonetici izni ister
(oyun yonetici olarak calistigi icin tiklamalarin oyuna ulasmasi buna bagli).

Ayarlar exe/uygulama ile ayni klasorde `ko_upgrade_config.json` dosyasina kaydedilir. Ilk acilista
`upgrade_macro/config.json` varsa eski kalibrasyon otomatik iceri aktarilir.

## Sekmeler

- **Calistir**: item sayisi (1. slottan itibaren) veya slot listesi, scroll slotu, her baslatmada tur sayisi,
  izle modu, hiz kaydiricisi, baslat/durdur, canli log.
- **Noktalar**: her nokta icin *Yakala* (oyunda fareyi noktaya getir, F8), *Goster* (fare o noktaya gider), *Sil*.
  Koordinatlar elle de yazilabilir. Sag tik / surukle secimi ve anvil'i kapatan ESC sayisi.
- **Zamanlama**: her bekleme ms cinsinden. Kamera donmesini onlemek icin ilk uc deger 40/30/30 ms altina inmez.
- **Kisayollar**: baslat, durdur, yavaslat, hizlandir, nokta yakala. Bu tuslar oyuna iletilmez.

## Kisayollar (varsayilan)

| Tus | Islem |
|---|---|
| F8 | Baslat (nokta yakalarken: noktayi kaydet) |
| F9 | Durdur / yakalamayi iptal |
| F6 / F7 | Yavaslat / hizlandir |

## Ipuclari

- Her tur anvil **kapaliyken** baslar ve kapali biter.
- Ilk seferde *Izle modu* ile calistir: her adim loga yazilir ve 1 sn arayla yapilir.
- Tiklama kaciriyorsa hizi dusur ya da *Zamanlama* sekmesinde NPC/Upgrade Item beklemelerini artir.
- Kamerayi ve karakteri oynatma: NPC noktasi ekrandaki yere gore kaydedilir.
