"""
Hizli mod: ekran goruntusu yok, ag dinleme yok, sonuc kontrolu yok.

Kalibre edilmis noktalara en yuksek hizda tiklar. Her tur (F8) secili her item'a birer kez basar:
    anvil NPC'sine sag tik -> 'Upgrade Item' -> item -> scroll -> Confirm (-> OK) -> ESC

Tur anvil KAPALIYKEN baslar ve kapali biter.

Kisayollar (config.json > hizli_tuslar ile degistirilebilir; Windows'ta oyuna iletilmez):
    F8  : bir tur bas
    F9  : turu yarida kes
    F6  : yavaslat (+%25)    F7 : hizlandir (-%20)
    F12 : cik

Kamera donmesini onlemek icin: imlec gittikten sonra en az ~2 kare beklenip tiklanir,
birakildiktan sonra da en az 1 kare beklenir (FLOORS). Hiz carpani bunlarin altina inemez.
"""

from __future__ import annotations

import queue
import sys
import time

# Varsayilan beklemeler (sn). 'scale' hepsiyle carpilir; F6/F7 bunu degistirir.
DEFAULTS = {
    "settle": 0.05,        # imlec yerine gittikten sonra tiklamadan once
    "hold": 0.04,          # tusu basili tutma
    "release": 0.04,       # biraktiktan sonra imleci baska yere goturmeden once
    "after_npc": 0.25,     # NPC'ye sag tikladiktan sonra (menu acilsin)
    "after_menu": 0.35,    # 'Upgrade Item' sonrasi (anvil penceresi acilsin)
    "after_item": 0.03,
    "after_scroll": 0.03,
    "after_confirm": 0.05,
    "after_ok": 0.03,
    "after_esc": 0.05,
    "scale": 1.0,
}

# Bu degerlerin altina hic inilmez (oyun bir karede imlec hareketi + basili tus gorurse kamerayi dondurur)
FLOORS = {"settle": 0.04, "hold": 0.03, "release": 0.03}

DEFAULT_KEYS = {"run": "f8", "stop": "f9", "slower": "f6", "faster": "f7", "quit": "f12"}

IS_WIN = sys.platform == "win32"

_VK = {f"f{i}": 0x6F + i for i in range(1, 13)}
_VK.update({"pause": 0x13, "scroll_lock": 0x91, "insert": 0x2D, "delete": 0x2E, "home": 0x24,
            "end": 0x23, "page_up": 0x21, "page_down": 0x22})


def start_hotkeys(actions: dict, suppress: bool = True):
    """
    actions: {"f8": fonksiyon, ...}. Windows'ta bu tuslar yakalanir ve OYUNA ILETILMEZ
    (ornek: F9 oyunda kamerayi degistirmesin). Dinleyiciyi dondurur.
    """
    from pynput import keyboard

    actions = {k.lower(): v for k, v in actions.items()}
    if IS_WIN and suppress:
        vk_map = {_VK[name]: fn for name, fn in actions.items() if name in _VK}
        holder = {}

        def win32_event_filter(msg, data):
            fn = vk_map.get(data.vkCode)
            if fn is None or (data.flags & 0x10):  # bizim tusumuz degil / yapay (injected) tus
                return True
            if msg in (0x0100, 0x0104):  # WM_KEYDOWN / WM_SYSKEYDOWN
                fn()
            holder["l"].suppress_event()

        listener = keyboard.Listener(win32_event_filter=win32_event_filter)
        holder["l"] = listener
    else:
        def on_press(key):
            name = getattr(key, "name", None)
            if name in actions:
                actions[name]()

        listener = keyboard.Listener(on_press=on_press)
    listener.daemon = True
    listener.start()
    return listener


def wait_for_keys(names: list[str]) -> str:
    """Verilen tuslardan biri basilana kadar bekler (oyuna iletmeden); basilanin adini dondurur."""
    q: queue.Queue = queue.Queue()
    listener = start_hotkeys({n: (lambda n=n: q.put(n)) for n in names})
    try:
        return q.get()
    finally:
        listener.stop()


class Abort(Exception):
    pass


# --------------------------------------------------------------------------- #
# Dogrudan Windows girdisi (pyautogui'den cok daha az gecikme)
# --------------------------------------------------------------------------- #
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.windll.user32

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    def _send_mouse(flags: int) -> None:
        inp = _INPUT(type=0, u=_U(mi=_MOUSEINPUT(dwFlags=flags)))
        _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _send_key(scan: int, up: bool) -> None:
        flags = 0x0008 | (0x0002 if up else 0)  # SCANCODE (+ KEYUP)
        inp = _INPUT(type=1, u=_U(ki=_KEYBDINPUT(wScan=scan, dwFlags=flags)))
        _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))

    def _move(x: int, y: int) -> None:
        _user32.SetCursorPos(int(x), int(y))

    def _pos() -> tuple[int, int]:
        pt = wintypes.POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    _BTN = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}

    def _down(button: str) -> None:
        _send_mouse(_BTN[button][0])

    def _up(button: str) -> None:
        _send_mouse(_BTN[button][1])

    def _esc_down() -> None:
        _send_key(0x01, False)

    def _esc_up() -> None:
        _send_key(0x01, True)

    def _precise_timer(on: bool) -> None:
        try:
            (ctypes.windll.winmm.timeBeginPeriod if on else ctypes.windll.winmm.timeEndPeriod)(1)
        except Exception:
            pass
else:  # test / diger platformlar
    def _gui():
        import pyautogui
        pyautogui.PAUSE = 0
        pyautogui.FAILSAFE = False
        return pyautogui

    def _move(x, y): _gui().moveTo(x, y)
    def _pos(): return tuple(_gui().position())
    def _down(button): _gui().mouseDown(button=button)
    def _up(button): _gui().mouseUp(button=button)
    def _esc_down(): _gui().press("esc")
    def _esc_up(): pass
    def _precise_timer(on): pass


# --------------------------------------------------------------------------- #
# Calistirici
# --------------------------------------------------------------------------- #
class FastRunner:
    def __init__(self, cfg: dict, slots: list[int], slot_center, save_cfg, watch: bool = False):
        self.cfg = cfg
        self.slots = slots
        self.slot_center = slot_center
        self.save_cfg = save_cfg
        self.t = dict(DEFAULTS)
        self.t.update(cfg.get("hizli") or {})
        for k, v in FLOORS.items():  # eski kayitli cok kisa degerleri yukselt
            self.t[k] = max(self.t[k], v)
        self.keys = dict(DEFAULT_KEYS)
        self.keys.update(cfg.get("hizli_tuslar") or {})
        self.watch = watch
        self.events: queue.Queue = queue.Queue()
        self.abort = False
        self.scroll_slot = int(cfg["scrolls"][0]["slot"])

    # ---- zamanlama ------------------------------------------------------- #
    def wait(self, key: str) -> None:
        sec = max(self.t[key] * self.t["scale"], FLOORS.get(key, 0.0))
        end = time.perf_counter() + sec
        while True:
            if self.abort:
                raise Abort
            left = end - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(left, 0.005))

    # ---- girdi ----------------------------------------------------------- #
    def step(self, text: str) -> None:
        """--izle modunda adimi yazar ve adimlar arasinda bekler."""
        if self.watch:
            print("    " + text)
            end = time.perf_counter() + 1.0
            while time.perf_counter() < end:
                if self.abort:
                    raise Abort
                time.sleep(0.02)

    def click(self, x: int, y: int, button: str = "left") -> None:
        if self.abort:
            raise Abort
        _move(x, y)
        self.wait("settle")
        _down(button)
        self.wait("hold")
        _up(button)
        self.wait("release")

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        _move(x1, y1)
        self.wait("settle")
        _down("left")
        self.wait("hold")
        _move(x2, y2)
        self.wait("settle")
        _up("left")
        self.wait("release")

    def esc(self) -> None:
        _esc_down()
        self.wait("hold")
        _esc_up()
        self.wait("release")

    def place(self, slot: int, anvil_key: str) -> None:
        what = "Scroll" if anvil_key == "anvil_scroll" else "Item"
        how = "surukle" if self.cfg["place_method"] == "drag" else "sag tik"
        self.step(f"{what}: slot {slot} ({how})")
        x, y = self.slot_center(self.cfg, slot)
        if self.cfg["place_method"] == "drag":
            self.drag(x, y, *self.cfg[anvil_key])
        else:
            self.click(x, y, "right")

    # ---- tek item -------------------------------------------------------- #
    def one(self, slot: int) -> None:
        ro = self.cfg["reopen"]
        btn = self.cfg["buttons"]
        self.step(f"Anvil NPC'sine sag tik {tuple(ro['npc'])}")
        self.click(*ro["npc"], "right")
        self.wait("after_npc")
        self.step(f"'Upgrade Item' {tuple(ro['menu'])}")
        self.click(*ro["menu"])
        self.wait("after_menu")
        self.place(slot, "anvil_item")
        self.wait("after_item")
        self.place(self.scroll_slot, "anvil_scroll")
        self.wait("after_scroll")
        self.step(f"Confirm {tuple(btn['confirm'])}")
        self.click(*btn["confirm"])
        self.wait("after_confirm")
        if btn.get("ok"):
            self.step(f"OK {tuple(btn['ok'])}")
            self.click(*btn["ok"])
            self.wait("after_ok")
        for _ in range(int(ro.get("esc_count", 1))):
            self.step("ESC (anvil kapat)")
            self.esc()
            self.wait("after_esc")

    def one_pass(self) -> None:
        self.abort = False
        t0 = time.perf_counter()
        done = 0
        try:
            for slot in self.slots:
                if self.watch:
                    print(f"  -- item {done + 1}/{len(self.slots)} (slot {slot})")
                self.one(slot)
                done += 1
        except Abort:
            print(f"  Tur kesildi ({done}/{len(self.slots)} item).")
            return
        dt = time.perf_counter() - t0
        print(f"  Tur bitti: {done} item, {dt:.1f} sn ({dt / max(done, 1):.2f} sn/item). "
              "Yeni tur icin F8.")

    # ---- kisayollar ------------------------------------------------------ #
    def start_hotkeys(self) -> None:
        def stop():
            self.abort = True

        def quit_():
            self.abort = True
            self.events.put("quit")

        k = self.keys
        start_hotkeys({
            k["run"]: lambda: self.events.put("run"),
            k["stop"]: stop,
            k["slower"]: lambda: self.events.put("slower"),
            k["faster"]: lambda: self.events.put("faster"),
            k["quit"]: quit_,
        })

    def set_scale(self, factor: float) -> None:
        self.t["scale"] = round(min(5.0, max(0.2, self.t["scale"] * factor)), 3)
        eff = {k: max(self.t[k] * self.t["scale"], FLOORS.get(k, 0)) for k in DEFAULTS if k != "scale"}
        clicks = 5 + (1 if self.cfg["buttons"].get("ok") else 0) + int(self.cfg["reopen"].get("esc_count", 1))
        per_item = (sum(v for k, v in eff.items() if k.startswith("after_"))
                    + clicks * (eff["settle"] + eff["hold"] + eff["release"]))
        print(f"  Hiz carpani: {self.t['scale']:.2f}  (beklemeler ~{per_item:.2f} sn/item)")
        self.cfg["hizli"] = self.t
        self.save_cfg(self.cfg)

    def loop(self) -> None:
        # Girdinin oyuna ulastigini kontrol et (ekran goruntusu degil, sadece imlec konumu)
        x, y = self.slot_center(self.cfg, self.slots[0])
        _move(x, y)
        time.sleep(0.05)
        cx, cy = _pos()
        if abs(cx - x) > 3 or abs(cy - y) > 3:
            print("Fare girdisi oyuna ulasmiyor. Komut istemini yonetici olarak ac.")
            return

        self.start_hotkeys()
        _precise_timer(True)
        print(f"Slotlar ({len(self.slots)}): {', '.join(map(str, self.slots))}   scroll: {self.scroll_slot}")
        print("Anvil KAPALI olsun, oyuna gec." + ("  [IZLE modu: adimlar yazilir, 1 sn arayla]" if self.watch else ""))
        k = {n: v.upper() for n, v in self.keys.items()}
        print(f"{k['run']} = bir tur bas | {k['stop']} = turu kes | {k['slower']} yavas / {k['faster']} hizli | "
              f"{k['quit']} = cik   (bu tuslar oyuna iletilmez)")
        try:
            while True:
                ev = self.events.get()
                if ev == "quit":
                    break
                if ev == "slower":
                    self.set_scale(1.25)
                elif ev == "faster":
                    self.set_scale(0.8)
                elif ev == "run":
                    print("Tur basladi...")
                    self.one_pass()
                    # Tur sirasinda basilan fazladan F8'leri at (istemeden ikinci tur baslamasin)
                    keep = []
                    while not self.events.empty():
                        nxt = self.events.get_nowait()
                        if nxt != "run":
                            keep.append(nxt)
                    for nxt in keep:
                        self.events.put(nxt)
        finally:
            _precise_timer(False)
            print("Cikildi.")
