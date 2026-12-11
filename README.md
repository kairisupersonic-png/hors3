# DarkHorse Genesis — Bot Auto Claim

Bot untuk `genesis.dhorse.fun/mine`. Reward mining hangus di akhir tiap
ronde (72 blok BTC, ±12 jam) kalau tidak di-Claim. Bot memanggil API
resmi situs dengan cookie sesi login X kamu.

Bot juga: daily check-in (+20) dan Claim all pending di halaman Treasure.

## Cara cepat (Termux)

```bash
unzip dhorse-termux.zip -d dhorse
cd dhorse
pip install -r requirements-termux.txt
termux-clipboard-get | python set_cookie.py   # sekali saja
python dhorse_claim.py
```

Itu saja. Cookie ditulis ke `.env` oleh `set_cookie.py`, lalu bot langsung
jalan. Perintah `python dhorse_claim.py` cukup dijalankan **sekali**.

**Bot tidak nyala sendiri.** Setelah dijalankan, bot jalan otomatis terus:

1. Cek akun (`/api/me`).
2. Daily check-in kalau belum.
3. Claim di angka 1.
4. Tunggu `INTERVAL` detik.
5. Cek lagi, claim lagi. Ulang sampai kamu tekan `0`.

Kalau Termux atau HP dimatikan, bot ikut berhenti. Jalankan lagi dengan
perintah yang sama.

## Pasang

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Di Termux cukup `pip install -r requirements-termux.txt` (tanpa Playwright).

## Isi .env (cukup sekali)

Yang **wajib hanya cookie**. Baris lain sudah punya default, biarkan apa
adanya.

Cara otomatis (dianjurkan, cookie diperiksa dulu ke `/api/me`):

```bash
cp .env.example .env
termux-clipboard-get | python set_cookie.py
```

Cara manual: `cp .env.example .env`, lalu buka `nano .env` dan isi satu
baris cookie. Contoh isi `.env` yang sudah benar:

```bash
DHORSE_COOKIE="a=b; c=d"   # WAJIB: satu baris Header String
DHORSE_COOKIE_EXPIRES=     # opsional: kapan cookie mati
MIN_CLAIM=1                # opsional: claim begitu ada 1 Horseshoes
INTERVAL=300               # opsional: jeda cek status (detik)
```

Cookie ada di `.env` (`DHORSE_COOKIE=...`) dan `session/cookie.txt`.
Keduanya masuk `.gitignore`. File `.env` diberi mode 600.

Target `1` = selalu claim di angka 1. Kalau mau menunggu lebih besar,
ganti jadi `3`, atau rentang acak `2-5`.

Setelah `.env` berisi cookie, jalankan bot sekali:

```bash
python dhorse_claim.py
```

Bot tidak nyala sendiri. Setelah dijalankan, bot jalan otomatis dan tidak
berhenti sampai kamu tekan `0` atau cookie mati.

## Multi akun

Satu bot bisa claim beberapa akun sekaligus. Tambah cookie per akun di
`.env`:

```bash
DHORSE_COOKIE="a=b; c=d"        # akun main
DHORSE_COOKIE_2="a=b; c=d"      # akun 2
DHORSE_COOKIE_3="a=b; c=d"      # akun 3
```

Atau isi otomatis per akun (cookie diperiksa dulu ke `/api/me`):

```bash
termux-clipboard-get | python set_cookie.py --as 2
termux-clipboard-get | python set_cookie.py --as 3
```

Perintah itu menulis `DHORSE_COOKIE_2` di `.env` dan
`session/cookie_2.txt`. Jadi kamu bisa tambah akun cuma dengan mengubah
isi clipboard, tanpa edit file.

Saat jalan, bot claim akun 1, lalu akun 2, dan seterusnya, lalu tidur
sekali. Panel menampilkan kotak `ACCOUNTS (multi)`: handle, jumlah claim
berhasil/gagal, dan sisa umur token tiap akun. Log tiap baris tetap
menyebut nama akun.

Kalau satu akun mati (cookie kedaluwarsa), akun lain tetap jalan. Ganti
cookie akun itu saja:

```bash
termux-clipboard-get | python set_cookie.py --as 2
```

Cookie baru langsung dipakai bot. Tidak perlu restart dan tidak perlu
hentikan panel. Bot memeriksa file cookie tiap giliran akun (dan `.env`
tiap putaran). Saat file berubah, akun itu hidup lagi dan lanjut claim.
File `session/` dan `.env`: yang paling baru diubah yang dipakai.

Kalau **semua** akun mati, bot tidak keluar. Bot menunggu dan mengecek
tiap 60 detik, jadi begitu kamu tempel satu cookie baru, akun itu langsung
jalan lagi. Akun mati tidak dipanggil ke API, jadi tidak ada 401 berulang.

Jalankan satu akun saja (tanpa mengubah `.env`):

```bash
python dhorse_claim.py --account 2
```

### Tambah akun tanpa buka `.env`

Bot bisa menanyakan jumlah akun, lalu kamu tempel cookie langsung:

```bash
python dhorse_claim.py --add
```

Contoh layar:

```
TAMBAH AKUN — cookie disimpan di session/, .env tidak diubah.
Mau tambah berapa akun? [1] 2

Akun 1/2
Nama akun [2]:
Tempel cookie (Header String atau JSON Cookie-Editor),
lalu tekan ENTER di baris kosong:
OK: @akun2 sebagai akun '2' · token sisa 2 hari 4 jam
Disimpan: session/cookie_2.txt

Akun 2/2
Nama akun [3]:
...
2 akun siap. Bot sekarang memakai 3 akun.
```

Saat panel sudah jalan, tekan `[7]` untuk menu yang sama. Bot menghentikan
siklus, menambah akun, lalu jalan lagi. Cookie ditulis ke
`session/cookie_<nama>.txt` (mode 600). File `.env` tidak disentuh.

Cookie diperiksa dulu ke `/api/me`. Cookie yang ditolak tidak disimpan.
Cookie kembar juga dilewati, jadi tidak ada akun dobel.

## Notifikasi cookie mati

Saat cookie satu akun mati (HTTP 401, `FROZEN`, atau tanggal token lewat),
bot:

1. Menulis baris ke `perlu_cookie.txt`: `nama · waktu · alasan`.
2. Menampilkan `🔔 [nama] perlu cookie baru` di log dan panel
   (baris `Perlu ck`).
3. Mengirim notifikasi Android lewat `termux-notification`, kalau
   terpasang.

Notifikasi hanya dikirim sekali per akun, tidak tiap siklus. Tanda dihapus
otomatis begitu akun itu bisa jalan lagi (cookie baru terdeteksi).

Pakai notifikasi di Termux:

```bash
pkg install termux-api
# pasang juga app Termux:API dari F-Droid, lalu izinkan notifikasi
```

Lihat akun yang perlu cookie:

```bash
cat perlu_cookie.txt
```

File ini masuk `.gitignore`. Kalau `termux-api` tidak ada, bot tetap
menulis file itu dan log; tidak ada yang gagal.

### Kenapa tetap pakai cookie, bukan username + password

Login X tidak bisa dilakukan bot. Halaman login X butuh Turnstile/captcha,
verifikasi email, dan 2FA. Situs dhorse.fun sendiri hanya percaya cookie
sesi X, bukan password. Jadi bot tidak bisa login sendiri, dan cookie tetap
perlu diganti saat mati. Yang bisa dilakukan bot: memberi tahu lebih awal
(baris `Token`), lalu tetap jalan untuk akun lain.

## Jalan

```bash
python dhorse_claim.py            # cukup sekali, lalu jalan terus otomatis
python dhorse_claim.py --once     # satu siklus saja
python dhorse_claim.py --dry-run  # tidak claim, hanya lapor
```

Tanpa `--once`, bot tidak berhenti. Tiap siklus:

1. `GET /api/me` — cek sesi, hari check-in, pending.
2. Check-in kalau `checkinToday` masih false.
3. Claim all pending kalau ada dan email sudah terikat.
4. `GET /api/mining/status` — baca claimable.
5. Kalau claimable ≥ target (default 1), `POST /api/mining/claim`.
6. Tidur `INTERVAL` detik (60 detik saat sisa ≤ 6 blok), ulangi.

Contoh log:

```
[2026-12-10 14:20:01 WIB] Mulai. Target claim: 1. Jeda cek: 300 detik.
[2026-12-10 14:20:01 WIB] TOKEN: sisa 2 hari 4 jam (habis 2026-12-12 18:20 WIB) · sesi jalan 0 menit
[2026-12-10 14:20:02 WIB] Akun @kamu · check-in 3 hari · pending 20
[2026-12-10 14:20:02 WIB] CLAIMABLE 0.42 · CLAIMED 1.2 · sisa ronde ~214 menit · power 51
[2026-12-10 14:20:02 WIB] Belum mencapai target 1. Menunggu.
```

### Info token di layar

Setiap siklus bot mencetak sisa umur sesi. Kalau cookie berisi JWT
dengan klaim `exp`, barisnya seperti di atas. Kalau situs memakai sesi
server tanpa tanggal, bot menulis `TOKEN: cookie tidak memuat tanggal
kedaluwarsa` dan tetap jalan: bot berhenti sendiri dengan `SESI_MATI`
saat API menjawab 401.

Bila sisa token ≤ 6 jam, muncul peringatan `⚠ TOKEN ... SIAPKAN COOKIE
BARU`. Kalau kamu tahu tanggal matinya, isi `DHORSE_COOKIE_EXPIRES`
di `.env` (format `2026-12-12 18:20`).

## Dashboard (layar kontrol)

Saat dijalankan di terminal, bot langsung menampilkan panel:

```
+-- SYSTEM DASHBOARD ------------------------+  +-- LIVE ACTIVITY LOGS -----+
| Project    dhorse-claim                    |  | 21:40:02 Akun @kamu ...   |
| Website    genesis.dhorse.fun/mine         |  | 21:40:02 CLAIMABLE 0.82   |
| Bot        RUNNING                         |  |                           |
| Target     claim >= 1                      |  |                           |
| Token      sisa 2 hari 4 jam               |  |                           |
| Tasks      OK 4 · GAGAL 0 · TUNGGU 10      |  |                           |
+--------------------------------------------+  +---------------------------+
+-- AUTOMATION CONTROL ------------------------------------------------+
| [1] START BOT   [2] STOP BOT   [3] RESTART BOT                     |
| [4] CHECK STATUS   [5] VIEW LIVE LOGS                              |
| [6] PROJECT CONFIG   [0] EXIT                                      |
+--------------------------------------------------------------------+
```

Tombol: `1` jalan, `2` stop, `3` restart, `4` paksa cek status
sekarang, `5` lihat 40 log terakhir, `6` lihat konfigurasi, `7` tambah
akun (tempel cookie), `0` atau `q` keluar. Panel menyesuaikan lebar layar (Termux sempit = ditumpuk).
Semua fungsi lama tetap ada. Log tetap disimpan ke `runs.log`.

Jaga di background (tanpa panel, karena tidak ada terminal):

```bash
nohup python dhorse_claim.py --no-ui > /dev/null 2>&1 &
```

Log: layar + `runs.log`.

## Opsi

| Flag | Arti |
|---|---|
| `--min-claim 1` | target claim: angka tunggal atau rentang acak `2-5` (default dari `MIN_CLAIM`) |
| `--interval 300` | jeda polling detik (rapat ke 60 dtk saat sisa ≤ 6 blok) |
| `--once` | satu siklus (check-in + claim) lalu berhenti |
| `--dry-run` | tidak claim, hanya lapor |
| `--no-checkin` | matikan daily check-in |
| `--no-treasure` | matikan Claim all pending |
| `--no-ui` | matikan dashboard, pakai log biasa (untuk `nohup` / cron) |
| `--account 2` | jalankan satu akun saja (default: semua akun) |
| `--add` | tanya jumlah akun, lalu tempel cookie (tanpa `.env`) |
| `--login` | buka browser untuk login X dulu, lalu jalan |
| `--selftest` | uji logika tanpa jaringan |

Urutan baca konfigurasi: argumen CLI → `.env` → `session/cookie.txt` →
environment sistem.

## Termux (Android)

Playwright tidak jalan di Termux. Pakai cara cookie:

```bash
pkg update && pkg install python termux-api unzip
pip install -r requirements-termux.txt
```

Ambil cookie di browser HP dengan **Kiwi Browser** + ekstensi
**Cookie-Editor**:

1. Buka `genesis.dhorse.fun` di Kiwi, login dengan X.
2. Cookie-Editor → **Export** → **Header String** (JSON juga bisa).
   Ambil semua cookie domain `genesis.dhorse.fun`, bukan `ct0` atau
   `auth_token` (itu cookie `x.com`).
3. Di Termux:

```bash
termux-clipboard-get | python set_cookie.py
python set_cookie.py --as 2        # akun tambahan, ulangi sesuai jumlah akun
python dhorse_claim.py            # atau: python dhorse_claim.py --add
```

Jangan biarkan Android mematikan bot:

```bash
termux-wake-lock
python dhorse_claim.py            # panel kontrol
# atau tanpa panel:
nohup python dhorse_claim.py --no-ui > /dev/null 2>&1 &
```

Kalau `python` tidak dikenali, pakai `python3`.

## Di PC: login X otomatis

```bash
playwright install chromium
python dhorse_claim.py --login
```

Browser terbuka. Klik **Connect with X**, selesaikan login, tunggu `/mine`
tampil, tekan ENTER. Cookie disimpan, bot langsung jalan.

## Pagar aman

- Bot hanya memanggil endpoint mining, check-in, Claim all, dan `/api/me`.
- Tidak pernah: connect wallet, sign, approve, mint, buy, send.
- Cookie = kredensial akun. Jangan kirim ke siapa pun.
- `SESI_MATI` (401): cookie kedaluwarsa. Isi ulang dengan `set_cookie.py`.
- `FROZEN`: bot berhenti dan lapor.
