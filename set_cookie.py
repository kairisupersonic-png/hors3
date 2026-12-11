#!/usr/bin/env python
"""
Simpan cookie sesi DarkHorse tanpa browser (cocok untuk Termux).

Dua cara ambil cookie di HP:
A. Kiwi Browser + ekstensi "Cookie-Editor":
   1. Login genesis.dhorse.fun dengan X di Kiwi.
   2. Buka Cookie-Editor -> Export -> pilih "Header String" (atau JSON).
   3. Salin, lalu jalankan:  termux-clipboard-get | python set_cookie.py
B. Salin header "Cookie" dari DevTools (PC / Kiwi).

Script menerima tiga bentuk: header string, JSON Cookie-Editor, atau
format Netscape. Cookie diperiksa ke GET /api/me dulu. Cookie yang
ditolak tidak disimpan.
"""
import json
import os
import sys

import requests

BASE = "https://genesis.dhorse.fun"
HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_DIR = os.path.join(HERE, "session")
COOKIE_FILE = os.path.join(SESSION_DIR, "cookie.txt")
ENV_FILE = os.path.join(HERE, ".env")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def read_input() -> str:
    """Baca satu baris, atau seluruh pipa/multibaris (JSON)."""
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()

    print("Tempel cookie (header string atau JSON Cookie-Editor),")
    print("lalu tekan ENTER dua kali:")
    lines = []
    while True:
        try:
            line = input("> ")
        except EOFError:
            break
        if not line.strip() and lines:
            break
        lines.append(line)
        text = "\n".join(lines).strip()
        if not text.startswith(("[", "{")):
            break  # header string: satu baris cukup
        try:
            json.loads(text)
            break
        except ValueError:
            continue
    return "\n".join(lines).strip()


def to_header(raw: str) -> str:
    """Ubah header string / JSON / Netscape jadi 'a=b; c=d'."""
    raw = raw.strip().strip('"').strip("'")
    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()

    if raw.startswith(("[", "{")):
        data = json.loads(raw)
        if isinstance(data, dict):
            data = data.get("cookies") or [data]
        pairs = []
        for c in data:
            if not isinstance(c, dict):
                continue
            name, value = c.get("name"), c.get("value")
            domain = str(c.get("domain", ""))
            if name and domain and "dhorse.fun" not in domain:
                continue
            if name:
                pairs.append(f"{name}={value}")
        return "; ".join(pairs)

    if "\t" in raw:  # format Netscape cookies.txt
        pairs = []
        for line in raw.splitlines():
            if line.startswith("#") or not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) >= 7:
                pairs.append(f"{parts[5]}={parts[6]}")
        return "; ".join(pairs)

    return " ".join(raw.split())


def arg_value(flag: str, default=None):
    """Ambil nilai flag sederhana: --as akun2 atau --as=akun2."""
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return default


def save_env(header: str, path: str = ENV_FILE,
             key: str = "DHORSE_COOKIE") -> None:
    """Tulis satu baris cookie ke .env, baris lain dipertahankan."""
    lines = []
    replaced = False
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith(key + "="):
            lines[i] = f'{key}="{header}"'
            replaced = True
            break
    if not replaced:
        lines.append(f'{key}="{header}"')
    if not any(l.strip().startswith("MIN_CLAIM=") for l in lines):
        lines.append("MIN_CLAIM=1")
    if not any(l.strip().startswith("INTERVAL=") for l in lines):
        lines.append("INTERVAL=300")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def main() -> int:
    try:
        header = to_header(read_input())
    except ValueError:
        print("Tidak bisa membaca JSON. Salin ulang dari Cookie-Editor.")
        return 1
    if not header or "=" not in header:
        print("Cookie kosong atau tidak valid.")
        return 1

    as_name = "".join(ch for ch in (arg_value("--as") or "").strip().lower()
                      if ch.isalnum() or ch in "_-")
    if as_name == "main":
        as_name = ""

    if "--names" in sys.argv:
        names = [p.split("=", 1)[0] for p in header.split(";") if "=" in p]
        print(f"Jumlah cookie: {len(names)}")
        print("Nama cookie: " + ", ".join(names))
        return 0

    try:
        r = requests.get(BASE + "/api/me", timeout=20, headers={
            "User-Agent": UA,
            "Accept": "application/json",
            "Referer": BASE + "/",
            "Cookie": header,
        })
    except requests.RequestException as e:
        print(f"Gagal konek: {e}")
        return 1

    if r.status_code != 200:
        print(f"Cookie ditolak: HTTP {r.status_code} {r.text[:120]}")
        print("Login ulang di browser, lalu salin cookie yang baru.")
        return 1

    try:
        me = r.json()
    except ValueError:
        me = {}
    if not isinstance(me, dict) or not me.get("handle"):
        print("Jawaban /api/me tidak berisi handle. Cookie mungkin kurang.")
        return 1

    if as_name:
        cookie_file = os.path.join(SESSION_DIR, f"cookie_{as_name}.txt")
        env_key = "DHORSE_COOKIE_" + as_name.upper()
    else:
        cookie_file = COOKIE_FILE
        env_key = "DHORSE_COOKIE"

    os.makedirs(SESSION_DIR, exist_ok=True)
    with open(cookie_file, "w", encoding="utf-8") as f:
        f.write(header + "\n")
    try:
        os.chmod(cookie_file, 0o600)
    except OSError:
        pass

    save_env(header, key=env_key)

    label = as_name or "main"
    print(f"OK: login sebagai @{me.get('handle')} (akun: {label}).")
    print(f"Cookie disimpan di {cookie_file} dan {ENV_FILE}")
    print(f"({env_key}, chmod 600).")
    print("Jalan: python dhorse_claim.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
