# Upgrade Makrosu

Magic Anvil'de item'lari hedef seviyeye (+N) kadar sirayla basan ekran + fare makrosu.
Oyuna, bellege veya aga dokunmaz; ekran goruntusu alir ve normal fare tiklamasi gonderir.

> **Uyari:** Resmi sunucularda (NTTGame/USKO) her turlu otomasyon kullanim sartlarina aykiridir
> ve hesabin banlanmasina yol acabilir. Kullanim riski tamamen sana aittir.

## Nasil calisir

1. Item'a sag tik (veya surukle) ile anvil'e koyar, seviyesine uygun scroll'u koyar, **Confirm** (ve varsa **OK**) basar.
2. `result_wait` kadar bekler, fareyi kenara ceker ve item'in slotuna bakar:
   - slot **doluysa** basarili, seviye +1;
   - slot **bossa** item yanmis, siradaki slota gecer.
3. Item hedefe ulasinca siradaki slota gecer. Scroll bitince veya tum slotlar bitince durur.

Seviye ekrandan okunmaz; `--start` ile verdigin seviyeden sayarak takip edilir.
Bu yuzden ayni komutta basilan item'larin hepsi ayni seviyede olmali.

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
python upgrade_macro.py run --slots 1-20 --start 0 --target 7
```

- **calibrate**: Anvil penceresi acikken fareyi istenen noktaya goturup F8 ile kaydedersin
  (envanter 1. ve 28. slot, bos nokta, Confirm, OK, bos bir slot). Sonra scroll slotunu sorar.
- **check**: 28 slotun bos/dolu durumunu ve fark degerlerini tablo olarak basar. `--hover` fareyi tum noktalarin uzerinden gecirir.
- **run**: `--slots` basilacak slotlar (`1-20`, `1-5,9`), `--start` mevcut seviye, `--target` hedef.

Calisirken: **F9** duraklat/devam, **F12** durdur, fareyi sol ust koseye goturmek de durdurur.

Her deneme `upgrade_log.csv` dosyasina yazilir; bitince seviye bazinda basari orani ozetlenir.

## Sniffer ile dogrulama (`--sniffer`)

Ekran kontrolu zamanlamaya ve esige baglidir. `market_sniffer.py` ayni anda calisiyorsa sunucunun
gonderdigi upgrade sonuc paketini (opcode `0x5B` / `0x02`) okuyup makroya bildirir; makro sonucu kesin olarak bilir.

```
start_sniffer.bat                                   # ayri pencerede
python upgrade_macro.py listen                      # once test: oyunda elle bir upgrade yap
python upgrade_macro.py run --slots 1-20 --target 7 --sniffer
```

- Sniffer sadece dinler, sonucu `127.0.0.1:47777` adresine UDP ile yollar. Oyuna paket gonderilmez.
- Paket gelince `result_wait` beklenmez; `sniffer.after_packet` kadar beklenip devam edilir.
- Paket `sniffer.timeout` icinde gelmezse o deneme ekrandan kontrol edilir (logda `kaynak=ekran`).
- Paket ile ekran uyusmazsa paket esas alinir ve uyari basilir.
- Sunucu upgrade'i reddederse (yetersiz coin, uyumsuz item/scroll, ticaret acik) makro durur.
- Oturum anahtari yakalanmamissa paketler cozulmez: karakter secimine cikip tekrar gir.

**`listen` hicbir sey gostermiyorsa** sunucu surumunde opcode farkli olabilir. Sniffer'i debug modunda calistir:

```
set KO_UPGRADE_DEBUG=1
python market_sniffer.py 6
```

Elle bir upgrade yap; `upgrade_debug.log` dosyasinda o anda gelen `SERVER -> CLIENT` paketlerine bak.
Dogru opcode/alt tipi bulunca `KO_UPGRADE_OPCODE` ve `KO_UPGRADE_SUBTYPE` ortam degiskenleriyle ver
(ornek `set KO_UPGRADE_OPCODE=0x5B`). Port: `KO_UPGRADE_PORT` (makroda `config.json > sniffer.port`).

## Ayarlar (`config.json`)

| Anahtar | Aciklama |
|---|---|
| `scrolls` | Seviye araligina gore scroll slotu. Ornek: `[{"from":0,"to":6,"slot":27},{"from":7,"to":9,"slot":28}]` |
| `delays.result_wait` | Confirm sonrasi animasyon/sonuc bekleme (sn). Yanlis "YANDI" goruyorsan artir. |
| `delays.*` | Diger adimlar arasi beklemeler (sn). |
| `empty_threshold` | Bos slot esigi. `check` ciktisina gore ayarla: bos slotlar bunun altinda, dolular ustunde olmali. |
| `place_method` | `right_click` veya `drag` (drag icin `anvil_item`/`anvil_scroll` kalibre edilir). |
| `buttons.ok` | Onay penceresi yoksa `null`. |
| `sniffer.timeout` | Confirm sonrasi paket icin en fazla bekleme (sn). |
| `sniffer.after_packet` | Paket geldikten sonra sonraki tiklamaya kadar bekleme (sn). |
| `burn_recheck` | Slot bos cikinca yanmis demeden once kac kez daha (1 sn arayla) bakilsin. |

Ilk kullanimda ucuz item'larla `--target 1` deneyip akisi izle, sonra beklemeleri ihtiyacina gore kis.
