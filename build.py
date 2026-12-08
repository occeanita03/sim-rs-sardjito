#!/usr/bin/env python3
"""
build.py - generator SIM RS Sardjito di atas Supabase.

Mengubah pola SIM Simpan Pinjam KSU Tandangsari (Input-Process-Output, database
terpusat, dashboard, laporan, pendukung keputusan) menjadi SIM rumah sakit.

Menghasilkan folder (default ./dist):
  supabase/migrations/<ts>_init_sim_rs_sardjito.sql  skema, RLS, trigger, view
  supabase/seed.sql                                  data DUMMY untuk pengembangan
  web/index.html + web/config.js                     aplikasi web statis
  README.md                                          langkah menjalankan

Contoh:
  python build.py --supabase-url https://xxxx.supabase.co --anon-key sb_publishable_xxx
  python build.py --serve            # build lalu jalankan server lokal :8080

Hanya butuh Python 3.9+ (tanpa paket tambahan).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import re
import sys
import uuid
from pathlib import Path

APP_NAME = "SIM RS Sardjito"
MIGRATION_NAME = "20260101000000_init_sim_rs_sardjito.sql"

# --------------------------------------------------------------------------
# 1. Matriks hak akses (sumber tunggal untuk RLS di database)
# --------------------------------------------------------------------------
ROLES = ["admin", "pendaftaran", "dokter", "perawat", "farmasi", "kasir", "manajemen"]
ALL = ROLES

# tabel -> (peran yang boleh membaca, peran yang boleh menulis)
# hapus data selalu hanya admin.
ACCESS = {
    "poli": (ALL, ["admin"]),
    "dokter": (ALL, ["admin"]),
    "bangsal": (ALL, ["admin"]),
    "tempat_tidur": (ALL, ["admin", "perawat"]),
    "pasien": (ALL, ["admin", "pendaftaran"]),
    "kunjungan": (ALL, ["admin", "pendaftaran", "dokter", "perawat"]),
    "obat": (ALL, ["admin", "farmasi"]),
    "resep_item": (ALL, ["admin", "dokter", "farmasi"]),
    "tagihan": (["admin", "kasir", "manajemen", "pendaftaran"], ["admin", "kasir"]),
    "pembayaran": (["admin", "kasir", "manajemen"], ["admin", "kasir"]),
}
AUDITED = ["pasien", "kunjungan", "pembayaran", "profiles"]


def _arr(roles):
    return "array[" + ",".join(f"'{r}'" for r in roles) + "]::public.app_role[]"


def policies_sql() -> str:
    out = []
    for t, (rd, wr) in ACCESS.items():
        out.append(f"alter table public.{t} enable row level security;")
        out.append(
            f'create policy "{t}_select" on public.{t} for select to authenticated '
            f"using ((select public.has_role({_arr(rd)})));"
        )
        out.append(
            f'create policy "{t}_insert" on public.{t} for insert to authenticated '
            f"with check ((select public.has_role({_arr(wr)})));"
        )
        out.append(
            f'create policy "{t}_update" on public.{t} for update to authenticated '
            f"using ((select public.has_role({_arr(wr)}))) "
            f"with check ((select public.has_role({_arr(wr)})));"
        )
        out.append(
            f'create policy "{t}_delete" on public.{t} for delete to authenticated '
            f"using ((select public.has_role(array['admin']::public.app_role[])));"
        )
        out.append("")
    for t in AUDITED:
        out.append(
            f"create trigger audit_{t} after insert or update or delete on public.{t} "
            f"for each row execute function public.audit_trigger();"
        )
    return "\n".join(out)


# --------------------------------------------------------------------------
# 2. Skema database
# --------------------------------------------------------------------------
SCHEMA_SQL = r"""
-- SIM RS Sardjito - skema awal. Dihasilkan oleh build.py.
-- Seluruh tabel memakai Row Level Security. Jangan matikan RLS.

create type public.app_role as enum
  ('menunggu','admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen');
create type public.jenis_kunjungan as enum ('rawat_jalan','rawat_inap','igd');
create type public.status_kunjungan as enum ('terdaftar','dilayani','dirawat','selesai','batal');
create type public.status_tagihan as enum ('belum_bayar','sebagian','lunas');
create type public.penjamin_t as enum ('umum','bpjs','asuransi');
create type public.status_bed as enum ('tersedia','terisi','perawatan','maintenance');

create sequence public.seq_no_rm;
create sequence public.seq_no_kunjungan;

-- ---------- tabel ----------
create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text,
  nama text not null,
  role public.app_role not null default 'menunggu',
  created_at timestamptz not null default now()
);

create table public.poli (
  id uuid primary key default gen_random_uuid(),
  nama text not null unique
);

create table public.dokter (
  id uuid primary key default gen_random_uuid(),
  nama text not null,
  spesialis text,
  poli_id uuid references public.poli(id) on delete set null,
  aktif boolean not null default true
);

create table public.bangsal (
  id uuid primary key default gen_random_uuid(),
  nama text not null unique,
  kelas text not null
);

create table public.tempat_tidur (
  id uuid primary key default gen_random_uuid(),
  bangsal_id uuid not null references public.bangsal(id) on delete cascade,
  no_bed text not null,
  status public.status_bed not null default 'tersedia',
  unique (bangsal_id, no_bed)
);

create table public.pasien (
  id uuid primary key default gen_random_uuid(),
  no_rm text not null unique default ('RM-' || lpad(nextval('public.seq_no_rm')::text, 6, '0')),
  nama text not null,
  tgl_lahir date,
  jenis_kelamin text check (jenis_kelamin in ('L','P')),
  alamat text,
  telepon text,
  penjamin public.penjamin_t not null default 'umum',
  no_penjamin text,
  aktif boolean not null default true,
  created_at timestamptz not null default now()
);

create table public.kunjungan (
  id uuid primary key default gen_random_uuid(),
  no_kunjungan text not null unique default (
    'KJ-' || to_char(now() at time zone 'Asia/Jakarta', 'YYMMDD') || '-' ||
    lpad(nextval('public.seq_no_kunjungan')::text, 5, '0')),
  pasien_id uuid not null references public.pasien(id) on delete restrict,
  poli_id uuid references public.poli(id) on delete set null,
  dokter_id uuid references public.dokter(id) on delete set null,
  jenis public.jenis_kunjungan not null default 'rawat_jalan',
  status public.status_kunjungan not null default 'terdaftar',
  bed_id uuid references public.tempat_tidur(id) on delete set null,
  tgl_masuk timestamptz not null default now(),
  tgl_keluar timestamptz,
  biaya_layanan numeric(14,2) not null default 0 check (biaya_layanan >= 0),
  created_at timestamptz not null default now(),
  check (tgl_keluar is null or tgl_keluar >= tgl_masuk)
);
create index kunjungan_pasien_idx on public.kunjungan(pasien_id);
create index kunjungan_masuk_idx on public.kunjungan(tgl_masuk);
create index kunjungan_status_idx on public.kunjungan(status);
create index kunjungan_bed_idx on public.kunjungan(bed_id);

create table public.obat (
  id uuid primary key default gen_random_uuid(),
  kode text not null unique,
  nama text not null,
  satuan text not null default 'tablet',
  stok integer not null default 0 check (stok >= 0),
  stok_minimum integer not null default 10 check (stok_minimum >= 0),
  harga numeric(12,2) not null default 0 check (harga >= 0)
);

create table public.resep_item (
  id uuid primary key default gen_random_uuid(),
  kunjungan_id uuid not null references public.kunjungan(id) on delete cascade,
  obat_id uuid not null references public.obat(id) on delete restrict,
  jumlah integer not null check (jumlah > 0),
  harga_satuan numeric(12,2) not null default 0,
  created_at timestamptz not null default now()
);
create index resep_kunjungan_idx on public.resep_item(kunjungan_id);

create table public.tagihan (
  id uuid primary key default gen_random_uuid(),
  kunjungan_id uuid not null unique references public.kunjungan(id) on delete cascade,
  penjamin public.penjamin_t not null default 'umum',
  total numeric(14,2) not null default 0,
  dibayar numeric(14,2) not null default 0,
  status public.status_tagihan not null default 'belum_bayar',
  jatuh_tempo date not null,
  created_at timestamptz not null default now()
);

create table public.pembayaran (
  id uuid primary key default gen_random_uuid(),
  tagihan_id uuid not null references public.tagihan(id) on delete cascade,
  jumlah numeric(14,2) not null check (jumlah > 0),
  metode text not null default 'tunai'
    check (metode in ('tunai','transfer','qris','klaim_bpjs','klaim_asuransi')),
  tgl timestamptz not null default now(),
  kasir_id uuid references public.profiles(id) on delete set null default auth.uid()
);
create index pembayaran_tagihan_idx on public.pembayaran(tagihan_id);

create table public.audit_log (
  id bigint generated always as identity primary key,
  user_id uuid,
  aksi text not null,
  tabel text not null,
  row_id text,
  waktu timestamptz not null default now()
);

-- ---------- fungsi ----------
create function public.has_role(roles public.app_role[])
returns boolean language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles where id = auth.uid() and role = any(roles));
$$;

-- Akun pertama menjadi admin; akun berikutnya 'menunggu' sampai disetujui admin.
create function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email, nama, role)
  values (
    new.id, new.email,
    coalesce(nullif(new.raw_user_meta_data->>'nama', ''), split_part(new.email, '@', 1)),
    (case when exists (select 1 from public.profiles) then 'menunggu' else 'admin' end)::public.app_role
  );
  return new;
end $$;

create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

create function public.audit_trigger() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.audit_log (user_id, aksi, tabel, row_id)
  values (auth.uid(), tg_op, tg_table_name,
          case when tg_op = 'DELETE' then to_jsonb(old)->>'id' else to_jsonb(new)->>'id' end);
  return null;
end $$;

-- Hitung ulang total, dibayar, dan status tagihan satu kunjungan.
create function public.recalc_tagihan(p_kunjungan uuid) returns void
language plpgsql security definer set search_path = public as $$
declare v_id uuid; v_total numeric; v_bayar numeric;
begin
  select id into v_id from public.tagihan where kunjungan_id = p_kunjungan;
  if v_id is null then return; end if;
  select k.biaya_layanan + coalesce((select sum(r.jumlah * r.harga_satuan)
                                     from public.resep_item r where r.kunjungan_id = k.id), 0)
    into v_total from public.kunjungan k where k.id = p_kunjungan;
  select coalesce(sum(jumlah), 0) into v_bayar from public.pembayaran where tagihan_id = v_id;
  update public.tagihan
     set total = v_total, dibayar = v_bayar,
         status = (case when v_total > 0 and v_bayar >= v_total then 'lunas'
                        when v_bayar > 0 then 'sebagian'
                        else 'belum_bayar' end)::public.status_tagihan
   where id = v_id;
end $$;
revoke execute on function public.recalc_tagihan(uuid) from public, anon, authenticated;
revoke execute on function public.has_role(public.app_role[]) from public, anon;
grant execute on function public.has_role(public.app_role[]) to authenticated;

-- kunjungan: validasi tempat tidur, isi tgl_keluar otomatis
create function public.trg_kunjungan_before() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.status = 'selesai' and new.tgl_keluar is null then new.tgl_keluar := now(); end if;
  if new.jenis = 'rawat_inap' and new.bed_id is not null and new.status = 'terdaftar' then
    new.status := 'dirawat';
  end if;
  if new.bed_id is not null and new.status = 'dirawat' and exists (
       select 1 from public.kunjungan k
        where k.bed_id = new.bed_id and k.status = 'dirawat' and k.id <> new.id) then
    raise exception 'Tempat tidur sudah terisi pasien lain';
  end if;
  return new;
end $$;
create trigger kunjungan_before before insert or update on public.kunjungan
  for each row execute function public.trg_kunjungan_before();

-- kunjungan: status tempat tidur, pembuatan tagihan, hitung ulang tagihan
create function public.trg_kunjungan_after() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'INSERT' then
    insert into public.tagihan (kunjungan_id, penjamin, jatuh_tempo)
    select new.id, p.penjamin, ((new.tgl_masuk at time zone 'Asia/Jakarta')::date + 14)
      from public.pasien p where p.id = new.pasien_id;
  else
    if old.bed_id is not null and old.status = 'dirawat'
       and (old.bed_id is distinct from new.bed_id or new.status <> 'dirawat') then
      update public.tempat_tidur set status = 'tersedia' where id = old.bed_id and status = 'terisi';
    end if;
  end if;
  if new.bed_id is not null and new.status = 'dirawat' then
    update public.tempat_tidur set status = 'terisi' where id = new.bed_id;
  end if;
  perform public.recalc_tagihan(new.id);
  return null;
end $$;
create trigger kunjungan_after after insert or update on public.kunjungan
  for each row execute function public.trg_kunjungan_after();

-- resep: ambil harga, kurangi / kembalikan stok
create function public.trg_resep_before() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'INSERT' then
    if new.harga_satuan = 0 then
      select harga into new.harga_satuan from public.obat where id = new.obat_id;
    end if;
    update public.obat set stok = stok - new.jumlah where id = new.obat_id;
    return new;
  elsif tg_op = 'DELETE' then
    update public.obat set stok = stok + old.jumlah where id = old.obat_id;
    return old;
  else
    if new.obat_id <> old.obat_id then
      update public.obat set stok = stok + old.jumlah where id = old.obat_id;
      update public.obat set stok = stok - new.jumlah where id = new.obat_id;
    else
      update public.obat set stok = stok - (new.jumlah - old.jumlah) where id = new.obat_id;
    end if;
    return new;
  end if;
end $$;
create trigger resep_before before insert or update or delete on public.resep_item
  for each row execute function public.trg_resep_before();

create function public.trg_resep_after() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  perform public.recalc_tagihan(case when tg_op = 'DELETE' then old.kunjungan_id else new.kunjungan_id end);
  return null;
end $$;
create trigger resep_after after insert or update or delete on public.resep_item
  for each row execute function public.trg_resep_after();

-- pembayaran: hitung ulang tagihan
create function public.trg_pembayaran_after() returns trigger
language plpgsql security definer set search_path = public as $$
declare v_k uuid;
begin
  select kunjungan_id into v_k from public.tagihan
   where id = case when tg_op = 'DELETE' then old.tagihan_id else new.tagihan_id end;
  perform public.recalc_tagihan(v_k);
  return null;
end $$;
create trigger pembayaran_after after insert or update or delete on public.pembayaran
  for each row execute function public.trg_pembayaran_after();

-- ---------- view (memakai hak akses pemanggil) ----------
create view public.v_kunjungan_detail with (security_invoker = true) as
select k.id, k.no_kunjungan, k.pasien_id, p.no_rm, p.nama as pasien,
       k.poli_id, po.nama as poli, k.dokter_id, d.nama as dokter,
       k.jenis, k.status, k.bed_id,
       case when t.id is null then null else b.nama || ' / ' || t.no_bed end as bed,
       k.tgl_masuk, k.tgl_keluar, k.biaya_layanan
  from public.kunjungan k
  join public.pasien p on p.id = k.pasien_id
  left join public.poli po on po.id = k.poli_id
  left join public.dokter d on d.id = k.dokter_id
  left join public.tempat_tidur t on t.id = k.bed_id
  left join public.bangsal b on b.id = t.bangsal_id;

create view public.v_bed_detail with (security_invoker = true) as
select t.id, t.bangsal_id, b.nama as bangsal, b.kelas, t.no_bed, t.status
  from public.tempat_tidur t join public.bangsal b on b.id = t.bangsal_id;

create view public.v_tagihan_detail with (security_invoker = true) as
select tg.id, tg.kunjungan_id, k.no_kunjungan, p.no_rm, p.nama as pasien, tg.penjamin,
       tg.total, tg.dibayar, greatest(tg.total - tg.dibayar, 0) as sisa, tg.status, tg.jatuh_tempo,
       case when tg.total > tg.dibayar
            then greatest(0, (now() at time zone 'Asia/Jakarta')::date - tg.jatuh_tempo)
            else 0 end as hari_terlambat
  from public.tagihan tg
  join public.kunjungan k on k.id = tg.kunjungan_id
  join public.pasien p on p.id = k.pasien_id;

create view public.v_tunggakan with (security_invoker = true) as
select * from public.v_tagihan_detail where sisa > 0 and hari_terlambat > 0;

create view public.v_okupansi_bangsal with (security_invoker = true) as
select b.id, b.nama, b.kelas,
       count(t.id)::int as total_bed,
       (count(*) filter (where t.status = 'terisi'))::int as terisi,
       (count(*) filter (where t.status = 'tersedia'))::int as tersedia,
       round(100.0 * count(*) filter (where t.status = 'terisi')
             / nullif(count(*) filter (where t.status <> 'maintenance'), 0), 1) as okupansi
  from public.bangsal b left join public.tempat_tidur t on t.bangsal_id = b.id
 group by b.id, b.nama, b.kelas;

create view public.v_stok_kritis with (security_invoker = true) as
select id, kode, nama, satuan, stok, stok_minimum
  from public.obat where stok <= stok_minimum order by stok;

create view public.v_kunjungan_harian with (security_invoker = true) as
select d::date as tanggal, count(k.id)::int as jumlah
  from generate_series((now() at time zone 'Asia/Jakarta')::date - 6,
                       (now() at time zone 'Asia/Jakarta')::date, interval '1 day') d
  left join public.kunjungan k
    on (k.tgl_masuk at time zone 'Asia/Jakarta')::date = d::date and k.status <> 'batal'
 group by d order by d;

create view public.v_dashboard with (security_invoker = true) as
select
  (select count(*) from public.pasien where aktif)::int as pasien_aktif,
  (select count(*) from public.kunjungan
    where (tgl_masuk at time zone 'Asia/Jakarta')::date = (now() at time zone 'Asia/Jakarta')::date
      and status <> 'batal')::int as kunjungan_hari_ini,
  (select count(*) from public.kunjungan where status = 'dirawat')::int as pasien_dirawat,
  (select round(100.0 * count(*) filter (where status = 'terisi')
          / nullif(count(*) filter (where status <> 'maintenance'), 0), 1)
     from public.tempat_tidur) as okupansi_bed,
  (select coalesce(sum(total - dibayar), 0) from public.tagihan where total > dibayar) as piutang,
  (select count(*) from public.obat where stok <= stok_minimum)::int as obat_kritis,
  (select round(avg(extract(epoch from tgl_keluar - tgl_masuk) / 86400)::numeric, 1)
     from public.kunjungan
    where jenis = 'rawat_inap' and status = 'selesai' and tgl_keluar >= now() - interval '30 days') as los_30h;

-- Analisis pasien: pengganti "analisis kelayakan kredit" pada SIM koperasi.
-- Skor = 2 x readmisi 30 hari + 1 (>=3 rawat inap/12 bln) + 1 (ada tagihan lewat jatuh tempo).
-- Alat bantu perencanaan pulang dan administrasi, BUKAN dasar menolak pelayanan.
create view public.v_analisis_pasien with (security_invoker = true) as
with k12 as (
  select * from public.kunjungan
   where tgl_masuk >= now() - interval '12 months' and status <> 'batal'
), kj as (
  select pasien_id, count(*) as kunjungan_12bln, max(tgl_masuk) as kunjungan_terakhir
    from k12 group by pasien_id
), ri as (
  select a.pasien_id, count(*) as rawat_inap_12bln,
         count(*) filter (where exists (
           select 1 from public.kunjungan b
            where b.pasien_id = a.pasien_id and b.jenis = 'rawat_inap' and b.status <> 'batal'
              and b.tgl_masuk > a.tgl_keluar
              and b.tgl_masuk <= a.tgl_keluar + interval '30 days')) as readmisi_30h
    from k12 a where a.jenis = 'rawat_inap' and a.tgl_keluar is not null
   group by a.pasien_id
), tg as (
  select k.pasien_id, sum(t.total - t.dibayar) as tunggakan
    from public.tagihan t join public.kunjungan k on k.id = t.kunjungan_id
   where t.total > t.dibayar and t.jatuh_tempo < (now() at time zone 'Asia/Jakarta')::date
   group by k.pasien_id
), base as (
  select p.id as pasien_id, p.no_rm, p.nama, p.penjamin,
         coalesce(kj.kunjungan_12bln, 0)::int as kunjungan_12bln,
         coalesce(ri.rawat_inap_12bln, 0)::int as rawat_inap_12bln,
         coalesce(ri.readmisi_30h, 0)::int as readmisi_30h,
         coalesce(tg.tunggakan, 0) as tunggakan,
         kj.kunjungan_terakhir,
         (coalesce(ri.readmisi_30h, 0) * 2
          + case when coalesce(ri.rawat_inap_12bln, 0) >= 3 then 1 else 0 end
          + case when coalesce(tg.tunggakan, 0) > 0 then 1 else 0 end)::int as skor
    from public.pasien p
    left join kj on kj.pasien_id = p.id
    left join ri on ri.pasien_id = p.id
    left join tg on tg.pasien_id = p.id
   where p.aktif
)
select base.*,
       case when skor >= 3 then 'tinggi' when skor = 2 then 'sedang' else 'rendah' end as level,
       case when skor >= 3 then 'Prioritaskan perencanaan pulang dan verifikasi penjamin. Gawat darurat tetap dilayani.'
            when skor = 2 then 'Pantau kontrol pasca rawat dan kelengkapan administrasi.'
            else 'Alur layanan standar.' end as rekomendasi
  from base;

-- ---------- RLS + audit (dihasilkan dari matriks ACCESS di build.py) ----------
@@POLICIES@@

alter table public.profiles enable row level security;
create policy "profiles_select" on public.profiles for select to authenticated
  using (id = (select auth.uid()) or (select public.has_role(array['admin']::public.app_role[])));
create policy "profiles_update" on public.profiles for update to authenticated
  using ((select public.has_role(array['admin']::public.app_role[])))
  with check ((select public.has_role(array['admin']::public.app_role[])));

alter table public.audit_log enable row level security;
create policy "audit_select" on public.audit_log for select to authenticated
  using ((select public.has_role(array['admin']::public.app_role[])));

-- ---------- hak akses API ----------
revoke all on all tables in schema public from anon;
grant usage on schema public to authenticated;
grant select, insert, update, delete on all tables in schema public to authenticated;
grant usage, select on all sequences in schema public to authenticated;
"""


def schema_sql() -> str:
    return SCHEMA_SQL.replace("@@POLICIES@@", policies_sql()).strip() + "\n"


# --------------------------------------------------------------------------
# 3. Data dummy (fiktif, deterministik)
# --------------------------------------------------------------------------
_NS = uuid.UUID("5a4d1170-0000-4000-8000-00000000a001")


def _u(key: str) -> str:
    return str(uuid.uuid5(_NS, key))


def _q(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def seed_sql() -> str:
    R = random.Random(20260101)
    L: list[str] = []
    add = L.append
    add("-- DATA DUMMY FIKTIF untuk pengembangan. Jangan isi data pasien nyata.")
    add("truncate public.pembayaran, public.tagihan, public.resep_item, public.kunjungan, "
        "public.pasien, public.obat, public.tempat_tidur, public.bangsal, public.dokter, "
        "public.poli, public.audit_log restart identity cascade;")
    add("alter sequence public.seq_no_rm restart with 1;")
    add("alter sequence public.seq_no_kunjungan restart with 1;")

    poli = ["Penyakit Dalam", "Anak", "Bedah", "Jantung", "Saraf", "Kebidanan dan Kandungan"]
    add("insert into public.poli (id, nama) values " +
        ",".join(f"({_q(_u(f'poli{i}'))},{_q(n)})" for i, n in enumerate(poli)) + ";")

    dokter = [("dr. Andi Prasetyo, Sp.PD", 0), ("dr. Sari Wulandari, Sp.PD", 0),
              ("dr. Budi Santoso, Sp.A", 1), ("dr. Lestari Handayani, Sp.A", 1),
              ("dr. Hendra Gunawan, Sp.B", 2), ("dr. Maya Kusuma, Sp.B", 2),
              ("dr. Rizki Pratama, Sp.JP", 3), ("dr. Dewi Anggraini, Sp.JP", 3),
              ("dr. Agus Setiawan, Sp.S", 4), ("dr. Ratna Permata, Sp.OG", 5)]
    add("insert into public.dokter (id, nama, spesialis, poli_id) values " + ",".join(
        f"({_q(_u(f'dok{i}'))},{_q(n)},{_q(poli[p])},{_q(_u(f'poli{p}'))})"
        for i, (n, p) in enumerate(dokter)) + ";")

    bangsal = [("Bangsal Kelas 1", "1", "K1"), ("Bangsal Kelas 2", "2", "K2"),
               ("Bangsal Kelas 3", "3", "K3"), ("ICU", "ICU", "ICU")]
    add("insert into public.bangsal (id, nama, kelas) values " + ",".join(
        f"({_q(_u(f'bgs{i}'))},{_q(n)},{_q(k)})" for i, (n, k, _) in enumerate(bangsal)) + ";")
    beds = []
    for b, (_, _, pfx) in enumerate(bangsal):
        for n in range(1, 11):
            beds.append((_u(f"bed-{b}-{n}"), _u(f"bgs{b}"), f"{pfx}-{n:02d}"))
    add("insert into public.tempat_tidur (id, bangsal_id, no_bed) values " +
        ",".join(f"({_q(i)},{_q(g)},{_q(nb)})" for i, g, nb in beds) + ";")

    first = ["Sri", "Budi", "Siti", "Agus", "Dewi", "Joko", "Ani", "Slamet", "Rina", "Eko",
             "Wati", "Hadi", "Lina", "Bambang", "Yuni", "Teguh", "Retno", "Wahyu", "Endang", "Fajar"]
    last = ["Utomo", "Rahayu", "Wibowo", "Lestari", "Hartono", "Susanti", "Nugroho", "Purwanti",
            "Santoso", "Wijaya", "Setiawan", "Kusumo", "Handoko", "Astuti", "Prabowo", "Sulistyo",
            "Hidayat", "Mulyani", "Saputra", "Widodo"]
    alamat = ["Sleman", "Bantul", "Kota Yogyakarta", "Kulon Progo", "Gunungkidul", "Klaten", "Magelang"]
    pasien = []
    for i in range(40):
        pen = R.choices(["bpjs", "umum", "asuransi"], [55, 35, 10])[0]
        lahir = f"{R.randint(1940, 2018)}-{R.randint(1, 12):02d}-{R.randint(1, 28):02d}"
        pasien.append((_u(f"pas{i}"), f"{R.choice(first)} {R.choice(last)}", lahir,
                       R.choice(["L", "P"]), R.choice(alamat), f"08{R.randint(10**9, 10**10 - 1)}", pen))
    add("insert into public.pasien (id, nama, tgl_lahir, jenis_kelamin, alamat, telepon, penjamin) values " +
        ",".join(f"({_q(a)},{_q(b)},{_q(c)},{_q(d)},{_q(e)},{_q(f)},{_q(g)})"
                 for a, b, c, d, e, f, g in pasien) + ";")

    obat = [
        ("OB001", "Paracetamol 500 mg", "tablet", 800, 200), ("OB002", "Amoksisilin 500 mg", "kapsul", 1500, 150),
        ("OB003", "Ibuprofen 400 mg", "tablet", 1200, 100), ("OB004", "Omeprazol 20 mg", "kapsul", 2500, 100),
        ("OB005", "Lansoprazol 30 mg", "kapsul", 3000, 80), ("OB006", "Metformin 500 mg", "tablet", 700, 150),
        ("OB007", "Amlodipin 5 mg", "tablet", 900, 150), ("OB008", "Captopril 25 mg", "tablet", 600, 120),
        ("OB009", "Simvastatin 20 mg", "tablet", 1400, 100), ("OB010", "Cetirizin 10 mg", "tablet", 800, 100),
        ("OB011", "Salbutamol inhaler", "buah", 45000, 20), ("OB012", "Ambroksol sirup", "botol", 18000, 30),
        ("OB013", "Natrium klorida 0,9% infus", "kantong", 15000, 60), ("OB014", "Ringer laktat infus", "kantong", 16000, 60),
        ("OB015", "Ceftriaxon 1 g", "vial", 35000, 40), ("OB016", "Ketorolac injeksi", "ampul", 12000, 40),
        ("OB017", "Ondansetron injeksi", "ampul", 14000, 40), ("OB018", "Furosemid injeksi", "ampul", 6000, 40),
        ("OB019", "Heparin injeksi", "vial", 90000, 15), ("OB020", "Insulin aspart", "pen", 120000, 15),
        ("OB021", "Deksametason 0,5 mg", "tablet", 500, 100), ("OB022", "Vitamin B kompleks", "tablet", 400, 100),
        ("OB023", "Asam folat 1 mg", "tablet", 300, 100), ("OB024", "Zink sirup", "botol", 22000, 25),
        ("OB025", "Diazepam 5 mg", "tablet", 1000, 50),
    ]
    add("insert into public.obat (id, kode, nama, satuan, harga, stok_minimum, stok) values " + ",".join(
        f"({_q(_u(f'obt{i}'))},{_q(k)},{_q(n)},{_q(s)},{h},{m},5000)"
        for i, (k, n, s, h, m) in enumerate(obat)) + ";")

    # ---- kunjungan ----
    rows = []   # (id, pasien, poli, dokter, jenis, status, bed, masuk_h, keluar_h, biaya)
    def dok_for(p):
        return R.choice([i for i, (_, pp) in enumerate(dokter) if pp == p])

    for i in range(90):
        jenis = R.choices(["rawat_jalan", "igd", "rawat_inap"], [60, 15, 25])[0]
        p = R.randrange(6)
        if jenis == "rawat_inap":
            hari = R.randint(2, 9)
            masuk = R.randint(24 * 12, 24 * 120)
            keluar = masuk - hari * 24
            biaya = hari * R.randint(450, 900) * 1000 + 1_500_000
        elif jenis == "igd":
            masuk = R.randint(72, 24 * 120); keluar = masuk - R.randint(1, 6)
            biaya = R.randint(300, 1200) * 1000
        else:
            masuk = R.randint(72, 24 * 120); keluar = masuk - R.randint(1, 4)
            biaya = R.randint(50, 250) * 1000
        rows.append((R.randrange(40), p, dok_for(p), jenis, "selesai", None, masuk, keluar, biaya))
    for j in range(6):  # pasangan readmisi <= 30 hari
        m1 = 24 * (70 + j * 6); k1 = m1 - 96
        m2 = k1 - 240; k2 = m2 - 72
        rows.append((j, 0, dok_for(0), "rawat_inap", "selesai", None, m1, k1, 4 * 700_000 + 1_500_000))
        rows.append((j, 0, dok_for(0), "rawat_inap", "selesai", None, m2, k2, 3 * 700_000 + 1_500_000))
    aktif_beds = [(0, 6), (1, 7), (2, 7), (3, 2)]
    pas_aktif = R.sample(range(40), 22)
    n = 0
    for b, cnt in aktif_beds:
        for k in range(1, cnt + 1):
            p = R.randrange(6)
            rows.append((pas_aktif[n], p, dok_for(p), "rawat_inap", "dirawat", _u(f"bed-{b}-{k}"),
                         R.randint(2, 24 * 6), None, R.randint(900, 3000) * 1000))
            n += 1
    for _ in range(10):
        p = R.randrange(6)
        rows.append((R.randrange(40), p, dok_for(p), "rawat_jalan", "terdaftar", None,
                     R.randint(0, 6), None, R.randint(50, 250) * 1000))

    vals = []
    for i, (pi, p, d, jenis, st, bed, mh, kh, biaya) in enumerate(rows):
        poli_sql = "null" if jenis == "igd" else _q(_u(f"poli{p}"))
        keluar = "null" if kh is None else f"now() - interval '{kh} hours'"
        vals.append(f"({_q(_u(f'kun{i}'))},{_q(_u(f'pas{pi}'))},{poli_sql},{_q(_u(f'dok{d}'))},"
                    f"'{jenis}','{st}',{_q(bed) if bed else 'null'},now() - interval '{mh} hours',{keluar},{biaya})")
    add("insert into public.kunjungan (id, pasien_id, poli_id, dokter_id, jenis, status, bed_id, "
        "tgl_masuk, tgl_keluar, biaya_layanan) values\n" + ",\n".join(vals) + ";")

    # ---- resep ----
    resep = []
    c = 0
    for i, r in enumerate(rows):
        if R.random() < 0.6:
            for o in R.sample(range(len(obat)), R.randint(1, 3)):
                resep.append(f"({_q(_u(f'rsp{c}'))},{_q(_u(f'kun{i}'))},{_q(_u(f'obt{o}'))},{R.randint(1, 20)})")
                c += 1
    add("insert into public.resep_item (id, kunjungan_id, obat_id, jumlah) values\n" + ",\n".join(resep) + ";")

    kritis = {2, 9, 14, 20}
    stok = []
    for i, (k, _, _, _, m) in enumerate(obat):
        s = max(m - 3, 0) if i in kritis else R.randint(m * 3, m * 20)
        stok.append(f"({_q(k)},{s})")
    add("update public.obat o set stok = v.stok from (values " + ",".join(stok) +
        ") as v(kode, stok) where o.kode = v.kode;")

    add("""insert into public.pembayaran (tagihan_id, jumlah, metode, tgl)
select s.id,
       case when s.n % 3 = 0 then round(s.total * 0.5) else s.total end,
       case s.penjamin when 'bpjs' then 'klaim_bpjs' when 'asuransi' then 'klaim_asuransi'
            else (case when s.n % 2 = 0 then 'qris' else 'tunai' end) end,
       least(now(), s.tgl_masuk + interval '1 day')
  from (select t.id, t.total, t.penjamin, k.tgl_masuk,
               row_number() over (order by k.tgl_masuk, t.id) as n
          from public.tagihan t join public.kunjungan k on k.id = t.kunjungan_id
         where t.total > 0 and k.status <> 'dirawat') s
 where s.n % 4 <> 0;""")
    add("update public.tempat_tidur set status = 'maintenance' where no_bed in ('K3-09','K3-10');")
    add("update public.tempat_tidur set status = 'perawatan' where no_bed = 'K1-10';")
    add("truncate public.audit_log;")
    return "\n".join(L) + "\n"


# --------------------------------------------------------------------------
# 4. Aplikasi web (satu file, tanpa build step)
# --------------------------------------------------------------------------
INDEX_HTML = r"""<!doctype html>
<html lang="id">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__APP_NAME__</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&display=swap" rel="stylesheet">
<style>
:root{--bg:#f1f5f7;--surface:#fff;--ink:#14232c;--muted:#5a6b75;--line:#d9e2e7;--brand:#0a6b78;--brand-ink:#fff;
--ok:#216a41;--okbg:#e1f2e8;--warn:#8a5600;--warnbg:#faecd0;--bad:#a8302a;--badbg:#fae3e0;--info:#0b5a8a;--infobg:#e0eef8;--mute:#55636b;--mutebg:#e6ebee;
--bed-free:#cfe9d9;--bed-used:#0a6b78;--bed-care:#f0c76a;--bed-off:#c5cdd2;color-scheme:light dark}
@media (prefers-color-scheme:dark){:root{--bg:#0e1a20;--surface:#15252d;--ink:#e5eef2;--muted:#8fa3ad;--line:#26394350;--brand:#52bccb;--brand-ink:#062a30;
--ok:#7bd8a2;--okbg:#17382a;--warn:#f0c46a;--warnbg:#3b2f12;--bad:#f1948d;--badbg:#401e1b;--info:#8cc6ee;--infobg:#142f42;--mute:#a4b3bb;--mutebg:#22333b;
--bed-free:#1f4a35;--bed-used:#52bccb;--bed-care:#b88a22;--bed-off:#33444c}}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "IBM Plex Sans",system-ui,-apple-system,"Segoe UI",sans-serif}
h1{font-size:1.45rem;margin:0;font-weight:600}h2{font-size:1.05rem;margin:0 0 .6rem;font-weight:600}h3{margin:0 0 .8rem}
.muted{color:var(--muted)}.small{font-size:.85rem}
.shell{display:grid;grid-template-columns:230px 1fr;min-height:100vh}
aside{background:var(--surface);border-right:1px solid var(--line);padding:1.1rem .8rem;display:flex;flex-direction:column;gap:1rem;position:sticky;top:0;height:100vh}
.brand{font-weight:600;font-size:1.1rem;padding:0 .5rem}.brand small{display:block;font-weight:400;color:var(--muted);font-size:.8rem}
nav{display:flex;flex-direction:column;gap:2px;overflow:auto;flex:1}
nav a{padding:.5rem .6rem;border-radius:6px;color:var(--ink);text-decoration:none}
nav a:hover{background:var(--bg)}nav a.on{background:var(--brand);color:var(--brand-ink)}
nav a:focus-visible,.btn:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
.me{display:flex;flex-direction:column;gap:.25rem;padding:.5rem;border-top:1px solid var(--line)}.me span{color:var(--muted);font-size:.85rem}
main{padding:1.5rem 1.8rem;min-width:0;max-width:1300px}
.head{display:flex;justify-content:space-between;align-items:center;gap:1rem;margin-bottom:1rem;flex-wrap:wrap}
.btn{background:var(--brand);color:var(--brand-ink);border:1px solid var(--brand);border-radius:6px;padding:.45rem .9rem;font:inherit;font-weight:500;cursor:pointer}
.btn.ghost{background:transparent;color:var(--ink);border-color:var(--line)}.btn.sm{padding:.2rem .6rem;font-size:.85rem}.btn.danger{color:var(--bad);border-color:var(--bad);background:transparent}
.card{background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:1rem 1.1rem;margin-bottom:1rem}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));background:var(--surface);border:1px solid var(--line);border-radius:8px;margin-bottom:1rem}
.kpi{padding:.8rem 1rem;border-right:1px solid var(--line)}.kpi:last-child{border-right:0}
.kpi b{display:block;font-size:1.5rem;font-weight:600;line-height:1.2}.kpi span{color:var(--muted);font-size:.85rem}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:1rem}
.ward{margin-bottom:1rem}.ward-h{display:flex;justify-content:space-between;font-size:.9rem;margin-bottom:.35rem}
.beds{display:grid;grid-template-columns:repeat(auto-fill,minmax(40px,1fr));gap:6px}
.bed{aspect-ratio:1;border-radius:6px;display:grid;place-items:center;font-size:.7rem;color:var(--ink);background:var(--bed-free)}
.bed.terisi{background:var(--bed-used);color:var(--brand-ink)}.bed.perawatan{background:var(--bed-care);color:#2b1d00}.bed.maintenance{background:var(--bed-off)}
.legend{display:flex;gap:1rem;flex-wrap:wrap;font-size:.85rem;color:var(--muted)}.legend i{display:inline-block;width:.8rem;height:.8rem;border-radius:3px;margin-right:.3rem;vertical-align:-1px}
.bars{display:flex;align-items:flex-end;gap:.5rem;height:130px}.bars div{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;gap:.25rem;height:100%;font-size:.8rem}
.bars i{display:block;width:100%;background:var(--brand);border-radius:4px 4px 0 0;min-height:2px}
.bar{display:flex;gap:.6rem;margin-bottom:.8rem;flex-wrap:wrap}
input,select{font:inherit;color:var(--ink);background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:.45rem .6rem;width:100%}
.bar input{max-width:340px}.bar select{max-width:200px}
.tbl{overflow:auto;background:var(--surface);border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;min-width:640px}th,td{text-align:left;padding:.55rem .8rem;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--muted);font-size:.85rem;white-space:nowrap}tr:last-child td{border-bottom:0}tr.warn td{background:var(--warnbg)}
td.act{white-space:nowrap;text-align:right}td.act .btn{margin-left:.3rem}
.badge{display:inline-block;padding:.05rem .5rem;border-radius:999px;font-size:.8rem;font-weight:500}
.badge.ok{background:var(--okbg);color:var(--ok)}.badge.warn{background:var(--warnbg);color:var(--warn)}.badge.bad{background:var(--badbg);color:var(--bad)}
.badge.info{background:var(--infobg);color:var(--info)}.badge.mute{background:var(--mutebg);color:var(--mute)}
.note{padding:.7rem .9rem;border-radius:8px;margin-bottom:1rem;background:var(--infobg);color:var(--info)}.note.bad{background:var(--badbg);color:var(--bad)}.note.warn{background:var(--warnbg);color:var(--warn)}
dialog{border:1px solid var(--line);border-radius:10px;background:var(--surface);color:var(--ink);padding:1.2rem;width:min(520px,94vw)}
dialog::backdrop{background:rgba(0,0,0,.45)}
label{display:block;margin-bottom:.7rem;font-size:.9rem;color:var(--muted)}label input,label select{margin-top:.2rem;color:var(--ink)}
.row{display:flex;gap:.6rem;justify-content:flex-end;margin-top:.8rem}.err{color:var(--bad);min-height:1.2em;margin:.2rem 0}
.login{min-height:100vh;display:grid;place-items:center;padding:1rem}.login form{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:1.6rem;width:min(400px,100%)}
.list{list-style:none;margin:0;padding:0}.list li{display:flex;justify-content:space-between;gap:.8rem;padding:.4rem 0;border-bottom:1px solid var(--line)}.list li:last-child{border:0}
.rep{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:.7rem}
@media (max-width:820px){.shell{grid-template-columns:1fr}aside{position:static;height:auto}nav{flex-direction:row;flex:none;overflow-x:auto}nav a{white-space:nowrap}main{padding:1rem}.kpi{border-right:0;border-bottom:1px solid var(--line)}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}
</style>
</head>
<body>
<div id="app"></div>
<dialog id="dlg"></dialog>
<script src="https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2.45.4/dist/umd/supabase.js"></script>
<script src="config.js"></script>
<script>
'use strict';
const APP = '__APP_NAME__';
const CFG = window.APP_CONFIG || {};
const sb = (window.supabase && CFG.SUPABASE_URL && !String(CFG.SUPABASE_URL).startsWith('ISI_'))
  ? window.supabase.createClient(CFG.SUPABASE_URL, CFG.SUPABASE_ANON_KEY) : null;
const $ = (s, el = document) => el.querySelector(s);
class Safe { constructor(h) { this.h = h; } }
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const cell = v => v instanceof Safe ? v.h : esc(v ?? '');
const plain = v => v instanceof Safe ? v.h.replace(/<[^>]+>/g, '') : String(v ?? '');
const rp = n => new Intl.NumberFormat('id-ID', {style: 'currency', currency: 'IDR', maximumFractionDigits: 0}).format(n || 0);
const num = n => new Intl.NumberFormat('id-ID').format(n ?? 0);
const tgl = d => d ? new Date(d).toLocaleString('id-ID', {dateStyle: 'medium', timeStyle: 'short'}) : '-';
const tglD = d => d ? new Date(d + (String(d).length === 10 ? 'T00:00:00' : '')).toLocaleDateString('id-ID', {dateStyle: 'medium'}) : '-';
const label = s => { s = String(s || '').replace(/_/g, ' '); return s.charAt(0).toUpperCase() + s.slice(1); };
const TONE = {terdaftar:'info',dilayani:'info',dirawat:'info',selesai:'ok',batal:'mute',belum_bayar:'bad',sebagian:'warn',lunas:'ok',
  tersedia:'ok',terisi:'info',perawatan:'warn',maintenance:'mute',tinggi:'bad',sedang:'warn',rendah:'ok',menunggu:'warn'};
const badge = s => new Safe(`<span class="badge ${TONE[s] || 'info'}">${esc(label(s))}</span>`);
const head = (t, extra = '') => `<div class="head"><h1>${esc(t)}</h1><div>${extra}</div></div>`;
const toLocalInput = d => { const x = new Date(d || Date.now()); x.setMinutes(x.getMinutes() - x.getTimezoneOffset()); return x.toISOString().slice(0, 16); };
function pesan(e) {
  const m = {'42501': 'Peran Anda tidak punya izin untuk tindakan ini.', '23505': 'Data dengan nilai yang sama sudah ada.',
    '23503': 'Data ini masih dipakai di data lain, atau data rujukannya tidak ada.', '23514': 'Nilai tidak memenuhi aturan data.'};
  return m[e.code] || e.message || String(e);
}
let ME = null;

/* ---------- konfigurasi modul CRUD ---------- */
const OPT = {
  jenis: [['rawat_jalan', 'Rawat jalan'], ['rawat_inap', 'Rawat inap'], ['igd', 'IGD']],
  status: [['terdaftar', 'Terdaftar'], ['dilayani', 'Dilayani'], ['dirawat', 'Dirawat'], ['selesai', 'Selesai'], ['batal', 'Batal']],
  penjamin: [['umum', 'Umum'], ['bpjs', 'BPJS'], ['asuransi', 'Asuransi']],
  bed: [['tersedia', 'Tersedia'], ['terisi', 'Terisi'], ['perawatan', 'Perawatan'], ['maintenance', 'Maintenance']],
  role: ['menunggu', 'admin', 'pendaftaran', 'dokter', 'perawat', 'farmasi', 'kasir', 'manajemen'].map(r => [r, label(r)]),
};
const REF = {
  pasien: {table: 'pasien', sel: 'id,nama,no_rm', lab: o => `${o.nama} (${o.no_rm})`, order: 'nama'},
  poli: {table: 'poli', sel: 'id,nama', lab: o => o.nama, order: 'nama'},
  dokter: {table: 'dokter', sel: 'id,nama', lab: o => o.nama, order: 'nama'},
  bangsal: {table: 'bangsal', sel: 'id,nama', lab: o => o.nama, order: 'nama'},
  bed: {table: 'v_bed_detail', sel: 'id,bangsal,no_bed,status', lab: o => `${o.bangsal} / ${o.no_bed}`, order: 'no_bed',
    q: (q, rec) => q.or(`status.eq.tersedia${rec && rec.bed_id ? ',id.eq.' + rec.bed_id : ''}`)},
};
const MODS = {
  pasien: {judul: 'Pasien', table: 'pasien', order: ['created_at', false], tulis: ['admin', 'pendaftaran'],
    cols: [['No. RM', r => r.no_rm], ['Nama', r => r.nama], ['Tgl lahir', r => tglD(r.tgl_lahir)], ['JK', r => r.jenis_kelamin || '-'],
      ['Penjamin', r => label(r.penjamin)], ['Telepon', r => r.telepon || '-'], ['Status', r => r.aktif ? 'Aktif' : 'Nonaktif']],
    fields: [{k: 'nama', l: 'Nama lengkap', req: 1}, {k: 'tgl_lahir', l: 'Tanggal lahir', t: 'date'},
      {k: 'jenis_kelamin', l: 'Jenis kelamin', t: 'select', opts: [['L', 'Laki-laki'], ['P', 'Perempuan']]},
      {k: 'alamat', l: 'Alamat'}, {k: 'telepon', l: 'Telepon'},
      {k: 'penjamin', l: 'Penjamin', t: 'select', opts: OPT.penjamin, req: 1, def: 'umum'}, {k: 'no_penjamin', l: 'No. kartu penjamin'},
      {k: 'aktif', l: 'Status', t: 'select', opts: [['true', 'Aktif'], ['false', 'Nonaktif']], bool: 1, def: 'true'}]},
  kunjungan: {judul: 'Kunjungan', view: 'v_kunjungan_detail', table: 'kunjungan', order: ['tgl_masuk', false], tulis: ['admin', 'pendaftaran', 'dokter', 'perawat'],
    cols: [['No.', r => r.no_kunjungan], ['Pasien', r => `${r.pasien} (${r.no_rm})`], ['Jenis', r => label(r.jenis)], ['Poli', r => r.poli || '-'],
      ['Dokter', r => r.dokter || '-'], ['Tempat tidur', r => r.bed || '-'], ['Masuk', r => tgl(r.tgl_masuk)], ['Status', r => badge(r.status)]],
    fields: [{k: 'pasien_id', l: 'Pasien', t: 'ref', ref: 'pasien', req: 1}, {k: 'jenis', l: 'Jenis kunjungan', t: 'select', opts: OPT.jenis, req: 1, def: 'rawat_jalan'},
      {k: 'poli_id', l: 'Poli', t: 'ref', ref: 'poli'}, {k: 'dokter_id', l: 'Dokter', t: 'ref', ref: 'dokter'},
      {k: 'status', l: 'Status', t: 'select', opts: OPT.status, req: 1, def: 'terdaftar'}, {k: 'bed_id', l: 'Tempat tidur (rawat inap)', t: 'ref', ref: 'bed'},
      {k: 'tgl_masuk', l: 'Waktu masuk', t: 'datetime', req: 1}, {k: 'biaya_layanan', l: 'Biaya layanan (Rp)', t: 'number', def: 0}]},
  bed: {judul: 'Tempat tidur', view: 'v_bed_detail', table: 'tempat_tidur', order: ['bangsal', true], tulis: ['admin', 'perawat'],
    cols: [['Bangsal', r => r.bangsal], ['Kelas', r => r.kelas], ['No. bed', r => r.no_bed], ['Status', r => badge(r.status)]],
    fields: [{k: 'bangsal_id', l: 'Bangsal', t: 'ref', ref: 'bangsal', req: 1}, {k: 'no_bed', l: 'Nomor bed', req: 1},
      {k: 'status', l: 'Status', t: 'select', opts: OPT.bed, req: 1, def: 'tersedia'}]},
  obat: {judul: 'Farmasi', table: 'obat', order: ['nama', true], tulis: ['admin', 'farmasi'],
    rowClass: r => r.stok <= r.stok_minimum ? 'warn' : '',
    cols: [['Kode', r => r.kode], ['Nama obat', r => r.nama], ['Satuan', r => r.satuan], ['Stok', r => num(r.stok)],
      ['Stok minimum', r => num(r.stok_minimum)], ['Harga', r => rp(r.harga)]],
    fields: [{k: 'kode', l: 'Kode', req: 1}, {k: 'nama', l: 'Nama obat', req: 1}, {k: 'satuan', l: 'Satuan', req: 1, def: 'tablet'},
      {k: 'stok', l: 'Stok', t: 'number', req: 1, def: 0}, {k: 'stok_minimum', l: 'Stok minimum', t: 'number', req: 1, def: 10}, {k: 'harga', l: 'Harga satuan (Rp)', t: 'number', req: 1, def: 0}]},
  tagihan: {judul: 'Tagihan', view: 'v_tagihan_detail', order: ['jatuh_tempo', true], tulis: [], bayar: ['admin', 'kasir'],
    cols: [['Kunjungan', r => r.no_kunjungan], ['Pasien', r => `${r.pasien} (${r.no_rm})`], ['Penjamin', r => label(r.penjamin)], ['Total', r => rp(r.total)],
      ['Dibayar', r => rp(r.dibayar)], ['Sisa', r => rp(r.sisa)], ['Jatuh tempo', r => tglD(r.jatuh_tempo)],
      ['Terlambat', r => r.hari_terlambat ? r.hari_terlambat + ' hari' : '-'], ['Status', r => badge(r.status)]]},
  dokter: {judul: 'Dokter', table: 'dokter', select: '*, poli(nama)', order: ['nama', true], tulis: ['admin'],
    cols: [['Nama', r => r.nama], ['Spesialis', r => r.spesialis || '-'], ['Poli', r => r.poli ? r.poli.nama : '-'], ['Status', r => r.aktif ? 'Aktif' : 'Nonaktif']],
    fields: [{k: 'nama', l: 'Nama dokter', req: 1}, {k: 'spesialis', l: 'Spesialis'}, {k: 'poli_id', l: 'Poli', t: 'ref', ref: 'poli'},
      {k: 'aktif', l: 'Status', t: 'select', opts: [['true', 'Aktif'], ['false', 'Nonaktif']], bool: 1, def: 'true'}]},
  poli: {judul: 'Poli', table: 'poli', order: ['nama', true], tulis: ['admin'], cols: [['Nama poli', r => r.nama]], fields: [{k: 'nama', l: 'Nama poli', req: 1}]},
  bangsal: {judul: 'Bangsal', table: 'bangsal', order: ['nama', true], tulis: ['admin'], cols: [['Nama bangsal', r => r.nama], ['Kelas', r => r.kelas]],
    fields: [{k: 'nama', l: 'Nama bangsal', req: 1}, {k: 'kelas', l: 'Kelas', req: 1}]},
  pengguna: {judul: 'Pengguna', table: 'profiles', order: ['created_at', true], tulis: ['admin'], noAdd: 1, noDelete: 1,
    cols: [['Nama', r => r.nama], ['Email', r => r.email || '-'], ['Peran', r => badge(r.role)], ['Terdaftar', r => tgl(r.created_at)]],
    fields: [{k: 'nama', l: 'Nama', req: 1}, {k: 'role', l: 'Peran', t: 'select', opts: OPT.role, req: 1}]},
};
const MENU = [
  {k: 'dashboard', l: 'Dashboard'}, {k: 'pasien', l: 'Pasien'}, {k: 'kunjungan', l: 'Kunjungan'}, {k: 'bed', l: 'Tempat tidur'}, {k: 'obat', l: 'Farmasi'},
  {k: 'tagihan', l: 'Tagihan', roles: ['admin', 'kasir', 'manajemen', 'pendaftaran']},
  {k: 'analisis', l: 'Analisis pasien', roles: ['admin', 'manajemen', 'dokter', 'pendaftaran']},
  {k: 'laporan', l: 'Laporan', roles: ['admin', 'manajemen', 'kasir']},
  {k: 'dokter', l: 'Dokter', roles: ['admin']}, {k: 'poli', l: 'Poli', roles: ['admin']}, {k: 'bangsal', l: 'Bangsal', roles: ['admin']},
  {k: 'pengguna', l: 'Pengguna', roles: ['admin']},
];

/* ---------- autentikasi & kerangka ---------- */
function showSetup() {
  $('#app').innerHTML = `<div class="login"><div class="card"><h2>Konfigurasi belum diisi</h2><p>Jalankan <code>python build.py --supabase-url URL --anon-key KUNCI</code> atau isi <code>config.js</code> dengan URL proyek dan anon/publishable key Supabase.</p></div></div>`;
}
function showLogin(msg = '') {
  $('#app').innerHTML = `<div class="login"><form id="lf"><h1>${esc(APP)}</h1><p class="muted">Masuk dengan akun staf.</p>
    <label>Email<input name="email" type="email" required autocomplete="username"></label>
    <label>Kata sandi<input name="password" type="password" required minlength="6" autocomplete="current-password"></label>
    <p class="err" id="lerr">${esc(msg)}</p>
    <div class="row"><button type="button" class="btn ghost" id="bup">Daftar akun</button><button class="btn">Masuk</button></div>
    <p class="muted small">Akun baru menunggu persetujuan admin. Akun pertama otomatis menjadi admin.</p></form></div>`;
  const f = $('#lf'), err = t => $('#lerr').textContent = t;
  f.onsubmit = async e => {
    e.preventDefault(); err('');
    const {error} = await sb.auth.signInWithPassword({email: f.email.value.trim(), password: f.password.value});
    if (error) err(error.message); else init();
  };
  $('#bup').onclick = async () => {
    if (!f.reportValidity()) return; err('');
    const email = f.email.value.trim();
    const {data, error} = await sb.auth.signUp({email, password: f.password.value, options: {data: {nama: email.split('@')[0]}}});
    if (error) return err(error.message);
    if (data.session) init(); else err('Pendaftaran berhasil. Cek email untuk konfirmasi, lalu masuk.');
  };
}
function showPending() {
  $('#app').innerHTML = `<div class="login"><div class="card"><h2>Menunggu persetujuan</h2><p>Akun ${esc(ME.email || '')} belum diberi peran. Minta admin menetapkan peran Anda di menu Pengguna.</p><button class="btn ghost" id="out">Keluar</button></div></div>`;
  $('#out').onclick = () => sb.auth.signOut();
}
async function init() {
  if (!sb) return showSetup();
  const {data: {session}} = await sb.auth.getSession();
  if (!session) return showLogin();
  const {data, error} = await sb.from('profiles').select('id,nama,email,role').eq('id', session.user.id).maybeSingle();
  if (error || !data) return showLogin('Profil tidak ditemukan. Pastikan migrasi database sudah dijalankan.');
  ME = data;
  if (ME.role === 'menunggu') return showPending();
  const items = MENU.filter(m => !m.roles || m.roles.includes(ME.role));
  $('#app').innerHTML = `<div class="shell"><aside><div class="brand">${esc(APP)}<small>Sistem informasi manajemen</small></div>
    <nav>${items.map(m => `<a href="#${m.k}" data-k="${m.k}">${esc(m.l)}</a>`).join('')}</nav>
    <div class="me"><b>${esc(ME.nama)}</b><span>${esc(label(ME.role))}</span><button class="btn ghost sm" id="out">Keluar</button></div></aside><main id="view"></main></div>`;
  $('#out').onclick = () => sb.auth.signOut();
  route();
}
async function route() {
  if (!ME || ME.role === 'menunggu') return;
  const allowed = MENU.filter(m => !m.roles || m.roles.includes(ME.role)).map(m => m.k);
  const raw = location.hash.slice(1) || 'dashboard', key = allowed.includes(raw) ? raw : 'dashboard';
  document.querySelectorAll('nav a').forEach(a => a.classList.toggle('on', a.dataset.k === key));
  const v = $('#view'); if (!v) return;
  v.innerHTML = '<p class="muted">Memuat...</p>';
  try { await (PAGES[key] ? PAGES[key](v) : renderCrud(v, key)); }
  catch (e) { v.innerHTML = `<div class="note bad">${esc(e.message || e)}</div>`; }
}
window.addEventListener('hashchange', route);
if (sb) sb.auth.onAuthStateChange(ev => { if (ev === 'SIGNED_OUT') { ME = null; showLogin(); } });

/* ---------- CRUD generik ---------- */
async function renderCrud(v, key) {
  const m = MODS[key], tulis = m.tulis.includes(ME.role), bayar = (m.bayar || []).includes(ME.role);
  v.innerHTML = head(m.judul, tulis && !m.noAdd ? '<button class="btn" id="add">Tambah</button>' : '') +
    '<div class="bar"><input id="q" type="search" placeholder="Cari di tabel"></div><div class="tbl" id="tbl"></div>';
  let rows = [], shown = [];
  async function load() {
    let q = sb.from(m.view || m.table).select(m.select || '*').limit(300);
    if (m.order) q = q.order(m.order[0], {ascending: m.order[1]});
    const {data, error} = await q;
    if (error) { $('#tbl').innerHTML = `<div class="note bad">${esc(pesan(error))}</div>`; return; }
    rows = data; draw();
  }
  function draw() {
    const t = $('#q').value.toLowerCase();
    shown = rows.filter(r => !t || m.cols.map(c => plain(c[1](r))).join(' ').toLowerCase().includes(t));
    const aksi = tulis || bayar;
    $('#tbl').innerHTML = shown.length ? `<table><thead><tr>${m.cols.map(c => `<th>${esc(c[0])}</th>`).join('')}${aksi ? '<th></th>' : ''}</tr></thead><tbody>` +
      shown.map((r, i) => `<tr class="${m.rowClass ? m.rowClass(r) : ''}">${m.cols.map(c => `<td>${cell(c[1](r))}</td>`).join('')}` +
        (aksi ? `<td class="act">${bayar && r.sisa > 0 ? `<button class="btn sm" data-a="pay" data-i="${i}">Catat pembayaran</button>` : ''}` +
          (tulis ? `<button class="btn ghost sm" data-a="edit" data-i="${i}">Ubah</button>` : '') +
          (tulis && !m.noDelete && ME.role === 'admin' ? `<button class="btn danger sm" data-a="del" data-i="${i}">Hapus</button>` : '') + '</td>' : '') + '</tr>').join('') + '</tbody></table>'
      : '<p class="muted" style="padding:1rem">Belum ada data. Tambahkan data pertama dengan tombol Tambah.</p>';
  }
  $('#q').oninput = draw;
  $('#tbl').onclick = async e => {
    const b = e.target.closest('button[data-a]'); if (!b) return;
    const r = shown[+b.dataset.i];
    if (b.dataset.a === 'edit') openForm(m, r, load);
    else if (b.dataset.a === 'pay') openPay(r, load);
    else if (b.dataset.a === 'del' && confirm('Hapus data ini? Tindakan tidak dapat dibatalkan.')) {
      const {error} = await sb.from(m.table).delete().eq('id', r.id);
      if (error) alert(pesan(error)); else load();
    }
  };
  const add = $('#add'); if (add) add.onclick = () => openForm(m, null, load);
  await load();
}
async function loadRef(name, rec) {
  const R = REF[name]; let q = sb.from(R.table).select(R.sel).order(R.order).limit(500);
  if (R.q) q = R.q(q, rec);
  const {data} = await q; return (data || []).map(o => [o.id, R.lab(o)]);
}
async function openForm(m, rec, done) {
  const dlg = $('#dlg');
  const refs = await Promise.all(m.fields.map(f => f.t === 'ref' ? loadRef(f.ref, rec) : null));
  const input = (f, i) => {
    let val = rec ? rec[f.k] : f.def;
    if (f.bool && rec) val = String(rec[f.k]);
    if (f.t === 'datetime') val = toLocalInput(rec ? rec[f.k] : null);
    const req = f.req ? 'required' : '', name = `name="${f.k}"`;
    if (f.t === 'select' || f.t === 'ref') {
      const opts = f.t === 'ref' ? refs[i] : f.opts;
      return `<select ${name} ${req}><option value="">${f.req ? 'Pilih...' : '-'}</option>${opts.map(o => `<option value="${esc(o[0])}" ${String(val ?? '') === String(o[0]) ? 'selected' : ''}>${esc(o[1])}</option>`).join('')}</select>`;
    }
    const type = f.t === 'datetime' ? 'datetime-local' : (f.t || 'text');
    return `<input ${name} type="${type}" ${req} ${f.t === 'number' ? 'min="0" step="any"' : ''} value="${esc(val ?? '')}">`;
  };
  dlg.innerHTML = `<form id="f"><h3>${rec ? 'Ubah' : 'Tambah'} ${esc(m.judul.toLowerCase())}</h3>` +
    m.fields.map((f, i) => `<label>${esc(f.l)}${input(f, i)}</label>`).join('') +
    '<p class="err" id="ferr"></p><div class="row"><button type="button" class="btn ghost" id="cancel">Batal</button><button class="btn">Simpan</button></div></form>';
  const f = $('#f');
  $('#cancel').onclick = () => dlg.close();
  f.onsubmit = async e => {
    e.preventDefault();
    const p = {};
    for (const fl of m.fields) {
      let x = f.elements[fl.k].value;
      if (x === '') x = null;
      else if (fl.t === 'number') x = Number(x);
      else if (fl.t === 'datetime') x = new Date(x).toISOString();
      else if (fl.bool) x = x === 'true';
      p[fl.k] = x;
    }
    const res = rec ? await sb.from(m.table).update(p).eq('id', rec.id) : await sb.from(m.table).insert(p);
    if (res.error) { $('#ferr').textContent = pesan(res.error); return; }
    dlg.close(); done();
  };
  dlg.showModal();
}
function openPay(r, done) {
  const dlg = $('#dlg');
  dlg.innerHTML = `<form id="f"><h3>Catat pembayaran</h3><p class="muted">${esc(r.pasien)} - sisa tagihan ${rp(r.sisa)}</p>
    <label>Jumlah (Rp)<input name="jumlah" type="number" min="1" max="${r.sisa}" step="any" required value="${r.sisa}"></label>
    <label>Metode<select name="metode">${['tunai', 'transfer', 'qris', 'klaim_bpjs', 'klaim_asuransi'].map(x => `<option value="${x}">${esc(label(x))}</option>`).join('')}</select></label>
    <p class="err" id="ferr"></p><div class="row"><button type="button" class="btn ghost" id="cancel">Batal</button><button class="btn">Simpan pembayaran</button></div></form>`;
  $('#cancel').onclick = () => dlg.close();
  $('#f').onsubmit = async e => {
    e.preventDefault();
    const f = e.target;
    const {error} = await sb.from('pembayaran').insert({tagihan_id: r.id, jumlah: Number(f.jumlah.value), metode: f.metode.value});
    if (error) { $('#ferr').textContent = pesan(error); return; }
    dlg.close(); done();
  };
  dlg.showModal();
}

/* ---------- halaman khusus ---------- */
const PAGES = {};
PAGES.dashboard = async v => {
  const [kpi, bed, stok, tun, hari] = await Promise.all([
    sb.from('v_dashboard').select('*').single(),
    sb.from('v_bed_detail').select('*').order('bangsal').order('no_bed'),
    sb.from('v_stok_kritis').select('*').limit(6),
    sb.from('v_tunggakan').select('*').order('sisa', {ascending: false}).limit(5),
    sb.from('v_kunjungan_harian').select('*')]);
  if (kpi.error) throw new Error(pesan(kpi.error));
  const k = kpi.data, wards = {};
  (bed.data || []).forEach(b => (wards[b.bangsal] = wards[b.bangsal] || []).push(b));
  const wardHtml = Object.entries(wards).map(([n, list]) => {
    const used = list.filter(b => b.status === 'terisi').length, aktif = list.filter(b => b.status !== 'maintenance').length;
    return `<div class="ward"><div class="ward-h"><b>${esc(n)}</b><span class="muted">${used} dari ${aktif} terisi${aktif ? ' (' + Math.round(100 * used / aktif) + '%)' : ''}</span></div>
      <div class="beds">${list.map(b => `<div class="bed ${esc(b.status)}" title="${esc(b.bangsal + ' ' + b.no_bed + ': ' + label(b.status))}">${esc(b.no_bed.split('-').pop())}</div>`).join('')}</div></div>`;
  }).join('');
  const max = Math.max(1, ...(hari.data || []).map(h => h.jumlah));
  v.innerHTML = head('Dashboard') + `<div class="kpis">
    <div class="kpi"><b>${num(k.pasien_dirawat)}</b><span>Pasien sedang dirawat</span></div>
    <div class="kpi"><b>${k.okupansi_bed ?? 0}%</b><span>Tempat tidur terisi</span></div>
    <div class="kpi"><b>${num(k.kunjungan_hari_ini)}</b><span>Kunjungan hari ini</span></div>
    <div class="kpi"><b>${k.los_30h ?? '-'}</b><span>Rata-rata hari rawat (30 hari)</span></div>
    <div class="kpi"><b>${rp(k.piutang)}</b><span>Tagihan belum lunas</span></div>
    <div class="kpi"><b>${num(k.obat_kritis)}</b><span>Obat di bawah stok minimum</span></div></div>
    <div class="card"><h2>Peta tempat tidur</h2>${wardHtml || '<p class="muted">Belum ada tempat tidur. Tambahkan di menu Tempat tidur.</p>'}
      <div class="legend"><span><i style="background:var(--bed-free)"></i>Tersedia</span><span><i style="background:var(--bed-used)"></i>Terisi</span>
      <span><i style="background:var(--bed-care)"></i>Perawatan</span><span><i style="background:var(--bed-off)"></i>Maintenance</span></div></div>
    <div class="cols">
      <div class="card"><h2>Kunjungan 7 hari terakhir</h2><div class="bars">${(hari.data || []).map(h =>
        `<div><span>${h.jumlah}</span><i style="height:${Math.round(100 * h.jumlah / max)}%"></i><span class="muted">${new Date(h.tanggal + 'T00:00:00').toLocaleDateString('id-ID', {weekday: 'short'})}</span></div>`).join('')}</div></div>
      <div class="card"><h2>Obat hampir habis</h2><ul class="list">${(stok.data || []).map(o => `<li><span>${esc(o.nama)}</span><b>${num(o.stok)} / ${num(o.stok_minimum)}</b></li>`).join('') || '<li class="muted">Semua stok aman.</li>'}</ul></div>
      ${['admin', 'kasir', 'manajemen', 'pendaftaran'].includes(ME.role) ? `<div class="card"><h2>Tagihan lewat jatuh tempo</h2><ul class="list">${(tun.data || []).map(t =>
        `<li><span>${esc(t.pasien)}<br><small class="muted">${esc(t.no_kunjungan)} - ${t.hari_terlambat} hari</small></span><b>${rp(t.sisa)}</b></li>`).join('') || '<li class="muted">Tidak ada tunggakan.</li>'}</ul></div>` : ''}
    </div>`;
};
PAGES.analisis = async v => {
  const {data, error} = await sb.from('v_analisis_pasien').select('*').order('skor', {ascending: false}).order('tunggakan', {ascending: false}).limit(300);
  if (error) throw new Error(pesan(error));
  v.innerHTML = head('Analisis pasien') + `<div class="note warn">Skor ini membantu perencanaan pulang dan kelengkapan administrasi. Jangan dipakai untuk menolak atau menunda pelayanan gawat darurat.
    Skor = 2 x kunjungan rawat inap ulang dalam 30 hari + 1 bila rawat inap 3 kali atau lebih dalam 12 bulan + 1 bila ada tagihan lewat jatuh tempo.</div>
    <div class="bar"><input id="q" type="search" placeholder="Cari pasien"><select id="lv"><option value="">Semua level</option><option value="tinggi">Tinggi</option><option value="sedang">Sedang</option><option value="rendah">Rendah</option></select></div><div class="tbl" id="tbl"></div>`;
  const draw = () => {
    const t = $('#q').value.toLowerCase(), lv = $('#lv').value;
    const rows = data.filter(r => (!lv || r.level === lv) && (!t || (r.nama + ' ' + r.no_rm).toLowerCase().includes(t)));
    $('#tbl').innerHTML = `<table><thead><tr><th>Pasien</th><th>Penjamin</th><th>Kunjungan 12 bln</th><th>Rawat inap</th><th>Rawat inap ulang 30 hari</th><th>Tunggakan</th><th>Level</th><th>Saran</th></tr></thead><tbody>` +
      rows.map(r => `<tr><td>${esc(r.nama)}<br><small class="muted">${esc(r.no_rm)}</small></td><td>${esc(label(r.penjamin))}</td><td>${r.kunjungan_12bln}</td><td>${r.rawat_inap_12bln}</td><td>${r.readmisi_30h}</td><td>${rp(r.tunggakan)}</td><td>${badge(r.level).h}</td><td>${esc(r.rekomendasi)}</td></tr>`).join('') + '</tbody></table>';
  };
  $('#q').oninput = draw; $('#lv').onchange = draw; draw();
};
const LAPORAN = [['Daftar pasien', 'pasien'], ['Kunjungan', 'v_kunjungan_detail'], ['Tagihan', 'v_tagihan_detail'], ['Tagihan lewat jatuh tempo', 'v_tunggakan'],
  ['Stok obat kritis', 'v_stok_kritis'], ['Okupansi bangsal', 'v_okupansi_bangsal'], ['Analisis pasien', 'v_analisis_pasien']];
PAGES.laporan = async v => {
  v.innerHTML = head('Laporan') + '<p class="muted">Unduh data dalam format CSV untuk dibuka di Excel. Isi laporan mengikuti hak akses peran Anda.</p><div class="rep">' +
    LAPORAN.map((r, i) => `<div class="card"><b>${esc(r[0])}</b><div class="row" style="justify-content:flex-start"><button class="btn sm" data-i="${i}">Unduh CSV</button></div></div>`).join('') + '</div><p class="err" id="rerr"></p>';
  v.onclick = async e => {
    const b = e.target.closest('button[data-i]'); if (!b) return;
    const [nama, src] = LAPORAN[+b.dataset.i]; b.disabled = true;
    try { await exportCsv(src, nama); $('#rerr').textContent = ''; } catch (x) { $('#rerr').textContent = pesan(x); }
    b.disabled = false;
  };
};
async function exportCsv(src, nama) {
  let all = [];
  for (let p = 0; p < 20; p++) {
    const {data, error} = await sb.from(src).select('*').range(p * 1000, p * 1000 + 999);
    if (error) throw error;
    all = all.concat(data); if (data.length < 1000) break;
  }
  if (!all.length) throw new Error('Tidak ada data untuk diunduh.');
  const cols = Object.keys(all[0]);
  const f = x => { let s = x == null ? '' : String(x); if (/^[=+\-@]/.test(s)) s = "'" + s; return '"' + s.replace(/"/g, '""') + '"'; };
  const csv = '\ufeff' + [cols.join(',')].concat(all.map(r => cols.map(c => f(r[c])).join(','))).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([csv], {type: 'text/csv;charset=utf-8'}));
  a.download = `${nama.toLowerCase().replace(/\s+/g, '_')}_${new Date().toISOString().slice(0, 10)}.csv`;
  a.click(); URL.revokeObjectURL(a.href);
}
init();
</script>
</body>
</html>
"""


def index_html() -> str:
    return INDEX_HTML.replace("__APP_NAME__", APP_NAME)


# --------------------------------------------------------------------------
# 5. README, validasi, penulisan file
# --------------------------------------------------------------------------
README = """# SIM RS Sardjito (Supabase)

Proyek ini dihasilkan oleh `build.py`. Seluruh data contoh adalah fiktif.
Jangan memasukkan data pasien nyata sebelum ada persetujuan RS, kajian keamanan,
dan kepatuhan terhadap UU PDP serta aturan rekam medis elektronik.

## Langkah

1. Buat proyek di https://supabase.com lalu salin Project URL dan anon/publishable key
   (Project Settings > API). Jangan pernah memakai service_role / secret key di web.
2. Jalankan skema: buka SQL Editor, tempel isi `supabase/migrations/%(mig)s`, lalu Run.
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

- `supabase/migrations/%(mig)s` : tabel, trigger, view, RLS, audit
- `supabase/seed.sql` : data dummy (aman dijalankan ulang, mengosongkan tabel bisnis)
- `web/` : aplikasi statis (supabase-js dari CDN, tanpa build step)
"""


def validate(schema: str, seed: str, html: str, config: str) -> list[str]:
    errs = []
    if schema.count("$$") % 2:
        errs.append("Jumlah penanda $$ pada skema ganjil.")
    created = set(re.findall(r"create table public\.(\w+)", schema))
    rls = set(re.findall(r"alter table public\.(\w+) enable row level security", schema))
    if created != rls:
        errs.append(f"Tabel tanpa RLS: {sorted(created - rls)}; RLS tanpa tabel: {sorted(rls - created)}")
    for t in created - {"profiles", "audit_log"}:
        if t not in ACCESS:
            errs.append(f"Tabel {t} belum ada di matriks ACCESS.")
    if "@@" in schema or "__APP_NAME__" in html:
        errs.append("Placeholder template belum terganti.")
    for name, blob in (("web", html + config), ("seed", seed)):
        if re.search(r"service_role|sb_secret_", blob):
            errs.append(f"Kunci rahasia terdeteksi pada {name}.")
    return errs


def check_key(key: str) -> None:
    if key.startswith("sb_secret_"):
        sys.exit("DITOLAK: itu secret key. Pakai anon/publishable key saja.")
    parts = key.split(".")
    if len(parts) == 3:
        try:
            pad = parts[1] + "=" * (-len(parts[1]) % 4)
            if json.loads(base64.urlsafe_b64decode(pad)).get("role") == "service_role":
                sys.exit("DITOLAK: itu service_role key. Pakai anon key saja.")
        except (ValueError, json.JSONDecodeError):
            pass


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=f"Generator {APP_NAME} untuk Supabase")
    ap.add_argument("--out", default="dist", help="folder keluaran (default: dist)")
    ap.add_argument("--supabase-url", default=os.environ.get("SUPABASE_URL", ""))
    ap.add_argument("--anon-key", default=os.environ.get("SUPABASE_ANON_KEY", ""))
    ap.add_argument("--no-seed", action="store_true", help="jangan buat seed.sql")
    ap.add_argument("--serve", action="store_true", help="jalankan server lokal setelah build")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()

    url = a.supabase_url.strip() or "ISI_SUPABASE_URL"
    key = a.anon_key.strip() or "ISI_ANON_KEY"
    if a.anon_key:
        check_key(key)
    if url.startswith("ISI_") or key.startswith("ISI_"):
        print("Peringatan: URL / anon key belum diisi; edit web/config.js nanti.", file=sys.stderr)

    schema, seed, html = schema_sql(), seed_sql(), index_html()
    config = "window.APP_CONFIG = " + json.dumps(
        {"SUPABASE_URL": url, "SUPABASE_ANON_KEY": key}, indent=2) + ";\n"
    errs = validate(schema, seed, html, config)
    if errs:
        sys.exit("Validasi gagal:\n- " + "\n- ".join(errs))

    out = Path(a.out)
    write(out / "supabase" / "migrations" / MIGRATION_NAME, schema)
    if not a.no_seed:
        write(out / "supabase" / "seed.sql", seed)
    write(out / "web" / "index.html", html)
    write(out / "web" / "config.js", config)
    write(out / "README.md", README % {"mig": MIGRATION_NAME})
    print(f"Selesai. Keluaran di {out.resolve()}")
    for p in sorted(out.rglob("*")):
        if p.is_file():
            print(f"  {p.relative_to(out)}  ({p.stat().st_size:,} byte)")

    if a.serve:
        import functools
        import http.server
        h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out / "web"))
        print(f"Server lokal: http://localhost:{a.port}  (Ctrl+C untuk berhenti)")
        http.server.ThreadingHTTPServer(("", a.port), h).serve_forever()


if __name__ == "__main__":
    main()
