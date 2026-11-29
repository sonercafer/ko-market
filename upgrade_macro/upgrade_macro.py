"""
Knight Online - Upgrade Makrosu (ekran + fare)

Oyuna, bellege veya aga dokunmaz. Sadece ekran goruntusu alir ve normal
fare tiklamasi gonderir. Item'in yanip yanmadigini, envanter slotunun
bosalip bosalmadigina bakarak anlar (OCR gerekmez).

Komutlar:
    python upgrade_macro.py calibrate                  # koordinatlari kaydet
    python upgrade_macro.py check [--hover]            # bos/dolu slot testi + check_grid.png
    python upgrade_macro.py run                        # soru sorarak baslat (kac item, seviye...)
    (varsayilan sira: katman katman; her item'a sirayla birer kez basilir, hedef yuksekse turlar
     halinde devam eder. Eski davranis: --order item)
    python upgrade_macro.py run --count 8 --start 0 --target 7 --packet
    python upgrade_macro.py run --slots 1-5,9 --target 7            # slotlari elle ver
    python upgrade_macro.py listen [--debug]           # paket izlemeyi test et
    python upgrade_macro.py calibrate-npc              # anvil NPC + 'Upgrade Item' noktasi
    python upgrade_macro.py hizli                      # en hizli mod: ekran/ag yok, F8 ile tur

Anvil dongusu (calibrate-npc sonrasi acik): her denemeden sonra ESC ile anvil kapatilir,
NPC'ye sag tik -> 'Upgrade Item' ile tekrar acilir; sonuc animasyonu beklenmez.

--packet: Makro kendi icinde TShark ile ag trafigini pasif dinler ve sunucunun
upgrade sonuc paketini (0x5B) okur. Paket gelirse kesin sonuc paketten alinir,
gelmezse ekran kontrolune donulur. Oyuna hicbir paket gonderilmez; baska bir
uygulamanin calismasi gerekmez.

Kisayollar (calisirken):
    F9  : duraklat / devam
    F12 : acil durdur
    Fareyi ekranin sol ust kosesine goturmek de durdurur (pyautogui FAILSAFE).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
EMPTY_REF_PATH = BASE / "empty_slot.png"
LOG_PATH = BASE / "upgrade_log.csv"
GRID_PATH = BASE / "check_grid.png"
ANVIL_SIG_PATH = BASE / "anvil_open.png"   # anvil acikken Confirm butonu cevresi
SIG_W, SIG_H = 60, 24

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
    # Slot ile bos-slot referansi arasindaki ortalama piksel farki bunun altindaysa "bos".
    # Her calismada envanterdeki degerlere gore otomatik hesaplanir; ayrisma yoksa bu kullanilir.
    "empty_threshold": 18.0,
    # Slotun ne kadarlik orta kismi karsilastirilsin (0-1)
    "sample_ratio": 0.6,
    # Sonuc bos cikarsa yanmis demeden once kac kez daha bakilsin (gecikmeli donus icin)
    "burn_recheck": 2,
    # Anvil dongusu: Confirm -> ESC -> NPC'ye sag tik -> 'Upgrade Item' -> sonraki deneme
    "reopen": {
        "enabled": False,
        "npc": None,           # anvil NPC'sinin ekrandaki yeri (sag tiklanir)
        "menu": None,          # NPC menusundeki 'Upgrade Item' secenegi
        "esc_count": 1,        # anvil'i kapatmak icin kac ESC
        "after_esc": 0.5,
        "after_npc": 0.8,
        "after_menu": 1.0,
    },
    # --packet ile: TShark uzerinden upgrade sonuc paketini dinleme
    "packet": {
        "interface": "6",      # TShark ag arayuzu numarasi ("tshark -D" listesi)
        "tshark": None,        # tshark.exe yolu (bos = otomatik bul)
        "ports": "15001-15200",
        "opcode": "0x5B",
        "subtype": "0x02",
        "timeout": 6.0,        # Confirm'den sonra paket icin en fazla bekleme (sn)
        "after_packet": 1.5,   # paket geldikten sonra animasyon/item donusu icin bekleme (sn)
    },
}


class StopMacro(Exception):
    pass


class InputBlocked(Exception):
    pass


INPUT_BLOCKED_MSG = """
!!! Fare girdisi oyuna ulasmiyor (imlec istenen yere gitmedi).
    1) Komut istemini 'Yonetici olarak calistir' ile ac ve tekrar dene.
    2) Zaten yoneticiysen: oyunun koruma yazilimi yazilimla uretilen fare/klavye
       girdisini engelliyor. Bu durumda ekran+fare makrosu bu oyunda calismaz.
"""


def is_admin() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return True


def ensure_admin() -> None:
    """Yonetici degilsek uyar ve yonetici olarak yeniden baslatmayi teklif et."""
    if is_admin():
        return
    print("! Bu komut istemi YONETICI degil. Oyun yonetici olarak calistigi icin Windows,")
    print("  makronun fare tiklamalarini oyun penceresine iletmez.")
    ans = input("Yonetici olarak yeniden baslatilsin mi? (e/h) [e]: ").strip().lower()
    if ans in ("", "e", "evet", "y"):
        import ctypes
        import subprocess

        params = subprocess.list2cmdline([str(Path(__file__).resolve())] + sys.argv[1:])
        # /k: islem bitince pencere kapanmasin, cikti okunabilsin
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "cmd.exe", f'/k cd /d "{BASE}" && "{sys.executable}" {params}', None, 1)
        if rc <= 32:
            print("Yeniden baslatilamadi (UAC reddedildi?). Komut istemini elle yonetici olarak ac.")
        sys.exit(0)
    print("Devam ediliyor; tiklamalar oyuna ulasmayabilir.\n")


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


def auto_threshold(values: list[float], fallback: float) -> float:
    """
    Bos/dolu ayrimi icin esik: degerleri iki gruba ayiran (Otsu) noktanin ortasi.
    0.0 (referansin kendisi = bos) her zaman eklenir. Gruplar belirgin ayrismiyorsa fallback.
    """
    vals = sorted([0.0] + list(values))
    best, split = -1.0, None
    for i in range(1, len(vals)):
        lo, hi = vals[:i], vals[i:]
        m1, m2 = sum(lo) / len(lo), sum(hi) / len(hi)
        score = len(lo) * len(hi) * (m2 - m1) ** 2
        if score > best:
            best, split = score, i
    lo, hi = vals[:split], vals[split:]
    if not hi or (sum(hi) / len(hi) - sum(lo) / len(lo)) < 10 or hi[0] - lo[-1] < 5:
        return fallback
    return (lo[-1] + hi[0]) / 2


def press(x: int, y: int, button: str = "left") -> None:
    """Oyunlarin kacirmamasi icin: once fareyi gotur, sonra kisa basili tutarak tikla."""
    g = gui()
    g.moveTo(x, y, duration=0.1)
    time.sleep(0.08)
    cx, cy = g.position()
    if abs(cx - x) > 3 or abs(cy - y) > 3:
        raise InputBlocked
    g.mouseDown(button=button)
    time.sleep(0.07)
    g.mouseUp(button=button)


def press_esc() -> None:
    """ESC tusu. Windows'ta oyunlarin okudugu tarama koduyla (scan code) gonderilir."""
    if sys.platform != "win32":
        gui().press("esc")
        return
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def send(flags: int) -> None:
        inp = INPUT(type=1, u=_U(ki=KEYBDINPUT(wVk=0x1B, wScan=0x01, dwFlags=0x0008 | flags)))
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    send(0)
    time.sleep(0.06)
    send(0x0002)


def drag(x1: int, y1: int, x2: int, y2: int) -> None:
    g = gui()
    g.moveTo(x1, y1, duration=0.1)
    time.sleep(0.08)
    g.mouseDown()
    time.sleep(0.1)
    g.moveTo(x2, y2, duration=0.3)
    time.sleep(0.1)
    g.mouseUp()


def grid_warnings(cfg: dict) -> list[str]:
    dx, dy = cell_step(cfg)
    out = []
    if dx <= 0 or dy <= 0:
        out.append("1. slot sol ustte, 28. slot sag altta olmali (noktalar ters/yanlis).")
    elif not (15 <= dx <= 150 and 15 <= dy <= 150):
        out.append(f"Slot araligi {dx:.0f}x{dy:.0f} px, normal degil (yanlis noktaya F8 basilmis olabilir).")
    elif abs(dx - dy) / max(dx, dy) > 0.25:
        out.append(f"Slotlar kare olmali ama aralik {dx:.0f}x{dy:.0f} px (noktalardan biri kaymis).")
    return out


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
        self.thr = float(cfg["empty_threshold"])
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

    def grab(self):
        return self.np.asarray(gui().screenshot().convert("RGB"), dtype=self.np.int16)

    def sample(self, slot: int, frame=None):
        frame = self.grab() if frame is None else frame
        x, y = slot_center(self.cfg, slot)
        x0, y0 = max(0, x - self.w // 2), max(0, y - self.h // 2)
        return frame[y0:y0 + self.h, x0:x0 + self.w]

    def diff(self, slot: int, frame=None) -> float:
        a = self.sample(slot, frame)
        r = self.ref[:a.shape[0], :a.shape[1]]
        return float(self.np.abs(a - r).mean()) if a.size else 0.0

    def diffs(self) -> dict[int, float]:
        frame = self.grab()
        return {s: self.diff(s, frame) for s in range(1, INV_SLOTS + 1)}

    def update_threshold(self) -> dict[int, float]:
        """Envanteri okuyup bos/dolu esigini otomatik belirler."""
        self.park_mouse()
        d = self.diffs()
        self.thr = auto_threshold(list(d.values()), float(self.cfg["empty_threshold"]))
        return d

    def is_empty(self, slot: int) -> bool:
        return self.diff(slot) < self.thr

    def save_grid(self, diffs: dict[int, float] | None = None, path: Path = GRID_PATH) -> Path:
        """Slot orneklerini, butonlari ve bos/dolu sonucunu ekran goruntusu uzerine cizer."""
        from PIL import ImageDraw

        img = gui().screenshot().convert("RGB")
        dr = ImageDraw.Draw(img)
        dx, dy = cell_step(self.cfg)
        for s in range(1, INV_SLOTS + 1):
            x, y = slot_center(self.cfg, s)
            empty = diffs is not None and diffs[s] < self.thr
            color = (0, 255, 0) if empty else (255, 40, 40)
            dr.rectangle([x - dx / 2, y - dy / 2, x + dx / 2, y + dy / 2], outline=(255, 255, 0))
            dr.rectangle([x - self.w // 2, y - self.h // 2, x + self.w // 2, y + self.h // 2], outline=color, width=2)
            label = f"{s}" + (f":{diffs[s]:.0f}" if diffs else "")
            dr.text((x - dx / 2 + 2, y - dy / 2 + 1), label, fill=(255, 255, 0))
        points = {"park": self.cfg.get("park"), "confirm": self.cfg["buttons"].get("confirm"),
                  "ok": self.cfg["buttons"].get("ok"), "anvil_item": self.cfg.get("anvil_item"),
                  "anvil_scroll": self.cfg.get("anvil_scroll")}
        for name, pt in points.items():
            if pt:
                x, y = pt
                dr.line([x - 8, y, x + 8, y], fill=(0, 200, 255), width=2)
                dr.line([x, y - 8, x, y + 8], fill=(0, 200, 255), width=2)
                dr.text((x + 6, y + 4), name, fill=(0, 200, 255))
        # Envanter + butonlar etrafini kirp
        xs = [slot_center(self.cfg, s)[0] for s in (1, INV_SLOTS)] + [p[0] for p in points.values() if p]
        ys = [slot_center(self.cfg, s)[1] for s in (1, INV_SLOTS)] + [p[1] for p in points.values() if p]
        m = int(max(dx, dy)) + 20
        box = (max(0, min(xs) - m), max(0, min(ys) - m), min(img.width, max(xs) + m), min(img.height, max(ys) + m))
        img = img.crop(box)
        img = img.resize((img.width * 2, img.height * 2))
        img.save(path)
        return path


# --------------------------------------------------------------------------- #
# Paket izleme
# --------------------------------------------------------------------------- #
def make_watcher(cfg: dict, debug: bool = False):
    try:
        from packet_watch import PacketWatcher
    except ImportError as e:
        sys.exit(f"Paket izleme icin eksik kutuphane: {e}. 'pip install -r requirements.txt' calistir.")
    pc = cfg["packet"]
    w = PacketWatcher(interface=pc["interface"], opcode=int(str(pc["opcode"]), 0),
                      subtype=int(str(pc["subtype"]), 0), ports=pc["ports"],
                      tshark=pc.get("tshark"), debug=debug)
    try:
        w.start()
    except RuntimeError as e:
        sys.exit(str(e))
    time.sleep(1.5)
    if not w.alive:
        print("TShark baslamadi / kapandi.")
        for line in w.stderr_tail:
            print("  tshark: " + line)
        print(f"Arayuz: {pc['interface']}. Liste icin:  python upgrade_macro.py interfaces")
        print("Komut istemini yonetici olarak actigindan emin ol.")
        sys.exit(1)
    print(f"Paket izleme acik (arayuz {pc['interface']}, opcode {pc['opcode']}/{pc['subtype']}).")
    if not w.has_key:
        print("  Kayitli oturum anahtari yok: oyunda karakter secimine cikip tekrar gir.")
    return w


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
    x, y = slot_center(cfg, slot)
    if cfg["place_method"] == "drag":
        drag(x, y, *cfg[anvil_key])
    else:
        press(x, y, "right")


def do_upgrade(cfg: dict, ctl: Control, item_slot: int, scroll_slot: int) -> None:
    d = cfg["delays"]
    place(cfg, item_slot, "anvil_item")
    ctl.sleep(d["after_item"])
    place(cfg, scroll_slot, "anvil_scroll")
    ctl.sleep(d["after_scroll"])
    press(*cfg["buttons"]["confirm"])
    ctl.sleep(d["after_confirm"])
    if cfg["buttons"].get("ok"):
        press(*cfg["buttons"]["ok"])
        ctl.sleep(d["after_ok"])


def open_anvil(cfg: dict, ctl: Control) -> None:
    ro = cfg["reopen"]
    press(*ro["npc"], "right")
    ctl.sleep(ro["after_npc"])
    press(*ro["menu"])
    ctl.sleep(ro["after_menu"])


def close_anvil(cfg: dict, ctl: Control) -> None:
    ro = cfg["reopen"]
    for _ in range(int(ro["esc_count"])):
        press_esc()
        ctl.sleep(0.15)
    ctl.sleep(ro["after_esc"])


def _sig_region(cfg: dict) -> tuple[int, int, int, int]:
    x, y = cfg["buttons"]["confirm"]
    return x - SIG_W // 2, y - SIG_H // 2, SIG_W, SIG_H


def save_anvil_signature(cfg: dict) -> None:
    screen_park = cfg.get("park")
    if screen_park:
        gui().moveTo(*screen_park)
        time.sleep(0.2)
    gui().screenshot(region=_sig_region(cfg)).save(ANVIL_SIG_PATH)


def anvil_visible(cfg: dict, screen: Screen) -> bool:
    """
    Anvil penceresi acik mi? Kayitli imza (anvil_open.png) varsa Confirm butonu cevresini onunla
    karsilastirir; yoksa ilk scroll slotunun dolu gorunmesine bakar.
    """
    screen.park_mouse()
    if ANVIL_SIG_PATH.exists():
        import numpy as np
        from PIL import Image

        ref = np.asarray(Image.open(ANVIL_SIG_PATH).convert("RGB"), dtype=np.int16)
        cur = np.asarray(gui().screenshot(region=_sig_region(cfg)).convert("RGB"), dtype=np.int16)
        if cur.shape == ref.shape:
            return float(np.abs(cur - ref).mean()) < 20
    return not screen.is_empty(int(cfg["scrolls"][0]["slot"]))


def ensure_anvil_open(cfg: dict, ctl: Control, screen: Screen, tries: int = 2) -> bool:
    for _ in range(tries):
        if anvil_visible(cfg, screen):
            return True
        open_anvil(cfg, ctl)
    return anvil_visible(cfg, screen)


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
                   listener, reopened: bool = False) -> tuple[str, str, str]:
    """
    Denemenin sonucunu dondurur: (sonuc, kaynak, item_adi)
    sonuc: "ok" | "burn" | "error:<aciklama>"
    reopened: anvil ESC ile kapatilip yeniden acildi; animasyon beklenmez.
    """
    d = cfg["delays"]
    if listener is None:
        if not reopened:
            ctl.sleep(d["result_wait"])
        return ("burn" if screen_burned(cfg, ctl, screen, slot) else "ok"), "ekran", ""

    sn = cfg["packet"]
    ev = listener.wait(sn["timeout"], ctl.check)
    if ev is None:
        print("   ! Sonuc paketi gelmedi, ekrandan kontrol ediliyor.")
        if not reopened:
            ctl.sleep(max(0.0, d["result_wait"] - sn["timeout"]))
        return ("burn" if screen_burned(cfg, ctl, screen, slot) else "ok"), "ekran", ""

    item = str(ev["item_id"]) if ev.get("item_id") else ""
    if ev.get("result") == "error":
        return f"error:{ev.get('error')}", "paket", item

    if not reopened:
        ctl.sleep(sn["after_packet"])
    result = "ok" if ev.get("result") == "success" else "burn"
    # Ekranla capraz kontrol: uyusmazlik kalibrasyon/zamanlama sorununa isaret eder.
    screen.park_mouse()
    if screen.is_empty(slot) != (result == "burn"):
        print(f"   ! Paket '{result}' diyor ama ekran farkli gosteriyor; paket esas alindi. "
              "Beklemeleri ve 'check' ciktisini kontrol et.")
    return result, "paket", item


def wait_confirm() -> bool:
    """Oyundayken F8 = onay, F12 = iptal."""
    from pynput import keyboard

    res = {}

    def on_press(key):
        if key in (keyboard.Key.f8, keyboard.Key.f12):
            res["ok"] = key == keyboard.Key.f8
            return False

    with keyboard.Listener(on_press=on_press) as listener:
        listener.join()
    return res.get("ok", False)


def select_slots(cfg: dict, screen: Screen, count: int) -> list[int]:
    """Envanteri 1'den 28'e gezip scroll olmayan ilk `count` dolu slotu secer."""
    scroll_slots = {int(r["slot"]) for r in cfg["scrolls"]}
    diffs = screen.update_threshold()
    filled = [s for s in range(1, INV_SLOTS + 1) if s not in scroll_slots and diffs[s] >= screen.thr]
    return filled[:count]


def run(cfg: dict, slots: list[int] | None, start: int, target: int, countdown: int,
        use_packet: bool = False, count: int | None = None, reopen: bool = False,
        order: str = "layer") -> None:
    if reopen and not (cfg["reopen"].get("npc") and cfg["reopen"].get("menu")):
        sys.exit("Anvil dongusu icin once:  python upgrade_macro.py calibrate-npc")
    scroll_slots = {int(r["slot"]) for r in cfg["scrolls"]}
    if slots:
        bad = scroll_slots & set(slots)
        if bad:
            sys.exit(f"Scroll slotlari ({sorted(bad)}) basilacak slot listesinde olamaz.")
    if start >= target:
        sys.exit("Baslangic seviyesi hedeften kucuk olmali.")
    warn = grid_warnings(cfg)
    if warn:
        sys.exit("Kalibrasyon hatali: " + " ".join(warn) + "  -> python upgrade_macro.py calibrate")

    screen = Screen(cfg)
    ctl = Control()
    listener = make_watcher(cfg) if use_packet else None

    if reopen:
        print("Karakter anvil'in yaninda olsun (kamera kalibrasyondaki gibi). Oyuna gec.")
    else:
        print("Anvil penceresini ac ve oyuna gec.")
    for i in range(countdown, 0, -1):
        print(f"  {i}...", end="\r")
        time.sleep(1)
    # Girdinin oyuna ulasip ulasmadigini test et. Dongu modunda anvil kapali olabilecegi icin
    # park noktasina tiklanmaz (oyun dunyasina tiklayip karakteri yurutmemek icin).
    try:
        if cfg.get("park"):
            if not reopen:
                press(*cfg["park"])
                time.sleep(0.3)
            x0, y0 = slot_center(cfg, 1)
            gui().moveTo(x0, y0, duration=0.1)
            time.sleep(0.1)
            cx, cy = gui().position()
            if abs(cx - x0) > 3 or abs(cy - y0) > 3:
                raise InputBlocked
    except InputBlocked:
        print(INPUT_BLOCKED_MSG)
        if listener:
            listener.stop()
        return

    if reopen:
        try:
            if not ensure_anvil_open(cfg, ctl, screen):
                print("Anvil acilamadi ya da scroll yok. NPC/menu noktasi veya kamera degismis olabilir "
                      "(python upgrade_macro.py calibrate-npc).")
                if listener:
                    listener.stop()
                return
        except InputBlocked:
            print(INPUT_BLOCKED_MSG)
            return

    if not slots:
        slots = select_slots(cfg, screen, count or INV_SLOTS)
        screen.save_grid(screen.diffs())
        if not slots:
            print(f"Envanterde dolu slot bulunamadi (esik {screen.thr:.1f}). "
                  f"'python upgrade_macro.py check' ile kontrol et.")
            return
        if count and len(slots) < count:
            print(f"Dikkat: {count} item istendi ama {len(slots)} dolu slot bulundu.")
        print(f"Secilen slotlar ({len(slots)}): {', '.join(map(str, slots))}   (esik {screen.thr:.1f})")
        print("Fare secilen slotlarin uzerinden gececek. Dogruysa F8, degilse F12 bas.")
        for s_ in slots:
            gui().moveTo(*slot_center(cfg, s_), duration=0.15)
            time.sleep(0.15)
        screen.park_mouse()
        if not wait_confirm():
            print(f"Iptal edildi. Secimi gormek icin {GRID_PATH.name} dosyasina bak, "
                  "gerekirse --slots ile elle ver.")
            return
    else:
        screen.update_threshold()

    ctl.start()
    mode = "katman katman (her item'a sirayla birer kez)" if order == "layer" else "item item (hedefe kadar)"
    print(f"{len(slots)} slot, +{start} -> +{target}, {mode}"
          f"{', anvil dongusu' if reopen else ''}. F9 duraklat, F12 durdur.")

    stats = {"try": 0, "ok": 0, "burn": 0, "done": 0, "paket": 0, "ekran": 0}
    tries_by_level: dict[int, list[int]] = {}

    class Halt(Exception):
        pass

    def attempt(slot: int, level: int) -> str:
        """Tek deneme. 'ok' | 'burn' doner; durulmasi gerekiyorsa Halt firlatir."""
        ctl.check()
        scroll_slot = scroll_for_level(cfg, level)
        if scroll_slot is None:
            print(f"+{level} icin scroll tanimli degil (config.json > scrolls). Duruyor.")
            raise Halt
        screen.park_mouse()
        if screen.is_empty(scroll_slot):
            if reopen and not anvil_visible(cfg, screen):
                print("Anvil acik gorunmuyor (acilamadi ya da scroll bitti). Duruyor.")
            else:
                print(f"Slot {scroll_slot}'daki scroll bitti. Duruyor.")
            raise Halt

        if listener:
            listener.drain()
        do_upgrade(cfg, ctl, slot, scroll_slot)
        if reopen:
            # Sonucu bekleme: ESC ile kapat, hemen yeniden ac
            close_anvil(cfg, ctl)
            open_anvil(cfg, ctl)
            if not ensure_anvil_open(cfg, ctl, screen, tries=1):
                print("Anvil yeniden acilamadi. NPC/menu noktasi veya kamera degismis olabilir. Duruyor.")
                raise Halt
        result, source, item = resolve_result(cfg, ctl, screen, slot, listener, reopened=reopen)

        if result.startswith("error:"):
            print(f"Slot {slot:2d}: sunucu upgrade'i reddetti ({result[6:]}). Duruyor.")
            log_row(slot, level, "HATA", scroll_slot, source, item)
            raise Halt

        stats["try"] += 1
        stats[source] += 1
        rec = tries_by_level.setdefault(level, [0, 0])
        rec[0] += 1
        tag = f"[{source}]" + (f" item {item}" if item else "")
        if result == "burn":
            stats["burn"] += 1
            log_row(slot, level, "YANDI", scroll_slot, source, item)
            print(f"Slot {slot:2d}: +{level} -> +{level + 1}  YANDI  {tag}")
            return "burn"
        rec[1] += 1
        stats["ok"] += 1
        log_row(slot, level, "BASARILI", scroll_slot, source, item)
        print(f"Slot {slot:2d}: +{level} -> +{level + 1}  basarili  {tag}")
        return "ok"

    # Bos slotlari bastan ele
    screen.park_mouse()
    alive = []
    for slot in slots:
        if screen.is_empty(slot):
            print(f"Slot {slot:2d}: bos, atlaniyor")
        else:
            alive.append(slot)
    levels = {slot: start for slot in alive}

    try:
        if order == "item":
            # Bir item'i hedefe kadar bas, sonra digerine gec
            for slot in alive:
                while levels[slot] < target:
                    if attempt(slot, levels[slot]) == "burn":
                        break
                    levels[slot] += 1
                else:
                    stats["done"] += 1
                    print(f"Slot {slot:2d}: hedef +{target} tamam")
        else:
            # Katman katman: her turda hayattaki her item'a birer kez bas
            rnd = 0
            while alive:
                rnd += 1
                lv = min(levels[s_] for s_ in alive)
                print(f"\n=== Tur {rnd}: {len(alive)} item (+{lv} -> +{lv + 1}) ===")
                survivors = []
                for slot in alive:
                    if attempt(slot, levels[slot]) == "burn":
                        continue
                    levels[slot] += 1
                    if levels[slot] >= target:
                        stats["done"] += 1
                    else:
                        survivors.append(slot)
                alive = survivors
            if target - start > 1 or stats["done"]:
                print(f"\nHedef +{target}'e ulasan: {stats['done']} item")
    except Halt:
        pass
    except StopMacro:
        print("Kullanici durdurdu.")
    except InputBlocked:
        print(INPUT_BLOCKED_MSG)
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
        if listener:
            listener.stop()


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

    while True:
        cfg["inventory"]["first"] = wait_key("1) Envanterin SOL UST slotunun (1. slot) TAM ORTASI")
        cfg["inventory"]["last"] = wait_key("2) Envanterin SAG ALT slotunun (28. slot) TAM ORTASI")
        dx, dy = cell_step(cfg)
        print(f"   slot araligi: {dx:.1f} x {dy:.1f} px")
        warn = grid_warnings(cfg)
        for w_ in warn:
            print("   ! " + w_)
        print("   Fare 1, 7, 22, 28. slotlarin ortasina gidecek; kontrol et.")
        for s_ in (1, 7, 22, 28):
            gui().moveTo(*slot_center(cfg, s_), duration=0.3)
            time.sleep(0.5)
        if warn:
            print("   Tekrar kaydediliyor...\n")
            continue
        print("   Dogru mu? F8 = evet, F12 = tekrar kaydet")
        if wait_confirm():
            break
        print()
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
    Screen(cfg).save_grid()
    print(f"\nKaydedildi: {CONFIG_PATH}")
    print(f"Izgara onizlemesi: {GRID_PATH}  (sari kareler slotlara tam oturmali)")
    print("Simdi test et:  python upgrade_macro.py check --hover")


def calibrate_npc() -> None:
    cfg = load_config()
    ro = cfg["reopen"]
    print("=== Anvil NPC kalibrasyonu ===")
    print("Karakter anvil'in yaninda, anvil penceresi KAPALI olsun. Kamerayi oynatma;")
    print("makro calisirken de kamera ayni durmali. F12 = iptal.\n")
    ro["npc"] = wait_key("1) Fareyi anvil NPC'sinin ustune getir")
    print("   Simdi anvil'e kendin SAG TIKLA, menu acilsin.")
    ro["menu"] = wait_key("2) Menudeki 'Upgrade Item' seceneginin ustune gel")
    ro["esc_count"] = ask("Anvil penceresini kapatmak icin kac kez ESC gerekiyor?", int(ro["esc_count"]))
    ro["enabled"] = True
    save_config(cfg)
    print("Kaydedildi.\n")

    print("Test: menuyu kapat (ESC) ve anvil penceresi kapaliyken F8'e bas; makro anvil'i acacak. Atlamak icin F12.")
    if wait_confirm():
        ctl = Control()
        open_anvil(cfg, ctl)
        print("Anvil penceresi acildi mi? F8 = evet, F12 = hayir")
        if wait_confirm():
            save_anvil_signature(cfg)
            print(f"   'Anvil acik' goruntusu kaydedildi ({ANVIL_SIG_PATH.name}).")
            close_anvil(cfg, ctl)
            print("Tamam. Makro her denemeden sonra anvil'i ESC ile kapatip yeniden acacak.")
        else:
            print("Noktalar veya beklemeler yanlis olabilir; calibrate-npc'yi tekrarla ya da "
                  "config.json > reopen.after_npc / after_menu degerlerini artir.")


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
    for w_ in grid_warnings(cfg):
        print("! " + w_)
    diffs = screen.update_threshold()
    thr = screen.thr
    print(f"\nSlot farklari (otomatik esik {thr:.1f}; '.' = bos, '#' = dolu):\n")
    for r in range(INV_ROWS):
        row = []
        for c in range(INV_COLS):
            s = r * INV_COLS + c + 1
            d = diffs[s]
            row.append(f"{s:2d}:{d:5.1f}{'.' if d < thr else '#'}")
        print("  ".join(row))
    path = screen.save_grid(diffs)
    print(f"\nGorsel kontrol: {path}")
    print("  Sari kare = slot, yesil = bos, kirmizi = dolu. Sari kareler slotlara oturmuyorsa calibrate'i tekrarla.")


def apply_interface(cfg: dict, interface: str | None) -> None:
    """-i ile verilen arayuzu kullan ve config.json varsa kaydet."""
    if not interface:
        return
    cfg["packet"]["interface"] = interface
    if CONFIG_PATH.exists():
        save_config(cfg)
        print(f"Arayuz {interface} config.json'a kaydedildi.")


def show_interfaces() -> None:
    from packet_watch import list_interfaces

    cfg = load_config() if CONFIG_PATH.exists() else json.loads(json.dumps(DEFAULT_CONFIG))
    lines = list_interfaces(cfg["packet"].get("tshark"))
    if not lines:
        sys.exit("TShark bulunamadi veya arayuz listesi alinamadi (yonetici olarak dene).")
    print("TShark ag arayuzleri (oyunun internete ciktigi karti sec: genelde Ethernet veya Wi-Fi):\n")
    for ln in lines:
        print("  " + ln)
    print(f"\nSu an secili: {cfg['packet']['interface']}.  Degistirmek icin:  "
          "python upgrade_macro.py listen -i <numara>")


def diagnose(st: dict, has_key: bool) -> str:
    if st["tcp"] == 0:
        return ("Bu arayuzde oyun trafigi YOK -> yanlis arayuz olabilir "
                "('python upgrade_macro.py interfaces' ile bak, -i ile degistir).")
    if st["frames"] == 0:
        return "TCP var ama KO paketi ayiklanamadi (port araligi/oyun surumu farkli olabilir)."
    if st["no_key"] and not st["session"]:
        return ("Paketler sifreli ve anahtar yok -> listen acikken oyunda karakter secimine cikip "
                "tekrar gir (veya oyuna yeniden baglan).")
    if st["upgrade"] == 0:
        return "Paketler cozuluyor. Elle upgrade yap; sonuc gelmezse --debug ile opcode'a bak."
    return "Calisiyor."


def listen(debug: bool, interface: str | None) -> None:
    """Upgrade sonuc paketlerini ekrana basar (oyunda elle upgrade yaparak test icin)."""
    cfg = load_config() if CONFIG_PATH.exists() else json.loads(json.dumps(DEFAULT_CONFIG))
    apply_interface(cfg, interface)
    w = make_watcher(cfg, debug)
    if debug:
        from packet_watch import DEBUG_LOG
        print(f"Debug acik: paket ozetleri -> {DEBUG_LOG}")
    print("Oyunda elle bir upgrade yap. Her 5 saniyede durum basilir. Cikis: Ctrl+C\n")
    last_line = ""
    try:
        while True:
            ev = w.wait(5)
            if ev:
                print(f"{datetime.now():%H:%M:%S}  UPGRADE sonuc={ev['result']:<7} kod={ev['code']} "
                      f"item={ev['item_id']} pos={ev['pos']} {ev['error']}")
                continue
            if not w.alive:
                print("TShark kapandi.")
                for line in w.stderr_tail:
                    print("  tshark: " + line)
                return
            st = w.stats
            line = (f"[durum] tcp={st['tcp']} ko_paket={st['frames']} cozulen={st['plain'] + st['static'] + st['session']} "
                    f"anahtarsiz={st['no_key']} anahtar={'VAR' if w.has_key else 'YOK'} upgrade={st['upgrade']}")
            if line != last_line:
                print(f"{datetime.now():%H:%M:%S}  {line}\n           -> {diagnose(st, w.has_key)}")
                last_line = line
    except KeyboardInterrupt:
        pass
    finally:
        w.stop()


def hizli(count: int | None, slots_text: str | None) -> None:
    from fast_mode import FastRunner

    cfg = load_config()
    ro = cfg["reopen"]
    if not (ro.get("npc") and ro.get("menu")):
        sys.exit("Once anvil NPC'sini kalibre et:  python upgrade_macro.py calibrate-npc")
    warn = grid_warnings(cfg)
    if warn:
        sys.exit("Kalibrasyon hatali: " + " ".join(warn))
    scroll_slots = {int(r["slot"]) for r in cfg["scrolls"]}
    if slots_text:
        slots = [s_ for s_ in parse_slots(slots_text) if s_ not in scroll_slots]
    else:
        if count is None:
            count = ask("Kac item basilacak? (1. slottan itibaren sirali)", 8)
        slots = [s_ for s_ in range(1, INV_SLOTS + 1) if s_ not in scroll_slots][:count]
    if not slots:
        sys.exit("Basilacak slot yok.")
    FastRunner(cfg, slots, slot_center, save_config).loop()


def main() -> None:
    set_dpi_aware()
    p = argparse.ArgumentParser(description="Knight Online upgrade makrosu")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("calibrate", help="koordinatlari kaydet")
    c = sub.add_parser("check", help="bos/dolu slot testi")
    c.add_argument("--hover", action="store_true", help="fareyi kalibre noktalarin uzerinden gecir")
    r = sub.add_parser("run", help="upgrade baslat")
    r.add_argument("--count", type=int, help="kac item basilacak (envanter sirayla gezilir)")
    r.add_argument("--slots", help="slotlari elle ver, ornek: 1-20 veya 1-5,8 (--count yerine)")
    r.add_argument("--start", type=int, help="item'larin su anki seviyesi")
    r.add_argument("--target", type=int, help="hedef seviye, ornek 7")
    r.add_argument("--countdown", type=int, default=5, help="baslamadan once bekleme (sn)")
    r.add_argument("--order", choices=["layer", "item"], default="layer",
                   help="layer: her turda tum item'lara birer kez bas (varsayilan); "
                        "item: bir item'i hedefe kadar bas, sonra digerine gec")
    r.add_argument("--packet", action="store_true",
                   help="sonucu ag paketinden dogrula (TShark gerekir)")
    r.add_argument("-i", "--interface", help="TShark ag arayuzu numarasi (config'e kaydedilir)")
    r.add_argument("--no-reopen", action="store_true",
                   help="anvil dongusunu kapat (ESC + yeniden acma yapma)")
    sub.add_parser("calibrate-npc", help="anvil NPC'si ve 'Upgrade Item' noktasini kaydet")
    hz = sub.add_parser("hizli", help="en hizli mod: ekran goruntusu/ag yok, F8 ile her item'a birer kez")
    hz.add_argument("--count", type=int, help="kac item (1. slottan itibaren, scroll slotu atlanir)")
    hz.add_argument("--slots", help="slotlari elle ver, ornek: 1-12 veya 1-5,9")
    ls = sub.add_parser("listen", help="upgrade sonuc paketlerini ve paket durumunu goster")
    ls.add_argument("--debug", action="store_true", help="tum paket ozetlerini upgrade_debug.log'a yaz")
    ls.add_argument("-i", "--interface", help="TShark ag arayuzu numarasi (config'e kaydedilir)")
    sub.add_parser("interfaces", help="TShark ag arayuzlerini listele")
    a = p.parse_args()

    if a.cmd in ("calibrate", "calibrate-npc", "check", "run", "listen", "hizli"):
        ensure_admin()

    if a.cmd == "calibrate":
        calibrate()
    elif a.cmd == "calibrate-npc":
        calibrate_npc()
    elif a.cmd == "check":
        check(a.hover)
    elif a.cmd == "listen":
        listen(a.debug, a.interface)
    elif a.cmd == "interfaces":
        show_interfaces()
    elif a.cmd == "hizli":
        hizli(a.count, a.slots)
    else:
        cfg = load_config()
        apply_interface(cfg, a.interface)
        slots = parse_slots(a.slots) if a.slots else None
        count, start, target, packet = a.count, a.start, a.target, a.packet
        interactive = not slots and count is None
        if interactive:
            count = ask("Kac item basilacak?", 8)
        if start is None:
            start = ask("Item'larin su anki seviyesi (+)?", 0) if interactive or target is None else 0
        if target is None:
            target = ask("Hedef seviye (+)? (baslangic+1 = her item'a bir kez bas)", start + 1)
        if interactive and not packet:
            packet = ask("Sonuc paketle dogrulansin mi? (e/h)", "e").lower().startswith("e")
        reopen = bool(cfg["reopen"].get("enabled")) and not a.no_reopen
        run(cfg, slots, start, target, a.countdown, packet, count, reopen, a.order)


if __name__ == "__main__":
    main()
