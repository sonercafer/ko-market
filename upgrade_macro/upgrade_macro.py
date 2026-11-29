"""
Knight Online - Upgrade Makrosu (ekran + fare)

Oyuna, bellege veya aga dokunmaz. Sadece ekran goruntusu alir ve normal
fare tiklamasi gonderir. Item'in yanip yanmadigini, envanter slotunun
bosalip bosalmadigina bakarak anlar (OCR gerekmez).

Komutlar:
    python upgrade_macro.py calibrate                  # koordinatlari kaydet
    python upgrade_macro.py check [--hover]            # bos/dolu slot testi
    python upgrade_macro.py run --slots 1-20 --start 0 --target 7
    python upgrade_macro.py run --slots 1-20 --target 7 --sniffer   # paketle dogrula
    python upgrade_macro.py listen                     # sniffer baglantisini test et

--sniffer: market_sniffer.py ayni anda calisirken upgrade sonucunu (0x5B paketi)
yerel UDP ile alir. Paket gelirse kesin sonuc paketten alinir, gelmezse ekran
kontrolune donulur. Sniffer sadece dinler; oyuna paket gonderilmez.

Kisayollar (calisirken):
    F9  : duraklat / devam
    F12 : acil durdur
    Fareyi ekranin sol ust kosesine goturmek de durdurur (pyautogui FAILSAFE).
"""

from __future__ import annotations

import argparse
import csv
import json
import queue
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
EMPTY_REF_PATH = BASE / "empty_slot.png"
LOG_PATH = BASE / "upgrade_log.csv"

INV_COLS, INV_ROWS = 7, 4
INV_SLOTS = INV_COLS * INV_ROWS

DEFAULT_CONFIG = {
    # Envanter: 1. slotun (sol ust) ve 28. slotun (sag alt) merkezleri
    "inventory": {"first": None, "last": None},
    # Fare bekleme noktasi: tooltip cikmasin diye ekran okunurken fare buraya gider
    "park": None,
    "buttons": {"confirm": None, "ok": None},
    # "right_click": item/scroll'a sag tik ile anvil'e yerlestir
    # "drag": item/scroll'u anvil slotlarina surukle (anvil_item / anvil_scroll gerekir)
    "place_method": "right_click",
    "anvil_item": None,
    "anvil_scroll": None,
    # Seviye araligina gore hangi slottaki scroll kullanilacak.
    # Ornek: +0..+6 arasi slot 27'deki scroll, +7..+9 arasi slot 28'deki scroll.
    "scrolls": [{"from": 0, "to": 9, "slot": 28}],
    "delays": {
        "after_item": 0.4,
        "after_scroll": 0.4,
        "after_confirm": 0.4,
        "after_ok": 0.3,
        "result_wait": 3.0,
    },
    # Slot ile bos-slot referansi arasindaki ortalama piksel farki bunun altindaysa "bos"
    "empty_threshold": 18.0,
    # Slotun ne kadarlik orta kismi karsilastirilsin (0-1)
    "sample_ratio": 0.6,
    # Sonuc bos cikarsa yanmis demeden once kac kez daha bakilsin (gecikmeli donus icin)
    "burn_recheck": 2,
    # --sniffer ile: market_sniffer.py'nin upgrade sonucunu bildirdigi yerel UDP portu
    "sniffer": {
        "port": 47777,
        "timeout": 6.0,       # Confirm'den sonra paket icin en fazla bekleme (sn)
        "after_packet": 1.5,  # paket geldikten sonra animasyon/item donusu icin bekleme (sn)
    },
}


class StopMacro(Exception):
    pass


# --------------------------------------------------------------------------- #
# Yardimcilar
# --------------------------------------------------------------------------- #
def set_dpi_aware() -> None:
    """Windows olceklendirmesinde (125%, 150%) koordinatlarin kaymamasi icin."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def gui():
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    return pyautogui


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        sys.exit("config.json yok. Once:  python upgrade_macro.py calibrate")
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    for k, v in cfg.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    return merged


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def parse_slots(text: str) -> list[int]:
    """'1-5,8,10-12' -> [1,2,3,4,5,8,10,11,12]"""
    out: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
            out.extend(range(min(a, b), max(a, b) + 1))
        else:
            out.append(int(part))
    for s in out:
        if not 1 <= s <= INV_SLOTS:
            raise ValueError(f"Slot {s} gecersiz (1-{INV_SLOTS})")
    return list(dict.fromkeys(out))


def cell_step(cfg: dict) -> tuple[float, float]:
    (x1, y1), (x2, y2) = cfg["inventory"]["first"], cfg["inventory"]["last"]
    return (x2 - x1) / (INV_COLS - 1), (y2 - y1) / (INV_ROWS - 1)


def slot_center(cfg: dict, slot: int) -> tuple[int, int]:
    x1, y1 = cfg["inventory"]["first"]
    dx, dy = cell_step(cfg)
    r, c = divmod(slot - 1, INV_COLS)
    return round(x1 + c * dx), round(y1 + r * dy)


def nearest_slot(cfg: dict, x: int, y: int) -> int:
    return min(range(1, INV_SLOTS + 1),
               key=lambda s: (slot_center(cfg, s)[0] - x) ** 2 + (slot_center(cfg, s)[1] - y) ** 2)


def sample_size(cfg: dict) -> tuple[int, int]:
    dx, dy = cell_step(cfg)
    r = cfg["sample_ratio"]
    return max(4, int(abs(dx) * r)), max(4, int(abs(dy) * r))


def scroll_for_level(cfg: dict, level: int) -> int | None:
    for rule in cfg["scrolls"]:
        if rule["from"] <= level <= rule["to"]:
            return int(rule["slot"])
    return None


# --------------------------------------------------------------------------- #
# Ekran okuma
# --------------------------------------------------------------------------- #
class Screen:
    def __init__(self, cfg: dict):
        import numpy as np
        from PIL import Image

        self.np = np
        self.cfg = cfg
        self.w, self.h = sample_size(cfg)
        if not EMPTY_REF_PATH.exists():
            sys.exit("empty_slot.png yok. Kalibrasyonu tekrar yap.")
        ref = Image.open(EMPTY_REF_PATH).convert("RGB")
        if ref.size != (self.w, self.h):
            ref = ref.resize((self.w, self.h))
        self.ref = np.asarray(ref, dtype=np.int16)

    def park_mouse(self) -> None:
        if self.cfg.get("park"):
            gui().moveTo(*self.cfg["park"])
            time.sleep(0.15)

    def diff(self, slot: int) -> float:
        x, y = slot_center(self.cfg, slot)
        img = gui().screenshot(region=(x - self.w // 2, y - self.h // 2, self.w, self.h))
        arr = self.np.asarray(img.convert("RGB"), dtype=self.np.int16)
        return float(self.np.abs(arr - self.ref).mean())

    def is_empty(self, slot: int) -> bool:
        return self.diff(slot) < self.cfg["empty_threshold"]


# --------------------------------------------------------------------------- #
# Sniffer baglantisi (market_sniffer.py -> UDP 127.0.0.1)
# --------------------------------------------------------------------------- #
class PacketListener:
    """market_sniffer.py'nin gonderdigi upgrade sonuc olaylarini dinler."""

    def __init__(self, port: int):
        self.q: queue.Queue = queue.Queue()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind(("127.0.0.1", port))
        except OSError as e:
            sys.exit(f"UDP {port} portu acilamadi ({e}). Baska bir makro acik olabilir.")
        self.sock.settimeout(0.5)
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            try:
                data, _ = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self.q.put(json.loads(data.decode("utf-8")))
            except ValueError:
                pass

    def drain(self) -> None:
        while not self.q.empty():
            self.q.get_nowait()

    def wait(self, ctl: "Control", timeout: float) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            ctl.check()
            try:
                return self.q.get(timeout=0.1)
            except queue.Empty:
                continue
        return None


# --------------------------------------------------------------------------- #
# Kisayol kontrolu
# --------------------------------------------------------------------------- #
class Control:
    def __init__(self):
        self.stop = threading.Event()
        self.paused = threading.Event()

    def start(self) -> None:
        from pynput import keyboard

        def on_press(key):
            if key == keyboard.Key.f12:
                self.stop.set()
                print("\n[F12] Durduruluyor...")
            elif key == keyboard.Key.f9:
                if self.paused.is_set():
                    self.paused.clear()
                    print("\n[F9] Devam")
                else:
                    self.paused.set()
                    print("\n[F9] Duraklatildi (devam icin F9)")

        listener = keyboard.Listener(on_press=on_press)
        listener.daemon = True
        listener.start()

    def check(self) -> None:
        if self.stop.is_set():
            raise StopMacro
        while self.paused.is_set():
            if self.stop.is_set():
                raise StopMacro
            time.sleep(0.1)

    def sleep(self, sec: float) -> None:
        end = time.time() + sec
        while time.time() < end:
            self.check()
            time.sleep(min(0.05, max(0.0, end - time.time())))
        self.check()


# --------------------------------------------------------------------------- #
# Upgrade islemi
# --------------------------------------------------------------------------- #
def place(cfg: dict, slot: int, anvil_key: str) -> None:
    g = gui()
    x, y = slot_center(cfg, slot)
    if cfg["place_method"] == "drag":
        tx, ty = cfg[anvil_key]
        g.moveTo(x, y)
        g.dragTo(tx, ty, duration=0.25, button="left")
    else:
        g.rightClick(x, y)


def do_upgrade(cfg: dict, ctl: Control, item_slot: int, scroll_slot: int) -> None:
    g = gui()
    d = cfg["delays"]
    place(cfg, item_slot, "anvil_item")
    ctl.sleep(d["after_item"])
    place(cfg, scroll_slot, "anvil_scroll")
    ctl.sleep(d["after_scroll"])
    g.click(*cfg["buttons"]["confirm"])
    ctl.sleep(d["after_confirm"])
    if cfg["buttons"].get("ok"):
        g.click(*cfg["buttons"]["ok"])
        ctl.sleep(d["after_ok"])


def screen_burned(cfg: dict, ctl: Control, screen: Screen, slot: int) -> bool:
    screen.park_mouse()
    burned = screen.is_empty(slot)
    for _ in range(cfg["burn_recheck"]):
        if not burned:
            break
        ctl.sleep(1.0)
        burned = screen.is_empty(slot)
    return burned


def log_row(slot: int, frm: int, result: str, scroll_slot: int, source: str = "ekran",
            item: str = "") -> None:
    new = not LOG_PATH.exists()
    with LOG_PATH.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["zaman", "slot", "seviye", "hedef_seviye", "sonuc", "scroll_slot", "kaynak", "item"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), slot, frm, frm + 1, result,
                    scroll_slot, source, item])


def resolve_result(cfg: dict, ctl: Control, screen: Screen, slot: int,
                   listener: PacketListener | None) -> tuple[str, str, str]:
    """
    Denemenin sonucunu dondurur: (sonuc, kaynak, item_adi)
    sonuc: "ok" | "burn" | "error:<aciklama>"
    """
    d = cfg["delays"]
    if listener is None:
        ctl.sleep(d["result_wait"])
        return ("burn" if screen_burned(cfg, ctl, screen, slot) else "ok"), "ekran", ""

    sn = cfg["sniffer"]
    ev = listener.wait(ctl, sn["timeout"])
    if ev is None:
        print("   ! Sniffer'dan paket gelmedi, ekrandan kontrol ediliyor.")
        ctl.sleep(max(0.0, d["result_wait"] - sn["timeout"]))
        return ("burn" if screen_burned(cfg, ctl, screen, slot) else "ok"), "ekran", ""

    item = ev.get("item_name") or (str(ev["item_id"]) if ev.get("item_id") else "")
    if ev.get("result") == "error":
        return f"error:{ev.get('error') or 'kod ' + str(ev.get('code'))}", "paket", item

    ctl.sleep(sn["after_packet"])
    result = "ok" if ev.get("result") == "success" else "burn"
    # Ekranla capraz kontrol: uyusmazlik kalibrasyon/zamanlama sorununa isaret eder.
    screen.park_mouse()
    if screen.is_empty(slot) != (result == "burn"):
        print(f"   ! Paket '{result}' diyor ama ekran farkli gosteriyor; paket esas alindi. "
              "Beklemeleri veya empty_threshold'u kontrol et.")
    return result, "paket", item


def run(cfg: dict, slots: list[int], start: int, target: int, countdown: int,
        use_sniffer: bool = False) -> None:
    scroll_slots = {int(r["slot"]) for r in cfg["scrolls"]}
    bad = scroll_slots & set(slots)
    if bad:
        sys.exit(f"Scroll slotlari ({sorted(bad)}) basilacak slot listesinde olamaz.")
    if start >= target:
        sys.exit("--start, --target'tan kucuk olmali.")

    screen = Screen(cfg)
    ctl = Control()
    ctl.start()
    listener = PacketListener(cfg["sniffer"]["port"]) if use_sniffer else None
    if listener:
        print(f"Sniffer dogrulamasi acik (udp 127.0.0.1:{cfg['sniffer']['port']}). "
              "market_sniffer.py calisiyor olmali.")

    print(f"{len(slots)} slot, +{start} -> +{target}. Anvil penceresini ac ve oyuna gec.")
    for i in range(countdown, 0, -1):
        print(f"  {i}...", end="\r")
        time.sleep(1)

    stats = {"try": 0, "ok": 0, "burn": 0, "done": 0, "paket": 0, "ekran": 0}
    tries_by_level: dict[int, list[int]] = {}

    try:
        for slot in slots:
            level = start
            screen.park_mouse()
            if screen.is_empty(slot):
                print(f"Slot {slot:2d}: bos, atlaniyor")
                continue
            while level < target:
                ctl.check()
                scroll_slot = scroll_for_level(cfg, level)
                if scroll_slot is None:
                    print(f"+{level} icin scroll tanimli degil (config.json > scrolls). Duruyor.")
                    return
                screen.park_mouse()
                if screen.is_empty(scroll_slot):
                    print(f"Slot {scroll_slot}'daki scroll bitti. Duruyor.")
                    return

                if listener:
                    listener.drain()
                do_upgrade(cfg, ctl, slot, scroll_slot)
                result, source, item = resolve_result(cfg, ctl, screen, slot, listener)

                if result.startswith("error:"):
                    print(f"Slot {slot:2d}: sunucu upgrade'i reddetti ({result[6:]}). Duruyor.")
                    log_row(slot, level, "HATA", scroll_slot, source, item)
                    return

                stats["try"] += 1
                stats[source] += 1
                rec = tries_by_level.setdefault(level, [0, 0])
                rec[0] += 1
                tag = f"[{source}]" + (f" {item}" if item else "")
                if result == "burn":
                    stats["burn"] += 1
                    log_row(slot, level, "YANDI", scroll_slot, source, item)
                    print(f"Slot {slot:2d}: +{level} -> +{level + 1}  YANDI  {tag}")
                    break
                rec[1] += 1
                stats["ok"] += 1
                log_row(slot, level, "BASARILI", scroll_slot, source, item)
                level += 1
                print(f"Slot {slot:2d}: +{level - 1} -> +{level}  basarili  {tag}")
            else:
                stats["done"] += 1
                print(f"Slot {slot:2d}: hedef +{target} tamam")
    except StopMacro:
        print("Kullanici durdurdu.")
    finally:
        print("\n--- Ozet ---")
        print(f"Deneme: {stats['try']}  Basarili: {stats['ok']}  Yanan: {stats['burn']}  "
              f"Hedefe ulasan: {stats['done']}")
        if listener:
            print(f"Sonuc kaynagi: paket {stats['paket']}, ekran {stats['ekran']}")
        for lv in sorted(tries_by_level):
            n, ok = tries_by_level[lv]
            print(f"  +{lv} -> +{lv + 1}: {ok}/{n}  (%{100 * ok / n:.0f})")
        print(f"Log: {LOG_PATH}")


# --------------------------------------------------------------------------- #
# Kalibrasyon ve test
# --------------------------------------------------------------------------- #
def wait_key(prompt: str, allow_skip: bool = False):
    from pynput import keyboard

    print(prompt + ("  [F8 = kaydet, F7 = atla]" if allow_skip else "  [F8 = kaydet]"))
    pressed = {}

    def on_press(key):
        if key == keyboard.Key.f8:
            pressed["k"] = "cap"
            return False
        if allow_skip and key == keyboard.Key.f7:
            pressed["k"] = "skip"
            return False
        if key == keyboard.Key.f12:
            pressed["k"] = "abort"
            return False

    with keyboard.Listener(on_press=on_press) as listener:
        listener.join()
    if pressed.get("k") == "abort":
        sys.exit("Kalibrasyon iptal.")
    if pressed.get("k") == "skip":
        print("   atlandi")
        return None
    pos = gui().position()
    print(f"   -> ({pos[0]}, {pos[1]})")
    return [int(pos[0]), int(pos[1])]


def ask(prompt: str, default):
    raw = input(f"{prompt} [{default}]: ").strip()
    return type(default)(raw) if raw else default


def calibrate() -> None:
    cfg = load_config() if CONFIG_PATH.exists() else json.loads(json.dumps(DEFAULT_CONFIG))

    print("=== Kalibrasyon ===")
    print("Oyunda Magic Anvil (upgrade) penceresini ac. Fareyi istenen yere goturup F8'e bas.")
    print("Oyun penceresi odakta olabilir, tuslar global dinleniyor. F12 = iptal.\n")

    method = ask("Yerlestirme yontemi: 1 = sag tik, 2 = surukle", 1)
    cfg["place_method"] = "drag" if method == 2 else "right_click"

    cfg["inventory"]["first"] = wait_key("1) Envanterin SOL UST slotunun (1. slot) ortasi")
    cfg["inventory"]["last"] = wait_key("2) Envanterin SAG ALT slotunun (28. slot) ortasi")
    cfg["park"] = wait_key("3) Farenin bekleyecegi bos bir nokta (pencerede item/buton olmayan yer)")
    cfg["buttons"]["confirm"] = wait_key("4) Upgrade / Confirm butonu")
    cfg["buttons"]["ok"] = wait_key("5) Onay penceresindeki OK butonu (yoksa atla)", allow_skip=True)
    if cfg["place_method"] == "drag":
        cfg["anvil_item"] = wait_key("6) Anvil'deki ITEM yuvasi")
        cfg["anvil_scroll"] = wait_key("7) Anvil'deki SCROLL yuvasi")

    pos = wait_key("8) BOS bir envanter slotunun ustune gel (referans goruntu alinacak)")
    slot = nearest_slot(cfg, *pos)
    g = gui()
    g.moveTo(*cfg["park"])
    time.sleep(0.3)
    w, h = sample_size(cfg)
    x, y = slot_center(cfg, slot)
    g.screenshot(region=(x - w // 2, y - h // 2, w, h)).save(EMPTY_REF_PATH)
    print(f"   slot {slot} referans olarak kaydedildi -> {EMPTY_REF_PATH.name}")

    scroll_slot = ask("\nScroll hangi slotta? (1-28)", int(cfg["scrolls"][0]["slot"]))
    max_lv = ask("Bu scroll en fazla hangi seviyedeki item'a basilsin? (ornek 6 = +6->+7'ye kadar)",
                 int(cfg["scrolls"][0]["to"]))
    cfg["scrolls"] = [{"from": 0, "to": max_lv, "slot": scroll_slot}]
    print("Farkli seviyeler icin farkli scroll kullanacaksan config.json > scrolls listesine ekle.")

    save_config(cfg)
    print(f"\nKaydedildi: {CONFIG_PATH}\nSimdi test et:  python upgrade_macro.py check --hover")


def check(hover: bool) -> None:
    cfg = load_config()
    screen = Screen(cfg)
    g = gui()
    if hover:
        print("Fare her slotun ve butonun uzerinden gececek. Yanlis yer varsa kalibrasyonu tekrarla.")
        time.sleep(2)
        for s in range(1, INV_SLOTS + 1):
            g.moveTo(*slot_center(cfg, s), duration=0.08)
        for name in ("confirm", "ok"):
            if cfg["buttons"].get(name):
                g.moveTo(*cfg["buttons"][name], duration=0.3)
                time.sleep(0.4)
    screen.park_mouse()
    thr = cfg["empty_threshold"]
    print(f"\nSlot farklari (esik {thr}; '.' = bos, '#' = dolu):\n")
    for r in range(INV_ROWS):
        row = []
        for c in range(INV_COLS):
            s = r * INV_COLS + c + 1
            d = screen.diff(s)
            row.append(f"{s:2d}:{d:5.1f}{'.' if d < thr else '#'}")
        print("  ".join(row))
    print("\nBos slotlar '.' cikmiyorsa config.json'daki empty_threshold'u ayarla.")


def listen(port: int) -> None:
    """Sniffer'dan gelen upgrade olaylarini ekrana basar (elle upgrade yaparak test icin)."""
    listener = PacketListener(port)
    ctl = Control()
    print(f"udp 127.0.0.1:{port} dinleniyor. market_sniffer.py'yi calistir ve oyunda elle bir upgrade yap. "
          "Cikis: Ctrl+C")
    try:
        while True:
            ev = listener.wait(ctl, 3600)
            if ev:
                print(f"{datetime.now():%H:%M:%S}  sonuc={ev.get('result'):<7} kod={ev.get('code')} "
                      f"item={ev.get('item_name') or ev.get('item_id')} pos={ev.get('pos')} "
                      f"{ev.get('error', '')}")
    except KeyboardInterrupt:
        pass


def main() -> None:
    set_dpi_aware()
    p = argparse.ArgumentParser(description="Knight Online upgrade makrosu")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("calibrate", help="koordinatlari kaydet")
    c = sub.add_parser("check", help="bos/dolu slot testi")
    c.add_argument("--hover", action="store_true", help="fareyi kalibre noktalarin uzerinden gecir")
    r = sub.add_parser("run", help="upgrade baslat")
    r.add_argument("--slots", required=True, help="basilacak slotlar, ornek: 1-20 veya 1-5,8")
    r.add_argument("--start", type=int, default=0, help="item'larin su anki seviyesi (varsayilan 0)")
    r.add_argument("--target", type=int, required=True, help="hedef seviye, ornek 7")
    r.add_argument("--countdown", type=int, default=5, help="baslamadan once bekleme (sn)")
    r.add_argument("--sniffer", action="store_true",
                   help="sonucu market_sniffer.py'den gelen paketle dogrula")
    sub.add_parser("listen", help="sniffer'dan gelen upgrade olaylarini goster")
    a = p.parse_args()

    if a.cmd == "calibrate":
        calibrate()
    elif a.cmd == "check":
        check(a.hover)
    elif a.cmd == "listen":
        port = load_config()["sniffer"]["port"] if CONFIG_PATH.exists() else DEFAULT_CONFIG["sniffer"]["port"]
        listen(port)
    else:
        run(load_config(), parse_slots(a.slots), a.start, a.target, a.countdown, a.sniffer)


if __name__ == "__main__":
    main()
