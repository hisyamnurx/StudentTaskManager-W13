# Student Task Manager

Aplikasi web manajemen tugas kuliah untuk tugas mata kuliah Komputasi Awan dan Terdistribusi. Dibuat oleh kelompok **Assalam 5G** (IF-12-01 - Telkom University Purwokerto).

## Tech Stack
- **Frontend:** HTML, CSS, JavaScript vanilla (`public/`)
- **Backend:** Python Flask REST API (`app.py`, `backend/`)
- **Penyimpanan:** In-memory pakai Python `list` & `dict` (tanpa database)

## Fitur Utama
- Login (pakai email atau NIM), Register, Logout, dan proteksi halaman/API
- Dashboard ringkasan statistik tugas, completion rate, dan deadline terdekat
- CRUD Tasks + search, filter, sort deadline, dan indikator Overdue / Due Today
- CRUD Courses & Students + search, filter SKS, dan proteksi hapus kalau masih ada tugas aktif
- Halaman profil kelompok (`/team.html`) yang bisa diakses langsung tanpa login


## Struktur codebase

- `app.py` mengekspos aplikasi Flask untuk launcher lokal dan Vercel. `backend/` berisi API, autentikasi, validasi, dan seed data.
- `public/` berisi tujuh halaman, stylesheet, foto anggota, dan modul ES browser. `frontend/package.json` adalah metadata privat proyek JavaScript.
- `requirements.txt` mendeklarasikan Flask, itsdangerous, dan Werkzeug. `tests/test_api.py` adalah runner API lokal berbasis standard library.

Browser memuat `api.js`, `auth.js`, `layout.js`, `dashboard.js`, `tasks.js`, `courses.js`, `students.js`, dan `team.js` sebagai modul lokal. Kode memakai DOM, Fetch, URLSearchParams, JSON, dan sessionStorage. CSS Inter (400, 500, 600, 700) dimuat dari Google Fonts dengan fallback Arial lalu sans-serif. Aset profil disertakan di `public/assets/members/`. Tidak ada langkah npm atau build JavaScript.

## Menjalankan STM di PowerShell

Gunakan Python 3.13 untuk mereproduksi lingkungan pengujian lokal. Dari root repo:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe app.py
```

Buka `http://127.0.0.1:5000`. Gunakan **Register** untuk membuat akun lalu **Login** dengan email atau NIM dan password yang dipilih. Pada port alternatif bebas, jalankan Flask CLI dan buka origin yang sama di browser:

```powershell
.\.venv\Scripts\python.exe -m flask --app app run --host 127.0.0.1 --port 5055
```

### Environment proses

`.env.example` mendokumentasikan nama dan default. Menyalinnya saja tidak memasok environment ke proses STM. Set variabel di PowerShell sebelum menjalankan aplikasi, lalu restart proses untuk membaca perubahan startup.

- `SECRET_KEY` wajib di production dan Vercel. Lokal tanpa nilai memulai signing dengan key acak per proses. Masukkan nilai rahasia melalui environment proses atau pengelola konfigurasi yang berizin.
- `ALLOWED_ORIGINS` opsional, berisi origin HTTP(S) tepat dipisahkan koma. Nilai kosong cocok untuk UI/API same-origin. Jika menguji klien lintas origin, isi origin klien melalui `$env:ALLOWED_ORIGINS = Read-Host 'Origin klien'`. Nilai invalid menolak startup.
- `FLASK_ENV=production` mengaktifkan guard aplikasi untuk simulasi lokal. Pada Vercel, indikator platform sudah digunakan oleh guard. Kedua launcher langsung tetap berjalan pada loopback dengan debug nonaktif.

### Demo akademik lokal

Demo nonaktif secara default. Gunakan identitas fiktif serta password unik untuk demo lokal. Pada PowerShell 7, masukkan nilai langsung ke environment tanpa menaruhnya di source:

```powershell
$env:STM_DEMO_EMAIL = Read-Host 'Email sintetis demo'
$env:STM_DEMO_NIM = Read-Host 'NIM sintetis demo'
$env:STM_DEMO_PASSWORD = Read-Host 'Password demo' -MaskInput
$env:STM_DEMO_ENABLED = 'true'
.\.venv\Scripts\python.exe app.py
```

Login demo menerima email atau NIM tersebut. Konfigurasi demo aktif yang kosong atau invalid menggagalkan startup. Untuk mematikan demo, hentikan server, hapus variabel demo dari sesi PowerShell, dan mulai lagi:

```powershell
Remove-Item Env:STM_DEMO_ENABLED, Env:STM_DEMO_EMAIL, Env:STM_DEMO_NIM, Env:STM_DEMO_PASSWORD -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe app.py
```

## Pengujian dan batas operasional

Hentikan launcher lokal pada 5055/5056 sebelum menjalankan `.\.venv\Scripts\python.exe tests/test_api.py`. Runner membuat fixture sintetis per eksekusi dan menjalankan server loopback sendiri.

Data dan pencabutan sesi disimpan dalam memori per proses. Restart atau cold start bisa mengembalikan seed, dan pencabutan pada satu worker tidak menyebar ke worker lain. Sesi demo W13 hanya valid ketika identitas demo yang sama aktif. Token W12 tanpa penanda dapat tetap valid hingga TTL bila signing key dan salt sama.

Entrypoint `app.py`, `vercel.json`, routing, dan layout aset tetap mengikuti baseline. Kandidat diperiksa secara statis terhadap konfigurasi Vercel. Build/routing efektif Vercel masih belum diverifikasi pada platform.
