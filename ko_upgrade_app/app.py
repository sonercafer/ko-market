"""
KO Upgrade - Knight Online anvil upgrade yardimcisi (arayuzlu).

Ağ dinlemez, ekran goruntusu almaz, oyun dosyalarina/bellegine dokunmaz.
Sadece ayarladigin ekran noktalarina sirayla tiklar.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import engine
from engine import HOTKEY_CHOICES, POINTS, TIMINGS, FLOORS_MS
from hotkeys import Hotkeys

APP_NAME = "KO Upgrade"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "ko_upgrade_config.json"
OLD_CONFIG = APP_DIR.parent / "upgrade_macro" / "config.json"


# --------------------------------------------------------------------------- #
# Windows yardimcilari
# --------------------------------------------------------------------------- #
def set_dpi_aware() -> None:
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


def is_admin() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return True


def relaunch_as_admin() -> bool:
    import ctypes
    import subprocess
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, subprocess.list2cmdline(sys.argv[1:])
    else:
        exe, params = sys.executable, subprocess.list2cmdline([str(Path(__file__).resolve())] + sys.argv[1:])
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(APP_DIR), 1) > 32


# --------------------------------------------------------------------------- #
# Ayar dosyasi
# --------------------------------------------------------------------------- #
def import_old_config() -> dict | None:
    """upgrade_macro/config.json'daki eski kalibrasyonu yeni bicime cevirir."""
    try:
        old = json.loads(OLD_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    inv, btn, ro = old.get("inventory", {}), old.get("buttons", {}), old.get("reopen", {})
    data = {
        "points": {"inv_first": inv.get("first"), "inv_last": inv.get("last"),
                   "confirm": btn.get("confirm"), "ok": btn.get("ok"),
                   "npc": ro.get("npc"), "menu": ro.get("menu"),
                   "anvil_item": old.get("anvil_item"), "anvil_scroll": old.get("anvil_scroll")},
        "place_method": old.get("place_method", "right_click"),
        "esc_count": ro.get("esc_count", 1),
    }
    if old.get("scrolls"):
        data["scroll_slot"] = int(old["scrolls"][0]["slot"])
    return data


def load_settings() -> tuple[dict, str]:
    if CONFIG_PATH.exists():
        try:
            return engine.merged_settings(json.loads(CONFIG_PATH.read_text(encoding="utf-8"))), ""
        except (OSError, ValueError) as e:
            return engine.merged_settings(None), f"Ayar dosyası okunamadı ({e}); varsayılanlar kullanılıyor."
    old = import_old_config()
    if old:
        return engine.merged_settings(old), "Eski kalibrasyon (upgrade_macro/config.json) içeri aktarıldı."
    return engine.merged_settings(None), ""


def save_settings(s: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Arayuz
# --------------------------------------------------------------------------- #
class App:
    def __init__(self, root: tk.Tk, inp=None):
        self.root = root
        self.inp = inp or engine.default_input()
        self.s, note = load_settings()
        self.events: queue.Queue = queue.Queue()
        self.runner: engine.Runner | None = None
        self.capturing: str | None = None

        root.title(APP_NAME)
        root.minsize(760, 600)
        self._build()
        self.hotkeys = Hotkeys(lambda name: self.events.put(("key", name)))
        self._apply_keys()
        self.hotkeys.start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(30, self._poll)
        if note:
            self.log(note)
        if not is_admin():
            self.log("! Yönetici olarak çalışmıyor: tıklamalar oyuna ulaşmayabilir.")
        self._refresh_estimate()

    # ------------------------------------------------------------------ #
    # Kurulum
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self._build_run(ttk.Frame(nb, padding=10), nb)
        self._build_points(ttk.Frame(nb, padding=10), nb)
        self._build_timing(ttk.Frame(nb, padding=10), nb)
        self._build_keys(ttk.Frame(nb, padding=10), nb)

    def _build_run(self, f: ttk.Frame, nb: ttk.Notebook) -> None:
        nb.add(f, text="Çalıştır")
        s = self.s
        self.v_count = tk.IntVar(value=s["item_count"])
        self.v_slots = tk.StringVar(value=s["slots_text"])
        self.v_scroll = tk.IntVar(value=s["scroll_slot"])
        self.v_passes = tk.IntVar(value=s["passes"])
        self.v_watch = tk.BooleanVar(value=s["watch"])
        self.v_scale = tk.DoubleVar(value=round(s["scale"] * 100))

        g = ttk.LabelFrame(f, text="Ne basılacak", padding=8)
        g.pack(fill="x")
        ttk.Label(g, text="Item sayısı (1. slottan itibaren)").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(g, from_=1, to=27, width=6, textvariable=self.v_count,
                    command=self._refresh_estimate).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Label(g, text="veya slotlar (örnek 1-10,15)").grid(row=1, column=0, sticky="w")
        ttk.Entry(g, width=18, textvariable=self.v_slots).grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(g, text="Scroll slotu").grid(row=2, column=0, sticky="w")
        ttk.Spinbox(g, from_=1, to=28, width=6, textvariable=self.v_scroll).grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(g, text="Her başlatmada tur sayısı").grid(row=3, column=0, sticky="w")
        ttk.Spinbox(g, from_=1, to=100, width=6, textvariable=self.v_passes).grid(row=3, column=1, sticky="w", padx=6)
        ttk.Checkbutton(g, text="İzle modu (her adımı yaz, adımlar arasi 1 sn)",
                        variable=self.v_watch).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        h = ttk.LabelFrame(f, text="Hız", padding=8)
        h.pack(fill="x", pady=8)
        ttk.Label(h, text="Yavaş").pack(side="left")
        ttk.Scale(h, from_=300, to=20, variable=self.v_scale, orient="horizontal",
                  command=lambda _v: self._on_scale()).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Label(h, text="Hızlı").pack(side="left")
        self.l_est = ttk.Label(f, text="")
        self.l_est.pack(anchor="w")

        b = ttk.Frame(f)
        b.pack(fill="x", pady=8)
        ttk.Button(b, text="Başlat (3 sn sonra)", command=lambda: self.start(countdown=3)).pack(side="left")
        ttk.Button(b, text="Durdur", command=self.stop).pack(side="left", padx=6)
        ttk.Button(b, text="Ayarları kaydet", command=self.save).pack(side="left")
        ttk.Button(b, text="Slotları göster", command=self.show_slots).pack(side="left", padx=6)

        self.l_keys = ttk.Label(f, text="", foreground="#555")
        self.l_keys.pack(anchor="w")
        self.l_status = ttk.Label(f, text="Hazır", font=("Segoe UI", 10, "bold"))
        self.l_status.pack(anchor="w", pady=(6, 2))
        self.t_log = ScrolledText(f, height=10, state="disabled", font=("Consolas", 9))
        self.t_log.pack(fill="both", expand=True)

    def _build_points(self, f: ttk.Frame, nb: ttk.Notebook) -> None:
        nb.add(f, text="Noktalar")
        ttk.Label(f, text="'Yakala'ya bas, oyunda fareyi noktanın üstüne getir ve yakala tuşuna bas "
                          "(varsayilan F8). İptal: durdur tuşu (F9). Koordinatlar elle de yazılabilir.",
                  wraplength=560, foreground="#555").pack(anchor="w", pady=(0, 8))
        grid = ttk.Frame(f)
        grid.pack(fill="x")
        self.v_pts: dict[str, tuple[tk.StringVar, tk.StringVar]] = {}
        for r, (key, label, required) in enumerate(POINTS):
            pt = self.s["points"].get(key) or ["", ""]
            vx, vy = tk.StringVar(value=str(pt[0])), tk.StringVar(value=str(pt[1]))
            self.v_pts[key] = (vx, vy)
            ttk.Label(grid, text=label + ("" if required else " *"), wraplength=330).grid(row=r, column=0, sticky="w", pady=1)
            ttk.Entry(grid, width=6, textvariable=vx).grid(row=r, column=1, padx=2)
            ttk.Entry(grid, width=6, textvariable=vy).grid(row=r, column=2, padx=2)
            ttk.Button(grid, text="Yakala", width=7, command=lambda k=key: self.begin_capture(k)).grid(row=r, column=3, padx=2)
            ttk.Button(grid, text="Göster", width=7, command=lambda k=key: self.show_point(k)).grid(row=r, column=4, padx=2)
            ttk.Button(grid, text="Sil", width=4, command=lambda k=key: self.clear_point(k)).grid(row=r, column=5, padx=2)

        o = ttk.LabelFrame(f, text="Anvil'e yerleştirme", padding=8)
        o.pack(fill="x", pady=10)
        self.v_method = tk.StringVar(value=self.s["place_method"])
        ttk.Radiobutton(o, text="Sağ tık", value="right_click", variable=self.v_method).pack(side="left")
        ttk.Radiobutton(o, text="Sürükle (anvil yuvaları gerekir)", value="drag",
                        variable=self.v_method).pack(side="left", padx=10)
        ttk.Label(o, text="Anvil'i kapatan ESC sayısı").pack(side="left", padx=(20, 4))
        self.v_esc = tk.IntVar(value=self.s["esc_count"])
        ttk.Spinbox(o, from_=1, to=5, width=4, textvariable=self.v_esc,
                    command=self._refresh_estimate).pack(side="left")
        ttk.Label(f, text="* isteğe bağlı", foreground="#555").pack(anchor="w")
        ttk.Button(f, text="Tüm noktaları göster", command=self.show_all_points).pack(anchor="w", pady=4)

    def _build_timing(self, f: ttk.Frame, nb: ttk.Notebook) -> None:
        nb.add(f, text="Zamanlama")
        ttk.Label(f, text="Bekleme süreleri (milisaniye). Hız kaydırıcısı bunların hepsini çarpar. "
                          "Kamera dönmesini önlemek için ilk üç değer en az: " +
                          ", ".join(f"{dict((k2, l2) for k2, l2, _ in TIMINGS)[k].lower()} {v} ms" for k, v in FLOORS_MS.items()) + ".",
                  wraplength=560, foreground="#555").pack(anchor="w", pady=(0, 8))
        grid = ttk.Frame(f)
        grid.pack(fill="x")
        self.v_ms: dict[str, tk.IntVar] = {}
        for r, (key, label, _default) in enumerate(TIMINGS):
            v = tk.IntVar(value=int(self.s["timing_ms"][key]))
            self.v_ms[key] = v
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=1)
            ttk.Spinbox(grid, from_=0, to=5000, increment=10, width=7, textvariable=v,
                        command=self._refresh_estimate).grid(row=r, column=1, padx=6)
            ttk.Label(grid, text="ms").grid(row=r, column=2, sticky="w")
        ttk.Button(f, text="Varsayılanlara dön", command=self.reset_timing).pack(anchor="w", pady=8)

    def _build_keys(self, f: ttk.Frame, nb: ttk.Notebook) -> None:
        nb.add(f, text="Kısayollar")
        ttk.Label(f, text="Bu tuşlar Windows'ta yakalanır ve oyuna iletilmez. Yakala tuşu, "
                          "nokta yakalarken başlat tusundan öncelikli çalışır.",
                  wraplength=560, foreground="#555").pack(anchor="w", pady=(0, 8))
        labels = {"run": "Başlat (tur)", "stop": "Durdur / yakalamayı iptal", "slower": "Yavaşlat",
                  "faster": "Hızlandır", "capture": "Nokta yakala"}
        grid = ttk.Frame(f)
        grid.pack(fill="x")
        self.v_keys: dict[str, tk.StringVar] = {}
        for r, (k, label) in enumerate(labels.items()):
            v = tk.StringVar(value=self.s["keys"][k])
            self.v_keys[k] = v
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w", pady=2)
            cb = ttk.Combobox(grid, values=HOTKEY_CHOICES, textvariable=v, width=12, state="readonly")
            cb.grid(row=r, column=1, padx=6)
            cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_keys())

    # ------------------------------------------------------------------ #
    # Ayarlar <-> arayuz
    # ------------------------------------------------------------------ #
    def collect(self) -> dict:
        s = self.s
        try:
            s["item_count"] = int(self.v_count.get())
            s["scroll_slot"] = int(self.v_scroll.get())
            s["passes"] = int(self.v_passes.get())
            s["esc_count"] = int(self.v_esc.get())
            for k, v in self.v_ms.items():
                s["timing_ms"][k] = max(0, int(v.get()))
        except (tk.TclError, ValueError):
            raise ValueError("Sayı alanlarında geçersiz değer var.")
        s["slots_text"] = self.v_slots.get().strip()
        s["watch"] = bool(self.v_watch.get())
        s["scale"] = round(float(self.v_scale.get()) / 100.0, 3)
        s["place_method"] = self.v_method.get()
        for k, (vx, vy) in self.v_pts.items():
            x, y = vx.get().strip(), vy.get().strip()
            if x and y:
                try:
                    s["points"][k] = [int(float(x)), int(float(y))]
                except ValueError:
                    raise ValueError(f"Koordinat geçersiz: {k}")
            else:
                s["points"][k] = None
        for k, v in self.v_keys.items():
            s["keys"][k] = v.get()
        return s

    def save(self) -> None:
        try:
            save_settings(self.collect())
            self.log(f"Ayarlar kaydedildi: {CONFIG_PATH.name}")
        except (ValueError, OSError) as e:
            messagebox.showerror(APP_NAME, str(e))

    def reset_timing(self) -> None:
        for k, _l, default in TIMINGS:
            self.v_ms[k].set(default)
        self.v_scale.set(100)
        self._refresh_estimate()

    def _apply_keys(self) -> None:
        keys = {k: v.get() for k, v in self.v_keys.items()} if hasattr(self, "v_keys") else self.s["keys"]
        self.hotkeys.set_keys(keys.values())
        u = {k: v.upper() for k, v in keys.items()}
        self.l_keys.config(text=f"{u['run']} = başlat   {u['stop']} = durdur   {u['slower']} / {u['faster']} = "
                                f"yavaş / hızlı   {u['capture']} = nokta yakala")

    def _on_scale(self) -> None:
        if self.runner:
            self.runner.set_scale(float(self.v_scale.get()) / 100.0)
        self._refresh_estimate()

    def _refresh_estimate(self) -> None:
        try:
            s = self.collect()
            per = engine.Runner(s, self.inp, lambda _t: None).estimate_per_item()
            n = len(engine.slot_list(s))
            self.l_est.config(text=f"Hız: %{100 / s['scale']:.0f}   ~{per:.2f} sn/item   "
                                   f"(bir tur {n} item ~{per * n:.1f} sn)")
        except Exception:
            pass

    def nudge_speed(self, factor: float) -> None:
        v = min(300.0, max(20.0, float(self.v_scale.get()) * factor))
        self.v_scale.set(round(v))
        self._on_scale()
        self.log(f"Hız: %{100 * 100 / v:.0f}")

    # ------------------------------------------------------------------ #
    # Calistirma
    # ------------------------------------------------------------------ #
    def start(self, countdown: int = 0) -> None:
        if self.runner:
            self.log("Zaten çalışıyor.")
            return
        try:
            s = self.collect()
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        errs = engine.validate(s)
        if errs:
            self.log("Başlatılamadı:\n  - " + "\n  - ".join(errs))
            return
        save_settings(s)
        slots = engine.slot_list(s)
        self.log(f"Slotlar: {', '.join(map(str, slots))}  | scroll: {s['scroll_slot']}  | "
                 f"tur: {s['passes']}  | anvil KAPALI olmalı")
        runner = engine.Runner(s, self.inp, lambda t: self.events.put(("log", t)),
                               lambda t: self.events.put(("status", t)))
        self.runner = runner

        def work():
            try:
                for i in range(countdown, 0, -1):
                    self.events.put(("status", f"{i} sn içinde başlıyor - oyuna geç"))
                    runner.wait(1.0)
                runner.run()
            except engine.Aborted:
                self.events.put(("log", "İptal edildi."))
            finally:
                self.events.put(("done", runner))

        threading.Thread(target=work, daemon=True).start()

    def stop(self) -> None:
        if self.runner:
            self.runner.stop()

    # ------------------------------------------------------------------ #
    # Nokta yakalama / gosterme
    # ------------------------------------------------------------------ #
    def begin_capture(self, key: str) -> None:
        self.capturing = key
        label = dict((k, l) for k, l, _ in POINTS)[key]
        cap, stop = self.v_keys["capture"].get().upper(), self.v_keys["stop"].get().upper()
        self.l_status.config(text=f"YAKALA: {label} - oyunda fareyi getir, {cap}; iptal {stop}")
        self.log(f"Yakalama bekleniyor: {label}")

    def finish_capture(self) -> None:
        key, self.capturing = self.capturing, None
        x, y = self.inp.pos()
        vx, vy = self.v_pts[key]
        vx.set(str(x))
        vy.set(str(y))
        self.s["points"][key] = [x, y]
        self.l_status.config(text="Hazır")
        self.log(f"Kaydedildi: {dict((k, l) for k, l, _ in POINTS)[key]} -> ({x}, {y})")
        self.save()

    def clear_point(self, key: str) -> None:
        vx, vy = self.v_pts[key]
        vx.set("")
        vy.set("")

    def _move_through(self, items: list[tuple[str, tuple[int, int]]], delay: float = 0.6) -> None:
        def work():
            for label, pt in items:
                self.events.put(("status", f"Fare: {label} {pt}"))
                self.inp.move(*pt)
                time.sleep(delay)
            self.events.put(("status", "Hazır"))
        threading.Thread(target=work, daemon=True).start()

    def show_point(self, key: str) -> None:
        try:
            s = self.collect()
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        if s["points"].get(key):
            self._move_through([(key, tuple(s["points"][key]))], 0.1)

    def show_all_points(self) -> None:
        s = self.collect()
        items = [(l, tuple(s["points"][k])) for k, l, _ in POINTS if s["points"].get(k)]
        self._move_through(items)

    def show_slots(self) -> None:
        try:
            s = self.collect()
            p = s["points"]
            if not (p.get("inv_first") and p.get("inv_last")):
                raise ValueError("Önce envanter 1. ve 28. slot noktalarını yakala.")
            items = [(f"slot {n}", engine.slot_center(p, n)) for n in engine.slot_list(s)]
            items.append((f"scroll (slot {s['scroll_slot']})", engine.slot_center(p, int(s["scroll_slot"]))))
        except ValueError as e:
            messagebox.showerror(APP_NAME, str(e))
            return
        self._move_through(items, 0.35)

    # ------------------------------------------------------------------ #
    # Olay dongusu
    # ------------------------------------------------------------------ #
    def _on_key(self, name: str) -> None:
        k = {n: v.get() for n, v in self.v_keys.items()}
        if self.capturing:
            if name == k["capture"]:
                self.finish_capture()
            elif name == k["stop"]:
                self.capturing = None
                self.l_status.config(text="Hazır")
                self.log("Yakalama iptal.")
            return
        if name == k["stop"]:
            self.stop()
        elif name == k["run"]:
            self.start()
        elif name == k["slower"]:
            self.nudge_speed(1.25)
        elif name == k["faster"]:
            self.nudge_speed(0.8)

    def _poll(self) -> None:
        try:
            while True:
                kind, val = self.events.get_nowait()
                if kind == "key":
                    self._on_key(val)
                elif kind == "log":
                    self.log(val)
                elif kind == "status":
                    self.l_status.config(text=val)
                elif kind == "done" and self.runner is val:
                    self.runner = None
        except queue.Empty:
            pass
        self.root.after(30, self._poll)

    def log(self, text: str) -> None:
        self.t_log.config(state="normal")
        self.t_log.insert("end", time.strftime("%H:%M:%S  ") + text + "\n")
        self.t_log.see("end")
        self.t_log.config(state="disabled")

    def on_close(self) -> None:
        self.stop()
        try:
            save_settings(self.collect())
        except Exception:
            pass
        self.hotkeys.stop()
        self.root.destroy()


def main() -> None:
    set_dpi_aware()
    if sys.platform == "win32" and not is_admin():
        r = tk.Tk()
        r.withdraw()
        if messagebox.askyesno(APP_NAME, "Oyun yönetici olarak calistigi için bu uygulamanın da yönetici "
                                         "olarak çalışması gerekir.\n\nYonetici olarak yeniden başlatılsın mi?"):
            if relaunch_as_admin():
                return
            messagebox.showwarning(APP_NAME, "Yönetici olarak başlatılamadı. Tiklamalar oyuna ulaşmayabilir.")
        r.destroy()
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
