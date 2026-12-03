-- Supabase / PostgreSQL + PostGIS schema for sharing results.
-- Run once in the Supabase SQL editor. `python -m stormrisk push-db` then replaces the table contents.
-- Geometries are WGS84 (EPSG:4326).

create extension if not exists postgis;

create table if not exists spots (
  spot_id text primary key,
  name text,
  names text,
  sources text,
  n_lists integer,
  underpass integer,
  local_area_km2 double precision,
  drain_area_km2 double precision,
  depression_depth_m double precision,
  hand_m double precision,
  built_share_up double precision,
  threshold_60min_mm double precision,   -- wettest-hour rain at which flood probability crosses 0.5
  threshold_storm_mm double precision,
  p_at_50mm double precision,
  geometry geometry(Point, 4326)
);

create table if not exists road_segments (
  seg_id text primary key,
  road_id text,
  road_name text,
  highway text,
  road_rank integer,
  road_width_m double precision,
  tunnel integer,
  length_m double precision,
  geometry geometry(LineString, 4326)
);

create table if not exists storms (
  storm_id text primary key,
  start timestamp,
  "end" timestamp,
  duration_h double precision,
  season integer,
  month integer,
  max_total_mm double precision,
  max_60min_mm double precision,
  n_gauges_wet integer
);

create table if not exists waterlogging_labels (
  spot_id text references spots(spot_id),
  storm_id text references storms(storm_id),
  y integer,
  weight double precision,
  sources text,
  first_report timestamp,
  primary key (spot_id, storm_id)
);

create table if not exists live_spot_risk (
  spot_id text references spots(spot_id),
  p_water double precision,
  top_reasons text
);

-- citizen reports collected by a hosted version of the app
create table if not exists citizen_reports (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz default now(),
  kind text check (kind in ('water', 'tree')),
  note text,
  photo_url text,
  geometry geometry(Point, 4326)
);

create index if not exists spots_gix on spots using gist (geometry);
create index if not exists segments_gix on road_segments using gist (geometry);
create index if not exists reports_gix on citizen_reports using gist (geometry);

-- Read-only public access for the map; writes only with the service key.
alter table spots enable row level security;
alter table road_segments enable row level security;
alter table storms enable row level security;
alter table live_spot_risk enable row level security;
alter table citizen_reports enable row level security;
create policy "public read spots" on spots for select using (true);
create policy "public read segments" on road_segments for select using (true);
create policy "public read storms" on storms for select using (true);
create policy "public read live" on live_spot_risk for select using (true);
create policy "public insert reports" on citizen_reports for insert with check (kind in ('water', 'tree'));
create policy "public read reports" on citizen_reports for select using (true);
