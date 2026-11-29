# Upgrade Makrosu

Magic Anvil'de item'lari sirayla basan ekran + fare makrosu (varsayilan: her item'a birer kez, katman katman).
Oyuna, bellege veya aga dokunmaz; ekran goruntusu alir ve normal fare tiklamasi gonderir.

> **Uyari:** Resmi sunucularda (NTTGame/USKO) her turlu otomasyon kullanim sartlarina aykiridir
> ve hesabin banlanmasina yol acabilir. Kullanim riski tamamen sana aittir.

## Nasil calisir

1. Item'a sag tik (veya surukle) ile anvil'e koyar, seviyesine uygun scroll'u koyar, **Confirm** (ve varsa **OK**) basar.
2. `result_wait` kadar bekler, fareyi kenara ceker ve item'in slotuna bakar:
   - slot **doluysa** basarili, seviye +1;
   - slot **bossa** item yanmis, siradaki slota gecer.
3. Item hedefe ulasinca siradaki slota gecer. Scroll bitince veya tum slotlar bitince durur.

Seviye ekrandan okunmaz; verdigin baslangic seviyesinden sayarak takip edilir.
Bu yuzden ayni seferde basilan item'larin hepsi ayni seviyede olmali.

## Kurulum

- Python 3.10+, Windows. Oyunu **pencere modunda** ac (tam ekranda goruntu siyah gelebilir).
- Oyun yonetici olarak calistigi icin komut istemini de **yonetici olarak** ac; yoksa tiklamalar oyuna gitmez.
- Windows olceklendirmesi otomatik hesaba katilir (DPI aware).

```
pip install -r requirements.txt
```

## Kullanim

```
python upgrade_macro.py calibrate
python upgrade_macro.py check --hover
python upgrade_macro.py run
```

- **calibrate**: Anvil penceresi acikken fareyi istenen noktaya goturup F8 ile kaydedersin
  (envanter 1. ve 28. slotun **tam ortasi**, bos nokta, Confirm, OK, bos bir slot). Slot araligi
  mantiksizsa uyarir; fare 1/7/22/28. slotlara gider, dogruysa F8. Sonra scroll slotunu sorar.
- **check**: 28 slotun bos/dolu durumunu basar ve `check_grid.png` kaydeder: sari kareler slotlara
  tam oturmali, yesil = bos, kirmizi = dolu. Oturmuyorsa calibrate'i tekrarla.
- **Basma sirasi** (varsayilan: katman katman): her item'a sirayla **birer kez** basilir.
  Hedef = baslangic + 1 ise (varsayilan) tek tur yapilir ve biter. Hedef daha yuksekse turlar halinde
  devam eder: once hepsi +1->+2, sonra hayatta kalanlar +2->+3 ... Eski davranis (bir item'i hedefe kadar
  bas, sonra digerine gec): `run --order item`.
- **run**: Kac item basilacagini, baslangic/hedef seviyeyi ve paket dogrulamasini sorar. Envanteri
  1'den 28'e gezip scroll disindaki ilk N dolu slotu secer, fareyi bu slotlarin uzerinden gecirir;
  dogruysa **F8**, degilse **F12**. Soru sormadan: `run --count 8 --start 0 --target 7 --packet`.
  Slotlari elle vermek icin: `run --slots 1-5,9 --target 7`.
- Bos/dolu esigi her calismada envantere gore otomatik belirlenir (`empty_threshold` sadece yedek).

Calisirken: **F9** duraklat/devam, **F12** durdur, fareyi sol ust koseye goturmek de durdurur.

Her deneme `upgrade_log.csv` dosyasina yazilir; bitince seviye bazinda basari orani ozetlenir.

## Hizli mod (`hizli`) - en yuksek hiz

Ekran goruntusu almaz, agi dinlemez, sonucu kontrol etmez. Kalibre edilmis noktalara en yuksek hizda tiklar.
Her **F8** bir tur basar: her item'a sirayla birer kez
(NPC'ye sag tik -> Upgrade Item -> item -> scroll -> Confirm (-> OK) -> ESC).

```
python upgrade_macro.py hizli                 # kac item oldugunu sorar
python upgrade_macro.py hizli --count 12
python upgrade_macro.py hizli --slots 1-10,15
```

| Tus | Islem |
|---|---|
| F8 | Bir tur bas (tur sirasinda basilan fazladan F8 yok sayilir) |
| F9 | Turu yarida kes |
| F6 / F7 | Yavaslat (+%25) / hizlandir (-%20); ayar `config.json > hizli.scale` olarak kaydedilir |
| F12 | Cik |

- Bu tuslar Windows'ta yakalanir ve **oyuna iletilmez** (F9 artik oyunda kamerayi degistirmez). Degistirmek icin
  `config.json > hizli_tuslar`, ornek: `{"run": "f8", "stop": "pause", "slower": "f6", "faster": "f7", "quit": "f12"}`.
- `hizli --izle`: her adimi konsola yazar (NPC'ye sag tik, Upgrade Item, Item: slot 3 ...) ve adimlar arasinda
  1 sn bekler. Once bununla dogru yerlere tiklandigini kontrol et.
- Kamera donmesini onlemek icin imlec gittikten sonra ~2 kare beklenip tiklanir, biraktiktan sonra 1 kare beklenir;
  F7 bu alt sinirlarin altina inemez.

- Ekran okumadigi icin item'larin **1. slottan itibaren sirali** dizildigini varsayar, scroll slotunu atlar.
  Yanan item'in bos kalan slotuna da tiklanir (zararsiz).
- Tur anvil **kapaliyken** baslar ve kapali biter.
- Gerekli kalibrasyon: `calibrate` (envanter, Confirm, OK) ve `calibrate-npc` (NPC, Upgrade Item).
- Tiklama kaciriyorsa F6 ile yavaslat. En cok zaman alan adimlar anvil'in acilmasi:
  `hizli.after_npc` (menu) ve `hizli.after_menu` (anvil penceresi). Bunlar sunucu gecikmesine baglidir.

## Anvil dongusu (ESC + yeniden ac)

Her denemeden sonra sonuc animasyonunu beklemek yerine anvil ESC ile kapatilir, NPC'ye sag tik ->
**Upgrade Item** ile yeniden acilir ve kalinan yerden devam edilir. Karakter anvil'in yaninda durmali.

```
python upgrade_macro.py calibrate-npc
python upgrade_macro.py run
```

- `calibrate-npc`: anvil kapaliyken fareyi NPC'nin ustune getirip F8; sonra kendin sag tikla ve menudeki
  **Upgrade Item** seceneginin ustunde F8. Ardindan test eder: makro anvil'i acar, acildiysa F8 ile onaylarsin
  ve "anvil acik" goruntusu (`anvil_open.png`) kaydedilir. Makro anvil'in acik olup olmadigini buna gore anlar.
- Bir kez kalibre edilince her `run`'da otomatik acik. Kapatmak icin: `run --no-reopen`.
- **Kamerayi ve karakteri oynatma**: NPC noktasi ekrandaki yere gore kaydedilir.
- Sonuc, anvil yeniden acildiginda okunur: paket modunda paket zaten gelmis olur, ekran modunda item'in
  slotuna bakilir.
- Anvil acilamazsa makro durur (oyun menusunu acmamak icin anvil kapaliyken ESC'ye basilmaz).
- Beklemeler: `config.json > reopen.after_npc / after_menu / after_esc`, kapatmak icin gereken ESC sayisi `esc_count`.

## Paket ile dogrulama (`--packet`)

Ekran kontrolu zamanlamaya ve esige baglidir. `--packet` ile makro kendi icinde TShark baslatir,
ag trafigini **pasif** dinler ve sunucunun upgrade sonuc paketini (opcode `0x5B` / `0x02`) okur.
Baska bir uygulamanin calismasi gerekmez; oyuna veya sunucuya hicbir paket gonderilmez.

Gereksinim: [Wireshark](https://www.wireshark.org/download.html) (kurulumda TShark + Npcap secili).

```
python upgrade_macro.py interfaces                 # ag arayuzlerini listele
python upgrade_macro.py listen -i 6                # test: oyunda elle bir upgrade yap
python upgrade_macro.py run --slots 1-20 --target 7 --packet
```

- Varsayilan arayuz `6`. `-i` ile verilen numara `config.json > packet.interface` alanina kaydedilir.
- `listen` her 5 saniyede durum basar ve sorunun nerede oldugunu soyler:
  - `tcp=0` -> yanlis arayuz (oyun trafigi gorulmuyor),
  - `anahtar=YOK`, `anahtarsiz>0` -> listen acikken karakter secimine cikip tekrar gir,
  - `cozulen>0`, `upgrade=0` -> elle upgrade yap; yine gelmezse `--debug` ile opcode'a bak.
- Paketler oturum anahtariyla sifreli. Anahtar giriste yakalanir ve `session_key.json` dosyasina kaydedilir;
  ilk seferde makro/listen acikken karakter secimine cikip tekrar gir.
- Paket gelince `result_wait` beklenmez; `packet.after_packet` kadar beklenip devam edilir.
- Paket `packet.timeout` icinde gelmezse o deneme ekrandan kontrol edilir (logda `kaynak=ekran`).
- Paket ile ekran uyusmazsa paket esas alinir ve uyari basilir.
- Sunucu upgrade'i reddederse (yetersiz coin, uyumsuz item/scroll, ticaret acik) makro durur.

**`listen` hicbir sey gostermiyorsa** sunucu surumunde opcode farkli olabilir:

```
python upgrade_macro.py listen --debug
```

Elle bir upgrade yap; `upgrade_debug.log` dosyasinda o anda gelen `SERVER->CLIENT` paketlerine bak ve
dogru degerleri `config.json > packet.opcode / packet.subtype` alanlarina yaz.

## Ayarlar (`config.json`)

| Anahtar | Aciklama |
|---|---|
| `scrolls` | Seviye araligina gore scroll slotu. Ornek: `[{"from":0,"to":6,"slot":27},{"from":7,"to":9,"slot":28}]` |
| `delays.result_wait` | Confirm sonrasi animasyon/sonuc bekleme (sn). Yanlis "YANDI" goruyorsan artir. |
| `delays.*` | Diger adimlar arasi beklemeler (sn). |
| `empty_threshold` | Bos slot esigi. `check` ciktisina gore ayarla: bos slotlar bunun altinda, dolular ustunde olmali. |
| `place_method` | `right_click` veya `drag` (drag icin `anvil_item`/`anvil_scroll` kalibre edilir). |
| `buttons.ok` | Onay penceresi yoksa `null`. |
| `packet.interface` | TShark ag arayuzu numarasi (`tshark -D`). |
| `packet.opcode` / `packet.subtype` | Upgrade sonuc paketi (varsayilan `0x5B` / `0x02`). |
| `packet.timeout` | Confirm sonrasi paket icin en fazla bekleme (sn). |
| `packet.after_packet` | Paket geldikten sonra sonraki tiklamaya kadar bekleme (sn). |
| `burn_recheck` | Slot bos cikinca yanmis demeden once kac kez daha (1 sn arayla) bakilsin. |

Ilk kullanimda ucuz item'larla `--target 1` deneyip akisi izle, sonra beklemeleri ihtiyacina gore kis.
