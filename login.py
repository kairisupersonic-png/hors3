#!/usr/bin/env python
"""
Login sekali untuk bot DarkHorse Genesis.

Buka jendela browser, klik "Connect with X", selesaikan login X.
Sesudah itu script menyimpan cookie sesi ke session/cookie.txt.

Pakai:
    python login.py

Cookie = kredensial akun. Jangan dibagikan, jangan di-commit.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SESSION_DIR = os.path.join(HERE, "session")
COOKIE_FILE = os.path.join(SESSION_DIR, "cookie.txt")
MINE_URL = "https://genesis.dhorse.fun/mine"


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright belum terpasang. Jalankan:")
        print("  pip install -r requirements.txt && playwright install chromium")
        return 1

    os.makedirs(SESSION_DIR, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=["--no-first-run"])
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto(MINE_URL, wait_until="domcontentloaded", timeout=60000)
        print("=" * 62)
        print("1. Klik 'Connect with X' di jendela browser.")
        print("2. Selesaikan login X kamu.")
        print("3. Tunggu sampai halaman /mine menampilkan Power / Claimable.")
        print("4. Kembali ke sini dan tekan ENTER.")
        print("=" * 62)
        try:
            input("Tekan ENTER setelah login berhasil... ")
        except EOFError:
            pass

        try:
            text = page.inner_text("body").lower()
            if "sign in with x first" in text:
                print("PERINGATAN: halaman masih minta sign in. Login mungkin gagal.")
        except Exception as e:
            print(f"Tidak bisa membaca halaman terakhir: {e}")

        cookies = [c for c in ctx.cookies() if "dhorse.fun" in (c.get("domain") or "")]
        browser.close()

    if not cookies:
        print("Tidak ada cookie dhorse.fun. Login dulu, lalu ulangi.")
        return 1

    header = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
    with open(COOKIE_FILE, "w", encoding="utf-8") as f:
        f.write(header + "\n")
    try:
        os.chmod(COOKIE_FILE, 0o600)
    except OSError:
        pass

    names = ", ".join(sorted({c["name"] for c in cookies}))
    print(f"OK: {len(cookies)} cookie disimpan ke session/cookie.txt")
    print(f"Nama cookie: {names}")
    print("Uji bot:  python dhorse_claim.py --once --dry-run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
