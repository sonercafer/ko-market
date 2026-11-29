"""
KO Upgrade - motor.

Ağ dinlemez, ekran goruntusu almaz, oyunla hicbir sekilde veri alisverisi yapmaz.
Sadece ayarlardaki ekran noktalarina sirayla fare tiklamasi ve ESC tuşu gonderir.

Bir tur = secili her item'a birer kez:
    anvil NPC'sine sağ tık -> 'Upgrade Item' -> item -> scroll -> Confirm (-> OK) -> ESC
"""

from __future__ import annotations

import copy
import sys
import threading
import time
from typing import Callable

INV_COLS, INV_ROWS = 7, 4
INV_SLOTS = INV_COLS * INV_ROWS

POINTS = [
    # anahtar, etiket, zorunlu mu
    ("inv_first", "Envanter 1. slot (sol üst) ortası", True),
    ("inv_last", "Envanter 28. slot (sağ alt) ortası", True),
    ("npc", "Anvil NPC'si (sağ tıklanır)", True),
    ("menu", "NPC menüsü: 'Upgrade Item'", True),
    ("confirm", "Anvil: Confirm / Upgrade butonu", True),
    ("ok", "Onay penceresi: OK (yoksa boş bırak)", False),
    ("anvil_item", "Anvil item yuvası (sadece sürükle modunda)", False),
    ("anvil_scroll", "Anvil scroll yuvası (sadece sürükle modunda)", False),
]

TIMINGS = [
    # anahtar, etiket, varsayilan ms
    ("settle", "İmleç gittikten sonra tıklamadan önce", 50),
    ("hold", "Tuşu basılı tutma", 40),
    ("release", "Bıraktıktan sonra", 40),
    ("after_npc", "NPC sağ tık sonrası (menü açılsın)", 250),
    ("after_menu", "'Upgrade Item' sonrası (anvil açılsın)", 350),
    ("after_item", "Item yerleştirdikten sonra", 30),
    ("after_scroll", "Scroll yerleştirdikten sonra", 30),
    ("after_confirm", "Confirm sonrası", 50),
    ("after_ok", "OK sonrası", 30),
    ("after_esc", "ESC sonrası", 50),
]

# Kamera donmesini onlemek icin bu degerlerin altina inilmez (ms)
FLOORS_MS = {"settle": 40, "hold": 30, "release": 30}

HOTKEY_CHOICES = [f"f{i}" for i in range(1, 13)] + [
    "pause", "scroll_lock", "insert", "delete", "home", "end", "page_up", "page_down"]

DEFAULT_SETTINGS = {
    "points": {k: None for k, _, _ in POINTS},
    "scroll_slot": 28,
    "item_count": 8,
    "slots_text": "",              # bos degilse item_count yerine kullanilir (ornek "1-10,15")
    "place_method": "right_click",  # veya "drag"
    "esc_count": 1,
    "passes": 1,                   # her baslat komutunda kac tur
    "watch": False,                # izle: her adimi yaz, adimlar arasi 1 sn
    "scale": 1.0,                  # tum beklemelerin carpani
    "timing_ms": {k: v for k, _, v in TIMINGS},
    "keys": {"run": "f8", "stop": "f9", "slower": "f6", "faster": "f7", "capture": "f8"},
}


def merged_settings(data: dict | None) -> dict:
    s = copy.deepcopy(DEFAULT_SETTINGS)
    for k, v in (data or {}).items():
        if isinstance(v, dict) and isinstance(s.get(k), dict):
            s[k].update(v)
        elif k in s:
            s[k] = v
    return s


def parse_slots(text: str) -> list[int]:
    out: list[int] = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
            out.extend(range(min(a, b), max(a, b) + 1))
        else:
            out.append(int(part))
    for s in out:
        if not 1 <= s <= INV_SLOTS:
            raise ValueError(f"Slot {s} geçersiz (1-{INV_SLOTS})")
    return list(dict.fromkeys(out))


def slot_center(points: dict, slot: int) -> tuple[int, int]:
    (x1, y1), (x2, y2) = points["inv_first"], points["inv_last"]
    dx, dy = (x2 - x1) / (INV_COLS - 1), (y2 - y1) / (INV_ROWS - 1)
    r, c = divmod(slot - 1, INV_COLS)
    return round(x1 + c * dx), round(y1 + r * dy)


def slot_list(s: dict) -> list[int]:
    scroll = int(s["scroll_slot"])
    if s.get("slots_text", "").strip():
        slots = parse_slots(s["slots_text"])
    else:
        slots = list(range(1, INV_SLOTS + 1))
        slots = [x for x in slots if x != scroll][:int(s["item_count"])]
    return [x for x in slots if x != scroll]


def validate(s: dict) -> list[str]:
    errs = []
    p = s["points"]
    for key, label, required in POINTS:
        if required and not p.get(key):
            errs.append(f"Nokta eksik: {label}")
    if s["place_method"] == "drag":
        for key in ("anvil_item", "anvil_scroll"):
            if not p.get(key):
                errs.append(f"Sürükle modu için nokta eksik: {dict((k, l) for k, l, _ in POINTS)[key]}")
    if p.get("inv_first") and p.get("inv_last"):
        dx = (p["inv_last"][0] - p["inv_first"][0]) / (INV_COLS - 1)
        dy = (p["inv_last"][1] - p["inv_first"][1]) / (INV_ROWS - 1)
        if dx <= 0 or dy <= 0:
            errs.append("Envanter: 1. slot sol üstte, 28. slot sağ altta olmalı.")
        elif abs(dx - dy) / max(dx, dy) > 0.25:
            errs.append(f"Envanter slotlari kare olmalı ama aralık {dx:.0f}x{dy:.0f} px (nokta kaymış).")
    try:
        if not slot_list(s):
            errs.append("Basılacak slot yok.")
    except ValueError as e:
        errs.append(str(e))
    if not 1 <= int(s["scroll_slot"]) <= INV_SLOTS:
        errs.append("Scroll slotu 1-28 arasında olmalı.")
    return errs


# --------------------------------------------------------------------------- #
# Girdi (Windows: dogrudan SendInput)
# --------------------------------------------------------------------------- #
class WinInput:
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct, self.wt = ctypes, wintypes
        self.user32 = ctypes.windll.user32

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", U)]

        self.KEYBDINPUT, self.MOUSEINPUT, self.U, self.INPUT = KEYBDINPUT, MOUSEINPUT, U, INPUT

    def _send(self, inp) -> None:
        self.user32.SendInput(1, self.ct.byref(inp), self.ct.sizeof(self.INPUT))

    def move(self, x: int, y: int) -> None:
        self.user32.SetCursorPos(int(x), int(y))

    def pos(self) -> tuple[int, int]:
        pt = self.wt.POINT()
        self.user32.GetCursorPos(self.ct.byref(pt))
        return pt.x, pt.y

    def button(self, button: str, down: bool) -> None:
        flags = {("left", True): 0x02, ("left", False): 0x04,
                 ("right", True): 0x08, ("right", False): 0x10}[(button, down)]
        self._send(self.INPUT(type=0, u=self.U(mi=self.MOUSEINPUT(dwFlags=flags))))

    def esc(self, down: bool) -> None:
        flags = 0x0008 | (0 if down else 0x0002)  # SCANCODE (+KEYUP)
        self._send(self.INPUT(type=1, u=self.U(ki=self.KEYBDINPUT(wScan=0x01, dwFlags=flags))))

    def precise_timer(self, on: bool) -> None:
        try:
            winmm = self.ct.windll.winmm
            (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)
        except Exception:
            pass


def default_input():
    if sys.platform == "win32":
        return WinInput()
    raise RuntimeError("Bu uygulama Windows icindir.")


# --------------------------------------------------------------------------- #
# Calistirici
# --------------------------------------------------------------------------- #
class Aborted(Exception):
    pass


class Runner:
    """Ayarlarin bir kopyasiyla çalışır; durdurmak için stop() (her thread'den cagrilabilir)."""

    def __init__(self, settings: dict, inp, log: Callable[[str], None],
                 progress: Callable[[str], None] | None = None):
        self.s = copy.deepcopy(settings)
        self.inp = inp
        self.log = log
        self.progress = progress or (lambda _t: None)
        self._abort = threading.Event()
        self.scale = float(self.s["scale"])

    def stop(self) -> None:
        self._abort.set()

    def set_scale(self, scale: float) -> None:
        self.scale = scale  # calisirken de etkili olur

    # ---- zamanlama ------------------------------------------------------- #
    def ms(self, key: str) -> float:
        v = float(self.s["timing_ms"][key]) * self.scale
        return max(v, FLOORS_MS.get(key, 0)) / 1000.0

    def wait(self, sec: float) -> None:
        end = time.perf_counter() + sec
        while True:
            if self._abort.is_set():
                raise Aborted
            left = end - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(left, 0.005))

    def w(self, key: str) -> None:
        self.wait(self.ms(key))

    def step(self, text: str) -> None:
        if self.s["watch"]:
            self.log("    " + text)
            self.wait(1.0)

    # ---- girdi ----------------------------------------------------------- #
    def click(self, pt, button: str = "left") -> None:
        if self._abort.is_set():
            raise Aborted
        self.inp.move(*pt)
        self.w("settle")
        self.inp.button(button, True)
        self.w("hold")
        self.inp.button(button, False)
        self.w("release")

    def drag(self, a, b) -> None:
        self.inp.move(*a)
        self.w("settle")
        self.inp.button("left", True)
        self.w("hold")
        self.inp.move(*b)
        self.w("settle")
        self.inp.button("left", False)
        self.w("release")

    def esc(self) -> None:
        self.inp.esc(True)
        self.w("hold")
        self.inp.esc(False)
        self.w("release")

    def place(self, slot: int, anvil_key: str) -> None:
        p = self.s["points"]
        what = "Scroll" if anvil_key == "anvil_scroll" else "Item"
        drag = self.s["place_method"] == "drag"
        self.step(f"{what}: slot {slot} ({'sürükle' if drag else 'sağ tık'})")
        pt = slot_center(p, slot)
        if drag:
            self.drag(pt, p[anvil_key])
        else:
            self.click(pt, "right")

    # ---- akis ------------------------------------------------------------ #
    def one(self, slot: int) -> None:
        p = self.s["points"]
        self.step(f"Anvil NPC'sine sağ tık {tuple(p['npc'])}")
        self.click(p["npc"], "right")
        self.w("after_npc")
        self.step(f"'Upgrade Item' {tuple(p['menu'])}")
        self.click(p["menu"])
        self.w("after_menu")
        self.place(slot, "anvil_item")
        self.w("after_item")
        self.place(int(self.s["scroll_slot"]), "anvil_scroll")
        self.w("after_scroll")
        self.step(f"Confirm {tuple(p['confirm'])}")
        self.click(p["confirm"])
        self.w("after_confirm")
        if p.get("ok"):
            self.step(f"OK {tuple(p['ok'])}")
            self.click(p["ok"])
            self.w("after_ok")
        for _ in range(int(self.s["esc_count"])):
            self.step("ESC (anvil kapat)")
            self.esc()
            self.w("after_esc")

    def input_reaches_game(self) -> bool:
        x, y = slot_center(self.s["points"], 1)
        self.inp.move(x, y)
        time.sleep(0.03)
        cx, cy = self.inp.pos()
        return abs(cx - x) <= 3 and abs(cy - y) <= 3

    def run(self) -> None:
        slots = slot_list(self.s)
        passes = max(1, int(self.s["passes"]))
        if not self.input_reaches_game():
            self.log("! Fare girdisi oyuna ulaşmıyor. Uygulamayı yönetici olarak çalıştır.")
            return
        self.inp.precise_timer(True)
        t0 = time.perf_counter()
        done = 0
        try:
            for n in range(1, passes + 1):
                self.log(f"Tur {n}/{passes} başladı ({len(slots)} item)")
                for i, slot in enumerate(slots, 1):
                    self.progress(f"Tur {n}/{passes} - item {i}/{len(slots)} (slot {slot})")
                    if self.s["watch"]:
                        self.log(f"  -- item {i}/{len(slots)} (slot {slot})")
                    self.one(slot)
                    done += 1
            dt = time.perf_counter() - t0
            self.log(f"Bitti: {done} işlem, {dt:.1f} sn ({dt / max(done, 1):.2f} sn/item)")
        except Aborted:
            self.log(f"Durduruldu ({done} işlem yapıldı).")
        finally:
            self.inp.precise_timer(False)
            self.progress("Hazır")

    def estimate_per_item(self) -> float:
        clicks = 5 + (1 if self.s["points"].get("ok") else 0) + int(self.s["esc_count"])
        click = self.ms("settle") + self.ms("hold") + self.ms("release")
        waits = sum(self.ms(k) for k, _, _ in TIMINGS if k.startswith("after_"))
        return waits + clicks * click
