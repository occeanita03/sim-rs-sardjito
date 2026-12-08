# SIM RS Sardjito (Supabase)

Proyek ini dihasilkan oleh `build.py`. Seluruh data contoh adalah fiktif.
Jangan memasukkan data pasien nyata sebelum ada persetujuan RS, kajian keamanan,
dan kepatuhan terhadap UU PDP serta aturan rekam medis elektronik.

## Langkah

1. Buat proyek di https://supabase.com lalu salin Project URL dan anon/publishable key
   (Project Settings > API). Jangan pernah memakai service_role / secret key di web.
2. Jalankan skema: buka SQL Editor, tempel isi `supabase/migrations/20260101000000_init_sim_rs_sardjito.sql`, lalu Run.
   Alternatif dengan Supabase CLI: `supabase link` lalu `supabase db push`.
3. (Opsional, pengembangan) jalankan `supabase/seed.sql` di SQL Editor untuk data contoh.
4. Isi konfigurasi web: `python build.py --supabase-url URL --anon-key KUNCI`
   (atau ubah `web/config.js`).
5. Coba lokal: `python -m http.server 8080 -d web` lalu buka http://localhost:8080
6. Daftar dari halaman login. Akun pertama otomatis menjadi admin; akun berikutnya
   berstatus "menunggu" sampai admin menetapkan peran di menu Pengguna.
7. Setelah akun staf dibuat, matikan pendaftaran publik di Authentication (pengaturan
   sign in/providers), lalu tambah staf lewat Authentication > Users.
8. Deploy folder `web/` ke Netlify, Vercel, Cloudflare Pages, atau GitHub Pages.
   Supabase Storage tidak menyajikan HTML sebagai halaman web, jadi hosting statis
   dipisah dari Supabase. Setelah deploy, isi Site URL di Authentication > URL Configuration.

## Isi

- `supabase/migrations/20260101000000_init_sim_rs_sardjito.sql` : tabel, trigger, view, RLS, audit
- `supabase/seed.sql` : data dummy (aman dijalankan ulang, mengosongkan tabel bisnis)
- `web/` : aplikasi statis (supabase-js dari CDN, tanpa build step)
