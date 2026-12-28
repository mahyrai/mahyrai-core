# Panduan Setup Deploy Production (`mahyr-server`)

Dokumen ini berisi langkah **1x setup awal** untuk menyambungkan tombol **Deploy Production** di Super-User CMS (`/admin#cicd`) ke mesin server **`mahyr-server`** melalui Tailscale + SSH.

> **Ringkasan Alur:**
> `PR → CI 7 stage hijau → Merge master → Deploy Staging (hijau) → Deploy Production (ketik DEPLOY)`
>
> Workflow yang dijalankan: [`.github/workflows/deploy-production.yml`](../.github/workflows/deploy-production.yml)
> Tahapan otomatis di `mahyr-server`: **`Validate secrets → Backup DB → Pull master → Restart service → Smoke check (/login HTTP 200)`**.
>
> **Promotion Gate:** Tombol **Deploy Production** terkunci (disabled + guard HTTP `409` di backend) sampai **Deploy Staging** berhasil untuk commit `master` terbaru.

---

## 1. Setup di Laptop Server (`mahyr-server`)

Jalankan perintah berikut di terminal `mahyr-server`:

### a. Buat SSH Deploy Key khusus GitHub Actions
Pastikan OpenSSH Server aktif (`sudo systemctl enable --now ssh` di Linux atau Remote Login aktif di macOS), lalu jalankan:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/mahyrai_prod_deploy -N "" -C "github-actions-prod"
cat ~/.ssh/mahyrai_prod_deploy.pub >> ~/.ssh/authorized_keys
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

### b. Catat nilai untuk GitHub Secrets
```bash
whoami                                       # -> PROD_SSH_USER
tailscale ip -4                              # -> PROD_SSH_HOST (contoh: 100.x.y.z)
cat ~/.ssh/mahyrai_prod_deploy               # -> PROD_SSH_KEY (salin penuh termasuk BEGIN..END)
systemctl --user status mahyrai-core.service # pastikan nama service & WorkingDirectory
```

> **Jangan pernah commit** private key `~/.ssh/mahyrai_prod_deploy` ke repository git.

### c. Pastikan kondisi repo & env server siap
1. Masuk ke folder repo (default yang dipakai workflow: `$HOME/mahyrai-core`).
2. Pastikan branch aktif adalah `master` dan tidak ada perubahan lokal kotor:
   ```bash
   git status
   git branch --show-current
   ```
3. Pastikan `.env.production` sudah tersedia di root folder repo server (tidak di-commit ke git):
   - `MAHYRAI_ENV=production`
   - `MAHYRAI_REQUIRE_AUTH=1`
   - `MAHYRAI_ADMIN_KEY=<random-panjang-khusus-production>`
4. Cek remote repository:
   ```bash
   git remote -v
   ```
   - Jika menggunakan `https://github.com/mahyrai/mahyrai-core.git` (repo public), `git pull --ff-only origin master` langsung berjalan tanpa token tambahan.
   - Jika repo diubah ke private atau memakai SSH remote, pastikan server sudah memiliki akses pull ke GitHub.

---

## 2. Setup di Tailscale Admin

Buka <https://login.tailscale.com/admin>:

1. **Access Controls (ACL):** pastikan `tag:ci` terdaftar di `tagOwners`:
   ```json
   "tagOwners": {
     "tag:ci": ["autogroup:admin"]
   }
   ```
2. **Settings → OAuth clients → Generate OAuth client:**
   - Centang scope **Devices → Core (Write)**.
   - Tambahkan tag **`tag:ci`**.
   - Simpan **Client ID** (`TS_OAUTH_CLIENT_ID`) dan **Client Secret** (`TS_OAUTH_SECRET`).

---

## 3. Tambah GitHub Repository Secrets

Buka **GitHub → `mahyrai/mahyrai-core` → Settings → Secrets and variables → Actions** (<https://github.com/mahyrai/mahyrai-core/settings/secrets/actions>), lalu tambahkan secret berikut:

| Secret | Wajib? | Isi |
|---|---|---|
| `TS_OAUTH_CLIENT_ID` | **Wajib** | OAuth Client ID dari Tailscale Admin |
| `TS_OAUTH_SECRET` | **Wajib** | OAuth Client Secret dari Tailscale Admin |
| `PROD_SSH_HOST` | **Wajib** | IP Tailscale `100.x.y.z` (hasil `tailscale ip -4` di `mahyr-server`) |
| `PROD_SSH_USER` | **Wajib** | Username SSH di `mahyr-server` (hasil `whoami`) |
| `PROD_SSH_KEY` | **Wajib** | Isi lengkap private key `~/.ssh/mahyrai_prod_deploy` |
| `PROD_APP_DIR` | Opsional | Path folder repo di server (default: `$HOME/mahyrai-core`) |
| `PROD_SERVICE` | Opsional | Nama service systemd user (default: `mahyrai-core.service`) |

> Selama 5 secret wajib belum lengkap, klik **Deploy Production** akan berhenti aman di tahap pertama (`Validate production secrets`) tanpa menyentuh `mahyr-server`.

---

## 4. Cara Rilis Harian & Lokasi Backup

1. Merge PR ke `master` (Branch Protection memastikan `unit-and-hygiene`, `self-e2e`, dan `build-check` hijau).
2. Buka **`/admin#cicd`** → klik **`Deploy Staging`** (tunggu hijau; tombol `Deploy Staging` otomatis disable dan `Deploy Production` aktif).
3. Klik **`Deploy Production`** → ketik **`DEPLOY`** → konfirmasi.
4. Pantau 4 titik stage **`Backup → Pull → Restart → Smoke`** sampai semua hijau.

### Backup & Rollback Cepat
- Setiap deploy otomatis menyimpan backup SQLite di `$APP_DIR/data/backups/testcases-YYYYMMDD-HHMMSS.db` (menjaga **14 backup terbaru**).
- Jika smoke check gagal, workflow otomatis menampilkan 40 baris terakhir `journalctl --user -u mahyrai-core.service`.
- Untuk rollback kode manual di `mahyr-server`:
  ```bash
  cd "$HOME/mahyrai-core"
  git log --oneline -n 5
  git reset --hard <commit-sebelumnya>
  systemctl --user restart mahyrai-core.service
  ```
- Backup `data/.data_key` di tempat aman (password manager); jika file ini hilang, nilai `test_vars` yang terenkripsi tidak bisa didekripsi.
