#!/usr/bin/env python
"""
DarkHorse Genesis — bot auto claim Horseshoes (genesis.dhorse.fun).

Reward mining hangus di akhir tiap ronde (72 blok BTC, +-12 jam) kalau
tidak di-Claim. Bot ini memanggil API resmi situs dengan cookie sesi
login X kamu, dan claim otomatis begitu claimable mencapai 1 Horseshoes
(default). Target lain bisa diatur di .env (MIN_CLAIM).

Konfigurasi dibaca dari file .env di folder ini, jadi cukup:

    python dhorse_claim.py          # dashboard + jalan terus
    python dhorse_claim.py --once   # satu siklus saja
    python dhorse_claim.py --dry-run
    python dhorse_claim.py --no-ui  # log biasa (nohup / cron)
    python dhorse_claim.py --selftest

Endpoint yang dipakai (sama dengan UI resmi situs):
    GET  /api/mining/status   -> claimable, blocksLeft, blockSeconds, ...
    POST /api/mining/claim    -> {claimed}
    GET  /api/me              -> checkinToday, checkinDays, pendingPoints
    POST /api/checkin         -> +20 harian ke pending
    POST /api/claim           -> Claim all pending (butuh email terikat)
"""
from __future__ import annotations

import argparse
import base64
import collections
import json
import os
import random
import re
import select
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://genesis.dhorse.fun"
HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, ".env")
COOKIE_FILE = os.path.join(HERE, "session", "cookie.txt")
LOG_FILE = os.path.join(HERE, "runs.log")
NEED_FILE = os.path.join(HERE, "perlu_cookie.txt")
WIB = timezone(timedelta(hours=7))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def now_wib() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")


# ---------------------------------------------------------------- state

STATE = {
    "ui": False,
    "status": "STOPPED",
    "acct_name": "-",
    "acct_index": 0,
    "acct_total": 0,
    "handle": "-",
    "checkin_days": "-",
    "pending": "-",
    "claimable": "-",
    "claimed": "-",
    "target": "-",
    "last_action": "- ",
    "error": "none",
    "ok": 0,
    "fail": 0,
    "skip": 0,
    "token": "-",
}
LOGS: collections.deque = collections.deque(maxlen=300)

# Status ringkas tiap akun: name -> {handle, ok, fail, skip, token, dead, ...}
ACCTS: dict = {}

STATE_FIELDS = ("handle", "checkin_days", "pending", "claimable", "claimed",
                "target", "last_action", "error", "ok", "fail", "skip",
                "token")


def state_snapshot() -> dict:
    return {k: STATE[k] for k in STATE_FIELDS}


def state_restore(data: dict) -> None:
    for k in STATE_FIELDS:
        if k in data:
            STATE[k] = data[k]


def blank_state() -> dict:
    return {"handle": "-", "checkin_days": "-", "pending": "-",
            "claimable": "-", "claimed": "-", "target": "-",
            "last_action": "-", "error": "none", "ok": 0, "fail": 0,
            "skip": 0, "token": "-"}


def log(msg: str) -> None:
    line = f"[{now_wib()}] {msg}"
    LOGS.append(line)
    if not STATE["ui"]:
        print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def fmt(x) -> str:
    if x is None:
        return "-"
    try:
        s = f"{float(x):,.4f}"
    except (TypeError, ValueError):
        return str(x)
    return s.rstrip("0").rstrip(".") if "." in s else s


# ---------------------------------------------------------------- .env

def load_env_file(path: str = ENV_FILE, force_prefix: str | None = None) -> dict:
    """Baca .env sederhana: KEY=nilai, komentar #, tanda kutip opsional.

    Nilai yang sudah ada di environment asli tidak ditimpa, kecuali
    key yang diawali `force_prefix` (dipakai untuk cookie baru).
    """
    data = {}
    if not os.path.exists(path):
        return data
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return data
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if not key:
            continue
        data[key] = val
        if force_prefix and key.startswith(force_prefix):
            os.environ[key] = val
        else:
            os.environ.setdefault(key, val)
    return data


def cfg(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# ---------------------------------------------------------------- cookie

ACCOUNT_KEY = re.compile(r"^DHORSE_COOKIE_(?P<name>[A-Za-z0-9_]+)$")
SESSION_DIR = os.path.join(HERE, "session")


def clean_cookie(raw) -> str:
    c = (raw or "").strip()
    if c.lower().startswith("cookie:"):
        c = c.split(":", 1)[1].strip()
    return c.strip().strip('"').strip("'")


def reload_env() -> None:
    """Baca ulang cookie di .env, supaya cookie baru langsung dipakai."""
    load_env_file(force_prefix="DHORSE_COOKIE")


def account_cookie(name: str) -> str:
    """Cookie terbaru satu akun. File session/ vs .env: yang paling baru menang."""
    name = name or "main"
    stem = "cookie.txt" if name == "main" else f"cookie_{name}.txt"
    fpath = os.path.join(SESSION_DIR, stem)
    from_file = clean_cookie(read_text(fpath))
    key = "DHORSE_COOKIE" if name == "main" else "DHORSE_COOKIE_" + name.upper()
    from_env = clean_cookie(os.environ.get(key, ""))
    if from_file and from_env and from_file != from_env:
        try:
            if os.path.getmtime(ENV_FILE) > os.path.getmtime(fpath):
                return from_env
        except OSError:
            pass
    return from_file or from_env


def read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def load_accounts(only: str | None = None) -> list:
    """Kumpulkan semua akun.

    Sumber, urut prioritas:
      1. DHORSE_COOKIE            -> akun "main"
      2. DHORSE_COOKIE_<NAMA>     -> akun <nama>
      3. session/cookie.txt       -> akun "main"
      4. session/cookie_<nama>.txt -> akun <nama>

    Cookie kembar dibuang. Return [{"name":..., "cookie":...}].
    """
    pairs = []
    base = clean_cookie(os.environ.get("DHORSE_COOKIE", ""))
    if base:
        pairs.append(("main", base))
    for key in sorted(os.environ):
        m = ACCOUNT_KEY.match(key)
        if not m:
            continue
        c = clean_cookie(os.environ.get(key))
        if c:
            pairs.append((m.group("name").lower(), c))
    try:
        files = sorted(os.listdir(SESSION_DIR))
    except OSError:
        files = []
    for fn in files:
        if not fn.endswith(".txt"):
            continue
        stem = fn[: -len(".txt")]
        if stem == "cookie":
            name = "main"
        elif stem.startswith("cookie_"):
            name = stem[len("cookie_"):].lower()
        else:
            continue
        c = clean_cookie(read_text(os.path.join(SESSION_DIR, fn)))
        if c:
            pairs.append((name, c))

    out, seen_cookie, used = [], set(), set()
    for name, cookie in pairs:
        if cookie in seen_cookie:
            continue
        seen_cookie.add(cookie)
        n, i = name or "main", 2
        while n in used:
            n, i = f"{name}{i}", i + 1
        used.add(n)
        out.append({"name": n, "cookie": cookie})

    if only:
        want = only.strip().lower()
        picked = [a for a in out if a["name"] == want]
        if not picked:
            c = clean_cookie(os.environ.get("DHORSE_COOKIE_" + only.strip().upper(), ""))
            if not c:
                c = clean_cookie(read_text(os.path.join(SESSION_DIR,
                                                       f"cookie_{want}.txt")))
            if c:
                picked = [{"name": want, "cookie": c}]
        return picked
    return out


# ---------------------------------------------------------------- akun baru


def safe_name(name: str) -> str:
    return "".join(ch for ch in (name or "").strip().lower()
                   if ch.isalnum() or ch in "_-")


def cookie_to_header(raw: str) -> str:
    """Header String, JSON Cookie-Editor, atau Netscape -> 'a=b; c=d'."""
    raw = clean_cookie(raw)
    if raw.startswith(("[", "{")):
        try:
            from set_cookie import to_header
            return to_header(raw)
        except Exception:
            return ""
    return " ".join(raw.split())


def check_cookie(cookie: str) -> tuple:
    """Uji cookie ke /api/me. Return (data_akun | None, pesan_error)."""
    try:
        r = requests.get(BASE + "/api/me", timeout=20, headers={
            "User-Agent": cfg("DHORSE_UA") or UA,
            "Accept": "application/json",
            "Referer": BASE + "/",
            "Cookie": cookie,
        })
    except requests.RequestException as e:
        return None, f"koneksi gagal ({e})"
    if r.status_code != 200:
        return None, f"cookie ditolak (HTTP {r.status_code})"
    try:
        me = r.json()
    except ValueError:
        return None, "jawaban bukan JSON"
    if not isinstance(me, dict) or not me.get("handle"):
        return None, "jawaban tanpa handle (cookie kurang)"
    return me, ""


def read_paste() -> str:
    """Baca cookie yang ditempel: satu baris, atau JSON multibaris."""
    lines = []
    while True:
        try:
            line = input()
        except EOFError:
            break
        except KeyboardInterrupt:
            return ""
        if not line.strip() and lines:
            break
        lines.append(line)
        text = "\n".join(lines).strip()
        if not text.startswith(("[", "{")):
            break
        try:
            json.loads(text)
            break
        except ValueError:
            continue
    return "\n".join(lines).strip()


def prompt_add(accounts: list) -> int:
    """Tanya jumlah akun, lalu tempel cookie. Disimpan di session/ saja."""
    if not sys.stdin.isatty():
        log("Tambah akun butuh terminal. Pakai: python set_cookie.py --as 2")
        return 0
    print("\nTAMBAH AKUN — cookie disimpan di session/, .env tidak diubah.")
    try:
        raw = input("Mau tambah berapa akun? [1] ").strip()
    except (EOFError, KeyboardInterrupt):
        return 0
    n = int(raw) if raw.isdigit() else 1
    if n <= 0:
        return 0
    taken = {a["name"] for a in accounts}
    cookies = {a["cookie"] for a in accounts}
    added, num = 0, 2
    for i in range(n):
        while str(num) in taken:
            num += 1
        default = str(num)
        print(f"\nAkun {i + 1}/{n}")
        try:
            name = safe_name(input(f"Nama akun [{default}]: ")) or default
        except (EOFError, KeyboardInterrupt):
            break
        if name in taken:
            print(f"Nama '{name}' sudah dipakai. Lewati.")
            continue
        print("Tempel cookie (Header String atau JSON Cookie-Editor),")
        print("lalu tekan ENTER di baris kosong:")
        cookie = cookie_to_header(read_paste())
        if not cookie or "=" not in cookie:
            print("Cookie kosong. Lewati.")
            continue
        if cookie in cookies:
            print("Cookie ini sudah ada di daftar. Lewati.")
            continue
        me, err = check_cookie(cookie)
        if err:
            print(f"Ditolak: {err}")
            continue
        os.makedirs(SESSION_DIR, exist_ok=True)
        path = os.path.join(SESSION_DIR, f"cookie_{name}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(cookie + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        os.environ["DHORSE_COOKIE_" + name.upper()] = cookie
        accounts.append({"name": name, "cookie": cookie})
        taken.add(name)
        cookies.add(cookie)
        added += 1
        exp = cookie_expiry(cookie)
        sisa = ""
        if exp is not None:
            sisa = f" · token sisa {fmt_left((exp - datetime.now(WIB)).total_seconds())}"
        print(f"OK: @{me.get('handle')} sebagai akun '{name}'{sisa}")
        print(f"Disimpan: {path}")
        num += 1
    if added:
        print(f"\n{added} akun siap. Bot sekarang memakai {len(accounts)} akun.")
    return added


# -------------------------------------------------------------- notifikasi


def notify(title: str, body: str, tag: str) -> None:
    """Notifikasi Android lewat termux-notification (kalau terpasang)."""
    exe = shutil.which("termux-notification")
    if not exe:
        return
    try:
        subprocess.run([exe, "--id", f"dhorse-{tag}", "--title", title,
                        "--content", body], timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def need_names() -> str:
    names = [l.split("\t")[0] for l in read_text(NEED_FILE).splitlines() if l.strip()]
    return ", ".join(names) if names else "-"


def mark_dead(name: str, reason: str) -> None:
    """Tandai akun perlu cookie baru, simpan ke perlu_cookie.txt, kirim notif."""
    name = name or "main"
    lines = [l for l in read_text(NEED_FILE).splitlines() if l.strip()]
    if any(l.split("\t")[0] == name for l in lines):
        return
    try:
        with open(NEED_FILE, "a", encoding="utf-8") as f:
            f.write(f"{name}\t{now_wib()}\t{reason}\n")
    except OSError:
        pass
    cara = ("python set_cookie.py" if name == "main"
            else f"python set_cookie.py --as {name}")
    log(f"🔔 [{name}] perlu cookie baru ({reason}). Ganti: {cara}")
    notify("Cookie DarkHorse mati", f"Akun {name}: {reason}. Ganti: {cara}", name)


def mark_live(name: str) -> None:
    """Hapus tanda perlu-cookie kalau akun sudah jalan lagi."""
    name = name or "main"
    lines = [l for l in read_text(NEED_FILE).splitlines() if l.strip()]
    keep = [l for l in lines if l.split("\t")[0] != name]
    if len(keep) == len(lines):
        return
    try:
        with open(NEED_FILE, "w", encoding="utf-8") as f:
            f.write("\n".join(keep) + ("\n" if keep else ""))
    except OSError:
        pass


# ---------------------------------------------------------------- token

def parse_exp_override(text: str):
    """DHORSE_COOKIE_EXPIRES: epoch detik atau 'YYYY-MM-DD HH:MM'."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.fromtimestamp(float(text), WIB)
    except ValueError:
        pass
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S",
              "%Y-%m-%d"):
        try:
            return datetime.strptime(text, f).replace(tzinfo=WIB)
        except ValueError:
            continue
    return None


def jwt_exp(value: str):
    """Ambil klaim 'exp' kalau nilai cookie berupa JWT."""
    if value.count(".") != 2:
        return None
    payload = value.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload))
    except (ValueError, TypeError):
        return None
    exp = data.get("exp") if isinstance(data, dict) else None
    if isinstance(exp, (int, float)):
        return datetime.fromtimestamp(float(exp), WIB)
    return None


def cookie_expiry(cookie: str):
    """Kapan cookie ini mati. None kalau tidak ada info di cookie."""
    override = parse_exp_override(cfg("DHORSE_COOKIE_EXPIRES"))
    if override:
        return override
    found = []
    for part in cookie.split(";"):
        if "=" not in part:
            continue
        value = part.split("=", 1)[1].strip()
        exp = jwt_exp(value)
        if exp:
            found.append(exp)
    return min(found) if found else None


def fmt_left(sec: float) -> str:
    sec = max(0, int(sec))
    days, rem = divmod(sec, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    if days:
        return f"{days} hari {hours} jam"
    if hours:
        return f"{hours} jam {mins} menit"
    return f"{mins} menit"


def token_row(cookie: str, started: float) -> str:
    """Satu baris info token untuk dashboard."""
    exp = cookie_expiry(cookie)
    umur = fmt_left(time.time() - started)
    if exp is None:
        return f"tanpa tanggal · sesi {umur}"
    left = (exp - datetime.now(WIB)).total_seconds()
    if left <= 0:
        return "MATI — ambil cookie baru (set_cookie.py)"
    tag = "⚠ " if left <= 6 * 3600 else ""
    return (f"{tag}sisa {fmt_left(left)} (habis "
            f"{exp.strftime('%Y-%m-%d %H:%M')} WIB)")


def show_token(cookie: str, started: float, loud: bool = False) -> None:
    """Tampilkan umur sesi + sisa masa berlaku token (kalau ada)."""
    umur = fmt_left(time.time() - started)
    exp = cookie_expiry(cookie)
    if exp is None:
        STATE["token"] = f"tanpa tanggal · sesi {umur}"
        if loud:
            log("TOKEN: cookie tidak memuat tanggal kedaluwarsa. "
                f"Sesi sudah jalan {umur}. Ini normal: bot tahu cookie mati "
                "saat API jawab 401 (SESI_MATI).")
        return
    left = (exp - datetime.now(WIB)).total_seconds()
    if left <= 0:
        STATE["token"] = "MATI"
        log("⚠ TOKEN MATI: masa berlaku habis. Ambil cookie baru: "
            "python set_cookie.py")
        mark_dead(STATE.get("acct_name") or "main", "token habis")
        return
    STATE["token"] = token_row(cookie, started)
    msg = f"TOKEN: sisa {fmt_left(left)} (habis {exp.strftime('%Y-%m-%d %H:%M')} WIB) · sesi jalan {umur}"
    if left <= 6 * 3600:
        log("⚠ " + msg + " — SIAPKAN COOKIE BARU (python set_cookie.py).")
    elif loud:
        log(msg)


def make_session(cookie: str) -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": cfg("DHORSE_UA") or UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": BASE,
        "Referer": BASE + "/mine",
        "Cookie": cookie,
    })
    return s


def api(sess: requests.Session, method: str, path: str, body=None,
        referer: str | None = None):
    """Panggil API. Return (status_code, parsed_json_dict)."""
    headers = {}
    if referer:
        headers["Referer"] = referer
    try:
        if method == "POST":
            headers["Content-Type"] = "application/json"
            r = sess.post(BASE + path, data=json.dumps(body or {}),
                          headers=headers, timeout=25)
        else:
            r = sess.get(BASE + path, headers=headers, timeout=25)
    except requests.RequestException as e:
        return 0, {"error": f"NETWORK: {e}"}
    try:
        parsed = r.json()
    except ValueError:
        parsed = {"_raw": r.text[:200]}
    return r.status_code, parsed


# ---------------------------------------------------------------- logic

def parse_min_claim(spec) -> tuple[float, float]:
    """'2-5' -> (2.0, 5.0), '3' -> (3.0, 3.0). Minimum situs = 1."""
    text = str(spec).strip().lower().replace(" ", "")
    for sep in ("..", "s/d", "sd", "-", ",", ":"):
        if sep and sep in text:
            lo_s, hi_s = text.split(sep, 1)
            break
    else:
        lo_s = hi_s = text
    try:
        lo = float(lo_s)
        hi = float(hi_s)
    except ValueError:
        lo, hi = 1.0, 1.0
    lo, hi = max(1.0, min(lo, hi)), max(1.0, max(lo, hi))
    return lo, hi


def pick_target(spec, rng: random.Random | None = None) -> float:
    """Angka tunggal = tetap. Rentang mis. '2-5' = acak antara 2 dan 5."""
    lo, hi = parse_min_claim(spec)
    if lo == hi:
        return lo
    r = rng or random
    return round(r.uniform(lo, hi), 2)


def decide_claim(claimable, claimed_total, min_claim: float) -> bool:
    """Clamp: minimum situs adalah 1, jadi nilai di bawah 1 = 1."""
    if claimable is None:
        return False
    floor = max(1.0, float(min_claim))
    return float(claimable) >= floor


def parse_status(body: dict) -> dict:
    out = {}
    for k in ("claimable", "blocksLeft", "blockSeconds", "effectivePower",
              "claimed", "dailyRate", "epochIndex", "networkRank"):
        v = body.get(k)
        if isinstance(v, (int, float)):
            out[k] = v
    return out


def show_status(st: dict) -> None:
    bs = st.get("blockSeconds") or 600
    left = st.get("blocksLeft")
    eta = "-"
    if isinstance(left, (int, float)):
        mins = int(left * bs / 60)
        eta = f"~{mins} menit"
    log(f"CLAIMABLE {fmt(st.get('claimable'))} · CLAIMED {fmt(st.get('claimed'))} "
        f"· sisa ronde {eta} · power {fmt(st.get('effectivePower'))}")


def run_cycle(sess: requests.Session, do_claim: bool, min_claim: float,
              do_checkin: bool, do_treasure: bool,
              target: float | None = None) -> dict | None:
    # 1) daily check-in (+20 ke pending)
    if do_checkin:
        code, me = api(sess, "GET", "/api/me", referer=BASE + "/")
        if code == 401:
            STATE["error"] = "SESI_MATI (401)"
            log("SESI_MATI: /api/me 401. Ganti cookie (set_cookie.py / .env).")
            return None
        if code == 403:
            STATE["error"] = "Cloudflare 403"
            log("BLOCKER: 403 Cloudflare. Cookie dari browser/IP lain. Login ulang di mesin ini.")
            return None
        if code == 200 and isinstance(me, dict):
            STATE["handle"] = "@" + str(me.get("handle") or "?")
            STATE["checkin_days"] = me.get("checkinDays", "?")
            STATE["pending"] = fmt(me.get("pendingPoints"))
            STATE["error"] = "none"
            log(f"Akun @{me.get('handle', '?')} · check-in {me.get('checkinDays', '?')} hari"
                f" · pending {fmt(me.get('pendingPoints'))}")
            if me.get("checkinToday") is False:
                c2, b2 = api(sess, "POST", "/api/checkin", {}, referer=BASE + "/")
                if c2 in (200, 201, 204):
                    STATE["last_action"] = "Daily check-in OK (+20)"
                    log("📅 Daily check-in OK (+20 ke pending).")
                else:
                    STATE["last_action"] = f"Check-in gagal HTTP {c2}"
                    log(f"Check-in gagal: HTTP {c2} {str(b2)[:120]}")
            # 2) Claim all pending di /apply
            if do_treasure and isinstance(me.get("pendingPoints"), (int, float)) \
                    and me["pendingPoints"] > 0:
                if me.get("emailBound") is False:
                    log("Claim all dilewati: email belum terikat di situs.")
                else:
                    c3, b3 = api(sess, "POST", "/api/claim", {}, referer=BASE + "/apply")
                    if c3 in (200, 201):
                        STATE["last_action"] = "Claim all pending OK"
                        log(f"🎁 Claim all pending: {str(b3)[:120]}")
                    else:
                        STATE["last_action"] = f"Claim all gagal HTTP {c3}"
                        log(f"Claim all gagal: HTTP {c3} {str(b3)[:120]}")

    # 3) mining status + claim
    code, body = api(sess, "GET", "/api/mining/status")
    if code == 401:
        STATE["error"] = "SESI_MATI (401)"
        log("SESI_MATI: /api/mining/status 401. Ganti cookie (set_cookie.py / .env).")
        return None
    if code == 403:
        STATE["error"] = "Cloudflare 403"
        log("BLOCKER: 403 Cloudflare. Login ulang di mesin ini (cookie terikat IP/UA).")
        return None
    if code != 200 or not isinstance(body, dict):
        log(f"PARSE_GAGAL: status HTTP {code} body={str(body)[:160]}")
        return None

    err = body.get("error")
    if err == "FROZEN":
        STATE["error"] = "FROZEN"
        log("BLOCKER: akun FROZEN. Berhenti claim.")
        return None
    if err == "NOT_MUSTERED":
        STATE["error"] = "NOT_MUSTERED"
        log("BLOCKER: akun belum muster alamat BTC. Selesaikan di situs dulu.")
        return None

    st = parse_status(body)
    STATE["claimable"] = fmt(st.get("claimable"))
    STATE["claimed"] = fmt(st.get("claimed"))
    STATE["error"] = "none"
    show_status(st)

    if not decide_claim(st.get("claimable"), st.get("claimed"), min_claim):
        STATE["skip"] += 1
        STATE["last_action"] = f"menunggu, claimable {fmt(st.get('claimable'))}"
        log(f"Belum mencapai target {fmt(min_claim)}. Menunggu.")
        return st
    if not do_claim:
        log(f"DRY-RUN: claim dilewati (target {fmt(min_claim)} sudah lewat).")
        return st

    c, b = api(sess, "POST", "/api/mining/claim", {})
    e = b.get("error") if isinstance(b, dict) else None
    if c in (200, 201) and isinstance(b, dict) and isinstance(b.get("claimed"), (int, float)):
        STATE["ok"] += 1
        STATE["last_action"] = f"claim +{fmt(b['claimed'])} Horseshoes"
        log(f"🎉 CLAIM BERHASIL +{fmt(b['claimed'])} Horseshoes.")
        # verifikasi seperti UI resmi
        c2, b2 = api(sess, "GET", "/api/mining/status")
        if c2 == 200 and isinstance(b2, dict):
            show_status(parse_status(b2))
        return st
    if e == "FROZEN":
        log("BLOCKER: akun FROZEN menurut API claim.")
        return st
    STATE["fail"] += 1
    STATE["last_action"] = f"claim gagal HTTP {c}"
    log(f"CLAIM_GAGAL: HTTP {c} error={e} body={str(b)[:160]}")
    return st


def sleep_seconds(st: dict | None, base: int) -> int:
    if st:
        left = st.get("blocksLeft")
        if isinstance(left, (int, float)) and left <= 6:
            return min(base, 60)
    return base


def refresh_cookie(acc: dict, sessions: dict) -> bool:
    """Pakai cookie baru kalau file akun sudah diganti. True = berubah."""
    new = account_cookie(acc["name"])
    if not new or new == acc["cookie"]:
        return False
    acc["cookie"] = new
    sessions[acc["name"]] = make_session(new)
    ACCTS.setdefault(acc["name"], {})["dead"] = False
    mark_live(acc["name"])
    STATE["error"] = "none"
    log(f"[{acc['name']}] cookie baru terdeteksi. Bot lanjut tanpa restart.")
    return True


def selftest() -> int:
    rng = random.Random(7)
    # multi akun: nama dari .env dan dari folder session/ harus terdeteksi
    import tempfile
    tmp = tempfile.mkdtemp()
    saved = {k: os.environ.get(k) for k in
             ("DHORSE_COOKIE", "DHORSE_COOKIE_2", "DHORSE_COOKIE_AKUNB")}
    saved_dir = globals()["SESSION_DIR"]
    try:
        globals()["SESSION_DIR"] = os.path.join(tmp, "session")
        os.makedirs(globals()["SESSION_DIR"])
        with open(os.path.join(globals()["SESSION_DIR"], "cookie_c.txt"), "w") as f:
            f.write("z=3\n")
        os.environ["DHORSE_COOKIE"] = "a=1"
        os.environ["DHORSE_COOKIE_2"] = "b=2"
        os.environ.pop("DHORSE_COOKIE_AKUNB", None)
        accs = load_accounts()
        names = sorted(a["name"] for a in accs)
        assert names == ["2", "c", "main"], names
        assert load_accounts("2")[0]["cookie"] == "b=2"
        assert load_accounts("c")[0]["cookie"] == "z=3"
        assert load_accounts("tidakada") == []
        # cookie kembar dibuang
        os.environ["DHORSE_COOKIE_2"] = "a=1"
        assert len(load_accounts()) == 2
    finally:
        globals()["SESSION_DIR"] = saved_dir
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
    # cookie akun dibaca dari session/ dulu (ganti cookie tanpa restart)
    tmp2 = tempfile.mkdtemp()
    saved_dir2 = globals()["SESSION_DIR"]
    saved_log2 = globals()["LOG_FILE"]
    saved_envfile2 = globals()["ENV_FILE"]
    saved_c2 = os.environ.get("DHORSE_COOKIE_2")
    try:
        globals()["LOG_FILE"] = os.path.join(tmp2, "runs.log")
        globals()["ENV_FILE"] = os.path.join(tmp2, ".env_tidak_ada")
        globals()["SESSION_DIR"] = os.path.join(tmp2, "session")
        os.makedirs(globals()["SESSION_DIR"])
        with open(os.path.join(globals()["SESSION_DIR"], "cookie_2.txt"), "w") as f:
            f.write("baru=1\n")
        os.environ["DHORSE_COOKIE_2"] = "lama=1"
        assert account_cookie("2") == "baru=1"
        assert account_cookie("3") == ""
        acc = {"name": "2", "cookie": "lama=1"}
        sessions = {}
        ACCTS["2"] = {"dead": True}
        assert refresh_cookie(acc, sessions) is True
        assert acc["cookie"] == "baru=1" and "2" in sessions
        assert ACCTS["2"]["dead"] is False
        assert refresh_cookie(acc, sessions) is False
    finally:
        globals()["SESSION_DIR"] = saved_dir2
        globals()["LOG_FILE"] = saved_log2
        globals()["ENV_FILE"] = saved_envfile2
        ACCTS.pop("2", None)
        if saved_c2 is None:
            os.environ.pop("DHORSE_COOKIE_2", None)
        else:
            os.environ["DHORSE_COOKIE_2"] = saved_c2
        shutil.rmtree(tmp2, ignore_errors=True)
    assert decide_claim(1.0, 0, 1) is True
    assert decide_claim(0.99, 0, 1) is False
    assert decide_claim(0.5, 0, 0.1) is False   # clamp ke 1
    assert decide_claim(None, 0, 1) is False
    assert parse_status({"claimable": 2, "blocksLeft": 3, "x": 1}) == \
        {"claimable": 2, "blocksLeft": 3}
    assert sleep_seconds({"blocksLeft": 2}, 300) == 60
    assert sleep_seconds({"blocksLeft": 40}, 300) == 300
    # target acak 2-5
    assert parse_min_claim("2-5") == (2.0, 5.0)
    assert parse_min_claim("3") == (3.0, 3.0)
    assert parse_min_claim("0-9") == (1.0, 9.0)
    assert parse_min_claim("rusak") == (1.0, 1.0)
    assert pick_target("1", rng) == 1.0
    for _ in range(50):
        t = pick_target("2-5", rng)
        assert 2.0 <= t <= 5.0, t
    assert pick_target("4", rng) == 4.0
    # .env
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
        f.write("# komentar\nDHORSE_TEST_A=1\nDHORSE_TEST_B=\"dua kata\"\n")
        p = f.name
    try:
        os.environ.pop("DHORSE_TEST_A", None)
        os.environ.pop("DHORSE_TEST_B", None)
        data = load_env_file(p)
        assert data["DHORSE_TEST_A"] == "1"
        assert data["DHORSE_TEST_B"] == "dua kata"
        assert os.environ["DHORSE_TEST_B"] == "dua kata"
    finally:
        os.unlink(p)
        os.environ.pop("DHORSE_TEST_A", None)
        os.environ.pop("DHORSE_TEST_B", None)
    print("SELFTEST OK")
    return 0


# ---------------------------------------------------------------- dashboard

BANNER = r"""
  ____    _    ____    _
 / ___|  / \  / ___|  / \
 \___ \ / _ \ \___ \ / _ \
  ___) / ___ \ ___) / ___ \
 |____/_/   \_\____/_/   \_\
    D H O R S E   G E N E S I S  ·  A U T O   C L A I M
"""

MENU = [
    "[1] START BOT   [2] STOP BOT   [3] RESTART BOT",
    "[4] CHECK STATUS   [5] VIEW LIVE LOGS",
    "[6] PROJECT CONFIG   [7] TAMBAH AKUN   [0] EXIT",
]


def _w() -> int:
    try:
        return shutil.get_terminal_size((104, 30)).columns
    except OSError:
        return 104


def fit(text, width: int) -> str:
    s = str(text)
    if width <= 1:
        return ""
    return s if len(s) <= width else s[: width - 1] + "…"


def box(title: str, rows: list, width: int) -> list:
    width = max(width, len(title) + 8)
    head = f"+-- {title} "
    out = [head + "-" * max(0, width - len(head) - 1) + "+"]
    for r in rows:
        out.append("| " + fit(r, width - 4).ljust(width - 4) + " |")
    out.append("+" + "-" * (width - 2) + "+")
    return out


def hstack(left: list, right: list) -> list:
    lw = len(left[0]) if left else 0
    out = []
    for i in range(max(len(left), len(right))):
        a = left[i] if i < len(left) else " " * lw
        b = right[i] if i < len(right) else ""
        out.append((a + "  " + b).rstrip())
    return out


def account_rows() -> list:
    rows = []
    for name, a in ACCTS.items():
        mark = ">" if name == STATE.get("acct_name") else " "
        dead = "AKUN MATI" if a.get("dead") else "OK"
        rows.append(f"{mark} {name:<8} {a.get('handle', '-'):<12} {dead:<9} "
                    f"claim {a.get('ok', 0)}/{a.get('fail', 0)}"
                    f" · {a.get('token', '-')}")
    return rows


def status_rows(cookie: str, started: float) -> list:
    running = STATE["status"] == "RUNNING"
    akun = STATE["handle"]
    if STATE.get("acct_total", 0) > 1:
        akun = f"{akun} ({STATE['acct_index']}/{STATE['acct_total']} {STATE['acct_name']})"
    return [
        "Project    dhorse-claim",
        "Website    genesis.dhorse.fun/mine",
        "Language   PYTHON",
        f"Runtime    Python {sys.version.split()[0]} / requests",
        f"Command    python {os.path.basename(sys.argv[0])}",
        f"Bot        {'RUNNING' if running else 'STOPPED'}",
        f"Akun       {akun}",
        f"Target     claim >= {fmt(STATE['target'])}",
        f"Token      {STATE['token']}",
        f"Perlu ck   {need_names()}",
        f"Tasks      OK {STATE['ok']} · GAGAL {STATE['fail']} · TUNGGU {STATE['skip']}",
        f"Claimable  {STATE['claimable']} · Claimed {STATE['claimed']}",
        f"Check-in   {STATE['checkin_days']} hari · pending {STATE['pending']}",
        f"Last act   {STATE['last_action']}",
        f"Error      {STATE['error']}",
        f"Uptime     {fmt_left(time.time() - started)}",
    ]


def log_rows(n: int) -> list:
    rows = []
    for line in list(LOGS)[-n:]:
        if line.startswith("[") and "]" in line:
            ts, msg = line[1:].split("]", 1)
            part = ts.split(" ")[1] if " " in ts else ts
            rows.append(f"{part} {msg.strip()}")
        else:
            rows.append(line)
    while len(rows) < n:
        rows.insert(0, "")
    return rows


def render(args, cookie: str, started: float, note: str = "") -> None:
    w = _w()
    srows = status_rows(cookie, started)
    if w >= 104:
        lw = 46
        rw = max(48, min(w - 50, 76))
        body = hstack(box("SYSTEM DASHBOARD", srows, lw),
                      box("LIVE ACTIVITY LOGS", log_rows(len(srows)), rw))
        cw = lw + 2 + rw
    else:
        lw = max(30, w - 2)
        body = (box("SYSTEM DASHBOARD", srows, lw) + [""]
                + box("LIVE ACTIVITY LOGS", log_rows(8), lw))
        cw = lw
    lines = BANNER.strip("\n").splitlines() + [""] + body + [""]
    if len(ACCTS) > 1:
        lines += box("ACCOUNTS (multi)", account_rows(), cw) + [""]
    lines += box("AUTOMATION CONTROL", MENU, cw)
    hint = "Tekan angka untuk aksi · q / 0 = keluar · log real-time"
    if note:
        hint = note + "  ·  " + hint
    lines.append(fit(hint, max(cw, 20)))
    sys.stdout.write("\033[H\033[2J" + "\n".join(lines) + "\n")
    sys.stdout.flush()


def read_key(timeout: float = 0.6) -> str:
    try:
        r, _, _ = select.select([sys.stdin], [], [], timeout)
    except (OSError, ValueError):
        return ""
    if not r:
        return ""
    try:
        return sys.stdin.read(1)
    except (OSError, ValueError):
        return ""


def wait_enter() -> None:
    while True:
        if read_key(0.5) in ("\r", "\n", " "):
            return


def show_logs() -> None:
    while True:
        sys.stdout.write("\033[H\033[2J")
        print("LIVE LOGS (40 baris terakhir) — ENTER = kembali, r = muat ulang\n")
        for line in list(LOGS)[-40:]:
            print(line)
        if read_key(0.5) in ("r", "R"):
            continue
        return


def show_config(args, accounts: list) -> None:
    sys.stdout.write("\033[H\033[2J")
    print("PROJECT CONFIG\n")
    print(f"  .env           {ENV_FILE}")
    print(f"  Jumlah akun    {len(accounts)}")
    for a in accounts:
        c = a["cookie"]
        masked = (c[:6] + "..." + c[-4:]) if len(c) > 12 else "***"
        print(f"    - {a['name']:<10} {masked}")
    print(f"  Cookie mati    {cfg('DHORSE_COOKIE_EXPIRES') or '-'}")
    print(f"  MIN_CLAIM      {args.min_claim}")
    print(f"  INTERVAL       {args.interval} detik")
    print(f"  Check-in       {'OFF' if args.no_checkin else 'ON'}")
    print(f"  Treasure       {'OFF' if args.no_treasure else 'ON'}")
    print(f"  Dry-run        {'YA' if args.dry_run else 'tidak'}")
    print(f"  Log file       {LOG_FILE}")
    print("\nENTER = kembali")
    wait_enter()


def bot_loop(args, accounts: list, lo: float, hi: float,
             stop: threading.Event | None = None,
             kick: threading.Event | None = None) -> int:
    """Siklus check-in + claim untuk semua akun, bergiliran."""
    stop = stop or threading.Event()
    started = time.time()
    sessions = {a["name"]: make_session(a["cookie"]) for a in accounts}
    total = len(accounts)
    while not stop.is_set():
        waits = []
        live = 0
        reload_env()
        for i, a in enumerate(accounts):
            if stop.is_set():
                break
            name = a["name"]
            changed = refresh_cookie(a, sessions)
            if ACCTS.get(name, {}).get("dead") and not changed:
                # cookie belum diganti: lewati tanpa memanggil API
                STATE["acct_name"] = name
                STATE["acct_index"] = i + 1
                STATE["acct_total"] = total
                continue
            state_restore(ACCTS.get(name) or blank_state())
            STATE["acct_name"] = name
            STATE["acct_index"] = i + 1
            STATE["acct_total"] = total
            if total > 1:
                log(f"── Akun {i + 1}/{total} · {name}")
            if not STATE["ui"]:
                show_token(a["cookie"], started, loud=True)
            target = pick_target(args.min_claim)
            STATE["target"] = target
            if lo != hi:
                log(f"Target siklus ini: {fmt(target)} Horseshoes.")
            st = run_cycle(sessions[name], not args.dry_run, target,
                           not args.no_checkin, not args.no_treasure)
            snap = state_snapshot()
            if st is None:
                snap["dead"] = True
                ACCTS[name] = snap
                mark_dead(name, STATE.get("error") or "sesi mati")
                if total > 1:
                    log(f"[{name}] dilewati: sesi mati / blocker. Lanjut akun lain.")
                continue
            snap["dead"] = False
            ACCTS[name] = snap
            mark_live(name)
            live += 1
            show_token(a["cookie"], started)
            waits.append(sleep_seconds(st, args.interval))
        if stop.is_set():
            break
        if args.once and not args.loop:
            STATE["status"] = "STOPPED"
            return 0 if live else 2
        if live == 0 and not waits:
            # semua akun perlu cookie baru: tunggu, jangan matikan bot
            s = min(args.interval, 60)
            log(f"Semua akun perlu cookie baru. Bot cek lagi dalam {s} detik. "
                "Ganti cookie: termux-clipboard-get | python set_cookie.py --as N")
            if kick is not None:
                if kick.wait(s):
                    kick.clear()
                continue
            if stop.wait(s):
                break
            continue
        s = min(waits) if waits else args.interval
        log(f"⏳ Cek lagi dalam {s} detik ...")
        if kick is not None:
            if kick.wait(s):
                kick.clear()
                continue
        elif stop.wait(s):
            break
    return 0


def run_dashboard(args, accounts: list, lo: float, hi: float) -> int:
    import termios
    import tty

    STATE["ui"] = True
    started = time.time()
    stop = threading.Event()
    kick = threading.Event()
    worker = None

    def _work() -> None:
        STATE["status"] = "RUNNING"
        rc = bot_loop(args, accounts, lo, hi, stop, kick)
        STATE["status"] = "STOPPED"
        if rc == 2:
            log("Bot berhenti: sesi/blocker. Perbaiki lalu tekan [1].")

    def launch() -> str:
        nonlocal worker
        if worker and worker.is_alive():
            return "Bot sudah jalan"
        stop.clear()
        worker = threading.Thread(target=_work, daemon=True)
        worker.start()
        return "Bot dimulai"

    def halt() -> bool:
        if worker and worker.is_alive():
            stop.set()
            worker.join(timeout=3)
            return True
        return False

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    note = launch()
    try:
        tty.setcbreak(fd)
        while True:
            render(args, accounts[0]["cookie"], started, note)
            note = ""
            key = read_key(0.6)
            if key in ("0", "q", "Q", "\x03"):
                halt()
                break
            if key == "1":
                note = launch()
            elif key == "2":
                note = "Bot dihentikan" if halt() else "Bot sudah stop"
            elif key == "3":
                halt()
                note = launch() + " (restart)"
            elif key == "4":
                kick.set()
                note = "Cek status dipaksa"
            elif key == "5":
                show_logs()
            elif key == "6":
                show_config(args, accounts)
            elif key == "7":
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
                added = prompt_add(accounts)
                if added:
                    halt()
                    accounts[:] = load_accounts(args.account)
                    note = launch() + f" · {added} akun ditambah"
                else:
                    note = "Tidak ada akun ditambah"
                tty.setcbreak(fd)
    except KeyboardInterrupt:
        halt()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        STATE["ui"] = False
        stop.set()
        print("Keluar.")
    return 0


def main() -> int:
    load_env_file()

    ap = argparse.ArgumentParser(description="DarkHorse Genesis auto-claim")
    ap.add_argument("--once", action="store_true",
                    help="satu siklus saja, lalu berhenti")
    ap.add_argument("--loop", action="store_true",
                    help="jalan terus (default kalau tanpa --once)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-claim", default=cfg("MIN_CLAIM", "1"),
                    help="target claim: '1' (default), atau rentang '2-5'")
    ap.add_argument("--interval", type=int, default=int(cfg("INTERVAL", "300") or 300),
                    help="jeda polling detik (default 300)")
    ap.add_argument("--no-checkin", action="store_true")
    ap.add_argument("--no-treasure", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--login", action="store_true",
                    help="buka browser untuk login X dulu, lalu jalan")
    ap.add_argument("--no-ui", action="store_true",
                    help="log biasa tanpa dashboard (untuk nohup / cron)")
    ap.add_argument("--account", default=None,
                    help="jalankan satu akun saja, mis. --account 2")
    ap.add_argument("--add", action="store_true",
                    help="tanya jumlah akun, lalu tempel cookie (tanpa .env)")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    if args.login:
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        log("Buka browser untuk login X ...")
        rc = subprocess.call([sys.executable, os.path.join(here, "login.py")])
        if rc != 0:
            log("Login gagal atau dibatalkan.")
            return 1

    if args.add:
        prompt_add(load_accounts())

    accounts = load_accounts(args.account)
    if not accounts:
        print("Cookie belum ada. Isi DHORSE_COOKIE di file .env,")
        print("atau jalankan: python set_cookie.py")
        print("Multi akun: DHORSE_COOKIE_2=... , DHORSE_COOKIE_3=... , atau")
        print("  termux-clipboard-get | python set_cookie.py --as akun2")
        print("Atau: python dhorse_claim.py --add  (tanya jumlah akun, lalu tempel)")
        return 1

    lo, hi = parse_min_claim(args.min_claim)
    atur = f"acak {fmt(lo)}-{fmt(hi)}" if lo != hi else fmt(lo)
    STATE["target"] = pick_target(args.min_claim)
    nama = ", ".join(a["name"] for a in accounts)
    log(f"Mulai. {len(accounts)} akun ({nama}). Target claim: {atur}. "
        f"Jeda cek: {args.interval} detik.")
    if args.dry_run:
        log("Mode DRY-RUN: tidak ada claim sungguhan.")

    interactive = (not args.no_ui and os.name == "posix"
                   and sys.stdin.isatty() and sys.stdout.isatty())
    if interactive:
        try:
            import termios  # noqa: F401
            import tty  # noqa: F401
        except ImportError:
            interactive = False
    if interactive:
        return run_dashboard(args, accounts, lo, hi)

    STATE["status"] = "RUNNING"
    rc = bot_loop(args, accounts, lo, hi)
    STATE["status"] = "STOPPED"
    return rc


if __name__ == "__main__":
    sys.exit(main())
