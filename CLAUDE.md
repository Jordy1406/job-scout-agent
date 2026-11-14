# CLAUDE.md — job-scout-agent (P7)

## KONTEKS
Repo ini bagian dari portofolio AI Quality Engineer milik Jordy (sementara di akun GitHub `Jordy1406`; target org
`finassist-quality`). Berbeda dari P1–P6, target repo ini bukan FinAssist ID: ini agent untuk pencarian kerja Jordy
sendiri, dan hasilnya dipakai di `00-hub/AI_Quality_Career_Tracker.xlsx` (sheet Jobs_Remote).

- **Repo ini:** P7 — Job Scout Agent.
- **Tujuan:** agent menerima teks/URL lowongan publik yang JORDY berikan, mengekstrak field sesuai kolom Jobs_Remote,
  memberi skill match 1–5 berdasarkan proyek & skill Jordy, dan menulis CSV yang bisa diimpor ke tracker.
- **MINIMUM:** output JSON tervalidasi Pydantic, deteksi duplikat link, log alasan skor; eval vs 30 skor manual Jordy.
- **Batasan:** tanpa scraping situs yang melarang (robots.txt dicek; default = teks yang ditempel Jordy).
- **Target kerja Jordy:** remote, minimal Rp18 juta/bulan (≈ USD 1.000; Settings!B6 di tracker).
- **Budget:** Rp0 — model lokal Ollama (`llama3.2:3b`), tanpa API berbayar.

## STACK
Python 3.12, Pydantic, httpx, openpyxl (baca Settings & link dari tracker), PyYAML (profil), pytest. Ollama lokal.

## CARA RUN
Lihat README.

## ATURAN
- Jelaskan rencana dulu, tunggu persetujuan, baru tulis kode. (Rencana P7 disetujui Jordy 2026-11-14.)
- 1 sesi = 1 fitur = 1 commit/PR kecil. Pesan commit format Conventional Commits.
- Kerjakan MINIMUM dulu; STRETCH hanya jika diminta.
- Jangan tambah dependency tanpa alasan; catat di README jika menambah.
- Data hanya publik atau fiktif. Rahasia hanya di `.env`. Lowongan nyata di `inbox/` TIDAK di-commit (gitignored).
- Tidak pernah melamar/mengirim apa pun atas nama Jordy; output hanya CSV untuk direview.
- Yang bisa dihitung pasti (gaji, skor, duplikat) dihitung dengan kode; model hanya membaca teks.
- Skor manual untuk eval (P7-03) dibuat Jordy, bukan Claude.
