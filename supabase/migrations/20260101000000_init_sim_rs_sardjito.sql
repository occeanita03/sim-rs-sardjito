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
alter table public.poli enable row level security;
create policy "poli_select" on public.poli for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "poli_insert" on public.poli for insert to authenticated with check ((select public.has_role(array['admin']::public.app_role[])));
create policy "poli_update" on public.poli for update to authenticated using ((select public.has_role(array['admin']::public.app_role[]))) with check ((select public.has_role(array['admin']::public.app_role[])));
create policy "poli_delete" on public.poli for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.dokter enable row level security;
create policy "dokter_select" on public.dokter for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "dokter_insert" on public.dokter for insert to authenticated with check ((select public.has_role(array['admin']::public.app_role[])));
create policy "dokter_update" on public.dokter for update to authenticated using ((select public.has_role(array['admin']::public.app_role[]))) with check ((select public.has_role(array['admin']::public.app_role[])));
create policy "dokter_delete" on public.dokter for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.bangsal enable row level security;
create policy "bangsal_select" on public.bangsal for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "bangsal_insert" on public.bangsal for insert to authenticated with check ((select public.has_role(array['admin']::public.app_role[])));
create policy "bangsal_update" on public.bangsal for update to authenticated using ((select public.has_role(array['admin']::public.app_role[]))) with check ((select public.has_role(array['admin']::public.app_role[])));
create policy "bangsal_delete" on public.bangsal for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.tempat_tidur enable row level security;
create policy "tempat_tidur_select" on public.tempat_tidur for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "tempat_tidur_insert" on public.tempat_tidur for insert to authenticated with check ((select public.has_role(array['admin','perawat']::public.app_role[])));
create policy "tempat_tidur_update" on public.tempat_tidur for update to authenticated using ((select public.has_role(array['admin','perawat']::public.app_role[]))) with check ((select public.has_role(array['admin','perawat']::public.app_role[])));
create policy "tempat_tidur_delete" on public.tempat_tidur for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.pasien enable row level security;
create policy "pasien_select" on public.pasien for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "pasien_insert" on public.pasien for insert to authenticated with check ((select public.has_role(array['admin','pendaftaran']::public.app_role[])));
create policy "pasien_update" on public.pasien for update to authenticated using ((select public.has_role(array['admin','pendaftaran']::public.app_role[]))) with check ((select public.has_role(array['admin','pendaftaran']::public.app_role[])));
create policy "pasien_delete" on public.pasien for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.kunjungan enable row level security;
create policy "kunjungan_select" on public.kunjungan for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "kunjungan_insert" on public.kunjungan for insert to authenticated with check ((select public.has_role(array['admin','pendaftaran','dokter','perawat']::public.app_role[])));
create policy "kunjungan_update" on public.kunjungan for update to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat']::public.app_role[]))) with check ((select public.has_role(array['admin','pendaftaran','dokter','perawat']::public.app_role[])));
create policy "kunjungan_delete" on public.kunjungan for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.obat enable row level security;
create policy "obat_select" on public.obat for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "obat_insert" on public.obat for insert to authenticated with check ((select public.has_role(array['admin','farmasi']::public.app_role[])));
create policy "obat_update" on public.obat for update to authenticated using ((select public.has_role(array['admin','farmasi']::public.app_role[]))) with check ((select public.has_role(array['admin','farmasi']::public.app_role[])));
create policy "obat_delete" on public.obat for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.resep_item enable row level security;
create policy "resep_item_select" on public.resep_item for select to authenticated using ((select public.has_role(array['admin','pendaftaran','dokter','perawat','farmasi','kasir','manajemen']::public.app_role[])));
create policy "resep_item_insert" on public.resep_item for insert to authenticated with check ((select public.has_role(array['admin','dokter','farmasi']::public.app_role[])));
create policy "resep_item_update" on public.resep_item for update to authenticated using ((select public.has_role(array['admin','dokter','farmasi']::public.app_role[]))) with check ((select public.has_role(array['admin','dokter','farmasi']::public.app_role[])));
create policy "resep_item_delete" on public.resep_item for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.tagihan enable row level security;
create policy "tagihan_select" on public.tagihan for select to authenticated using ((select public.has_role(array['admin','kasir','manajemen','pendaftaran']::public.app_role[])));
create policy "tagihan_insert" on public.tagihan for insert to authenticated with check ((select public.has_role(array['admin','kasir']::public.app_role[])));
create policy "tagihan_update" on public.tagihan for update to authenticated using ((select public.has_role(array['admin','kasir']::public.app_role[]))) with check ((select public.has_role(array['admin','kasir']::public.app_role[])));
create policy "tagihan_delete" on public.tagihan for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

alter table public.pembayaran enable row level security;
create policy "pembayaran_select" on public.pembayaran for select to authenticated using ((select public.has_role(array['admin','kasir','manajemen']::public.app_role[])));
create policy "pembayaran_insert" on public.pembayaran for insert to authenticated with check ((select public.has_role(array['admin','kasir']::public.app_role[])));
create policy "pembayaran_update" on public.pembayaran for update to authenticated using ((select public.has_role(array['admin','kasir']::public.app_role[]))) with check ((select public.has_role(array['admin','kasir']::public.app_role[])));
create policy "pembayaran_delete" on public.pembayaran for delete to authenticated using ((select public.has_role(array['admin']::public.app_role[])));

create trigger audit_pasien after insert or update or delete on public.pasien for each row execute function public.audit_trigger();
create trigger audit_kunjungan after insert or update or delete on public.kunjungan for each row execute function public.audit_trigger();
create trigger audit_pembayaran after insert or update or delete on public.pembayaran for each row execute function public.audit_trigger();
create trigger audit_profiles after insert or update or delete on public.profiles for each row execute function public.audit_trigger();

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
