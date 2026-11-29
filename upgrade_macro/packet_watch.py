"""
Upgrade sonucu paket izleyici (pasif, bagimsiz).

TShark ile Knight Online TCP trafigini dinler, paketleri cozer ve sunucunun
gonderdigi upgrade sonuc paketini (varsayilan 0x5B / 0x02) olay olarak kuyruga koyar.
Oyuna veya sunucuya hicbir paket gondermez; market sniffer'dan bagimsizdir.

Paket bicimi:
    [0x5B][0x02][result:1] ardindan 10 x ([item_id:4][pos:1])   (yalnizca 0/1 sonuclarinda)
    result: 0 = yandi, 1 = basarili, 2+ = sunucu hatasi
"""

from __future__ import annotations

import json
import queue
import shutil
import struct
import subprocess
import threading
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BASE = Path(__file__).resolve().parent
KEY_PATH = BASE / "session_key.json"
DEBUG_LOG = BASE / "upgrade_debug.log"

# USKO AES-128-CBC sabitleri
AES_STATIC_KEY = struct.pack("<IIII", 0x23E51F87, 0xAD88A178, 0xAA5ECF22, 0x671E185B)
AES_IV = bytes.fromhex("324eaa58bcb3aee36bc74c56364734f2")

RESULTS = {0: "fail", 1: "success"}
ERRORS = {2: "ticaret/pazar acik", 3: "yetersiz coin", 4: "item/scroll uyumsuz", 5: "kiralik item"}

TSHARK_CANDIDATES = [
    r"C:\Program Files\Wireshark\tshark.exe",
    r"C:\Program Files (x86)\Wireshark\tshark.exe",
    "tshark",
]


def find_tshark(custom: str | None = None) -> str | None:
    for c in ([custom] if custom else []) + TSHARK_CANDIDATES:
        if c and (Path(c).exists() or shutil.which(c)):
            return c
    return None


def list_interfaces(custom: str | None = None) -> list[str]:
    """'tshark -D' ciktisini satir satir dondurur."""
    exe = find_tshark(custom)
    if not exe:
        return []
    try:
        res = subprocess.run([exe, "-D"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]


# --------------------------------------------------------------------------- #
# Cozumleme yardimcilari
# --------------------------------------------------------------------------- #
def _decrypt(key: bytes, body: bytes) -> bytes | None:
    """AES-CBC cozer; PKCS7 dolgusu gecerliyse duz metni dondurur."""
    try:
        d = Cipher(algorithms.AES(key), modes.CBC(AES_IV)).decryptor()
        dec = d.update(body) + d.finalize()
    except Exception:
        return None
    pad = dec[-1] if dec else 0
    if 1 <= pad <= 16 and dec[-pad:] == bytes([pad]) * pad:
        return dec[:-pad]
    return None


def lzf_decompress(data: bytes, expected_len: int) -> bytes:
    out = bytearray()
    i, n = 0, len(data)
    try:
        while i < n:
            ctrl = data[i]
            i += 1
            if ctrl < 32:
                ln = ctrl + 1
                if i + ln > n:
                    return b""
                out += data[i:i + ln]
                i += ln
            else:
                ln = ctrl >> 5
                ref = (ctrl & 0x1F) << 8
                if ln == 7:
                    ln += data[i]
                    i += 1
                ln += 2
                ref |= data[i]
                i += 1
                pos = len(out) - ref - 1
                if pos < 0 or len(out) + ln > expected_len:
                    return b""
                for _ in range(ln):
                    out.append(out[pos])
                    pos += 1
    except IndexError:
        return b""
    return bytes(out) if len(out) == expected_len else b""


class SeqAssembler:
    """TCP segmentlerini sira numarasina gore birlestirir."""

    def __init__(self, max_pending: int = 128):
        self.next_seq: int | None = None
        self.pending: dict[int, bytes] = {}
        self.max_pending = max_pending
        self.reset = False

    def feed(self, seq: int, data: bytes) -> bytes:
        self.reset = False
        if self.next_seq is None:
            self.next_seq = seq + len(data)
            return data
        delta = (seq - self.next_seq) & 0xFFFFFFFF
        if delta >= 1 << 31:
            delta -= 1 << 32
        seq = self.next_seq + delta
        if seq > self.next_seq:
            self.pending[seq] = data
            if len(self.pending) > self.max_pending:  # kayip: bastan basla
                self.pending.clear()
                self.next_seq = seq + len(data)
                self.reset = True
                return data
            return b""
        ov = self.next_seq - seq
        if ov >= len(data):
            return b""
        chunks = [data[ov:]]
        self.next_seq += len(data) - ov
        while True:
            ready = [s for s in self.pending if s <= self.next_seq]
            if not ready:
                break
            s = min(ready)
            piece = self.pending.pop(s)
            ov = self.next_seq - s
            if ov < len(piece):
                chunks.append(piece[ov:])
                self.next_seq += len(piece) - ov
        return b"".join(chunks)


# --------------------------------------------------------------------------- #
# Izleyici
# --------------------------------------------------------------------------- #
class PacketWatcher:
    def __init__(self, interface: str, opcode: int = 0x5B, subtype: int = 0x02,
                 ports: str = "15001-15200", tshark: str | None = None, debug: bool = False):
        self.interface = str(interface)
        self.opcode = opcode
        self.subtype = subtype
        self.ports = ports
        self.tshark = tshark
        self.debug = debug
        self.events: queue.Queue = queue.Queue()
        self.session_key: bytes | None = None
        self.candidates: dict[int, list[bytes]] = defaultdict(list)
        self.proc: subprocess.Popen | None = None
        self.stderr_tail: list[str] = []
        # Teshis sayaclari
        self.stats = {"tcp": 0, "frames": 0, "plain": 0, "static": 0, "session": 0,
                      "no_key": 0, "upgrade": 0}
        self._load_key()

    # ---- oturum anahtari ------------------------------------------------- #
    def _load_key(self) -> None:
        try:
            k = json.loads(KEY_PATH.read_text(encoding="utf-8")).get("key", "")
            if len(k) == 32:
                self.session_key = bytes.fromhex(k)
        except (OSError, ValueError):
            pass

    def _save_key(self, key: bytes) -> None:
        self.session_key = key
        try:
            KEY_PATH.write_text(json.dumps({"key": key.hex(),
                                            "updated": datetime.now().isoformat(timespec="seconds")}),
                                encoding="utf-8")
        except OSError:
            pass
        print("[paket] Oturum anahtari yakalandi.")

    @property
    def has_key(self) -> bool:
        return self.session_key is not None

    # ---- baslatma -------------------------------------------------------- #
    def start(self) -> None:
        exe = find_tshark(self.tshark)
        if not exe:
            raise RuntimeError("TShark bulunamadi. Wireshark'i (TShark + Npcap ile) kur.")
        cmd = [exe, "-i", self.interface, "-l", "-n",
               "-f", f"tcp and portrange {self.ports}",
               "-o", "tcp.relative_sequence_numbers:FALSE",
               "-T", "fields", "-e", "tcp.stream", "-e", "tcp.srcport", "-e", "tcp.dstport",
               "-e", "tcp.seq", "-e", "tcp.payload"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, bufsize=1)
        threading.Thread(target=self._loop, daemon=True).start()
        threading.Thread(target=self._stderr_loop, daemon=True).start()

    def _stderr_loop(self) -> None:
        for line in self.proc.stderr:
            line = line.strip()
            if line:
                self.stderr_tail.append(line)
                del self.stderr_tail[:-10]

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    @property
    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    # ---- kuyruk ---------------------------------------------------------- #
    def drain(self) -> None:
        while not self.events.empty():
            self.events.get_nowait()

    def wait(self, timeout: float, check=None) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            if check:
                check()
            try:
                return self.events.get(timeout=0.1)
            except queue.Empty:
                continue
        return None

    # ---- akis ------------------------------------------------------------ #
    def _loop(self) -> None:
        buffers: dict[tuple, bytearray] = defaultdict(bytearray)
        assemblers: dict[tuple, SeqAssembler] = {}
        lo, hi = (int(x) for x in self.ports.split("-"))
        for line in self.proc.stdout:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 5 or not parts[4]:
                continue
            try:
                stream, sport, dport, seq = (int(x) for x in parts[:4])
                chunk = bytes.fromhex(parts[4].replace(":", ""))
            except ValueError:
                continue
            self.stats["tcp"] += 1
            from_server = lo <= sport <= hi
            key = (stream, sport, dport)
            asm = assemblers.setdefault(key, SeqAssembler())
            data = asm.feed(seq, chunk)
            buf = buffers[key]
            if asm.reset:
                buf.clear()
            if not data:
                continue
            buf += data
            self._frames(buf, stream, from_server)

    def _frames(self, buf: bytearray, stream: int, from_server: bool) -> None:
        """\\xAA\\x55 [len:2] [payload] \\x55\\xAA cercevelerini ayiklar."""
        while True:
            start = buf.find(b"\xAA\x55")
            if start == -1:
                if len(buf) > 131072:
                    del buf[:-1024]
                return
            if len(buf) < start + 4:
                return
            ln = buf[start + 2] | (buf[start + 3] << 8)
            end = start + 4 + ln + 2
            if len(buf) < end:
                return
            if buf[end - 2:end] == b"\x55\xAA":
                payload = bytes(buf[start + 4:start + 4 + ln])
                del buf[:end]
                self.stats["frames"] += 1
                self._packet(payload, stream, from_server)
            else:
                del buf[:start + 1]

    def _packet(self, pkt: bytes, stream: int, from_server: bool) -> None:
        if not pkt:
            return
        # Oturum anahtari adaylari (el sikisma)
        if from_server and len(pkt) >= 18:
            if pkt[0] == 0xF2 and pkt[1] == 16:
                self._candidate(stream, pkt[2:18])
            elif pkt[0] == 0x2B:
                for off in range(1, min(10, len(pkt) - 17)):
                    if pkt[off] == 16:
                        self._candidate(stream, pkt[off + 1:off + 17])

        plain = self._decrypt(pkt, stream)
        if plain is None:
            self._debug_line(from_server, f"COZULEMEDI (anahtar yok/yanlis) tip={pkt[0]:02X} len={len(pkt)}")
            return
        if plain[0] == 0x42 and len(plain) >= 9:  # LZF sikistirma
            clen, dlen = struct.unpack("<II", plain[1:9])
            for off in (13, 9):
                if len(plain) >= off + clen:
                    inner = lzf_decompress(plain[off:off + clen], dlen)
                    if inner:
                        self._packet(inner, stream, from_server)
                        return
        self._dispatch(plain, from_server)

    def _candidate(self, stream: int, key: bytes) -> None:
        lst = self.candidates[stream]
        if key not in lst:
            lst.append(key)
            del lst[:-8]

    def _decrypt(self, pkt: bytes, stream: int) -> bytes | None:
        if len(pkt) < 17 or (len(pkt) & 0x0F) != 1 or pkt[0] not in (1, 2):
            self.stats["plain"] += 1
            return pkt  # sifresiz
        body = pkt[1:]
        if pkt[0] == 2:
            plain = _decrypt(AES_STATIC_KEY, body)
            if plain:
                self.stats["static"] += 1
            return plain
        if self.session_key:
            plain = _decrypt(self.session_key, body)
            if plain:
                self.stats["session"] += 1
                return plain
        for cand in list(self.candidates.get(stream, [])):
            plain = _decrypt(cand, body)
            if plain:
                self._save_key(cand)
                self.stats["session"] += 1
                return plain
        self.stats["no_key"] += 1
        return None

    def _debug_line(self, from_server: bool, text: str) -> None:
        if not self.debug:
            return
        try:
            with DEBUG_LOG.open("a", encoding="utf-8") as f:
                d = "SERVER->CLIENT" if from_server else "CLIENT->SERVER"
                f.write(f"{datetime.now():%H:%M:%S.%f} {d} {text}\n")
        except OSError:
            pass

    def _dispatch(self, data: bytes, from_server: bool) -> None:
        if self.debug:
            sub = f"{data[1]:02X}" if len(data) > 1 else "--"
            self._debug_line(from_server, f"op={data[0]:02X} sub={sub} len={len(data):<5} {data[:48].hex(' ')}")

        if not from_server or len(data) < 3 or data[0] != self.opcode or data[1] != self.subtype:
            return
        self.stats["upgrade"] += 1
        code = data[2]
        item_id, pos = 0, -1
        if code in RESULTS and len(data) >= 8:
            item_id = struct.unpack("<I", data[3:7])[0]
            pos = data[7]
        self.events.put({
            "t": time.time(),
            "result": RESULTS.get(code, "error"),
            "code": code,
            "error": "" if code in RESULTS else ERRORS.get(code, f"kod {code}"),
            "item_id": item_id,
            "pos": pos,
            "raw": data[:64].hex(),
        })
