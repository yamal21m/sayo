-- 2026-12-09 (2/2) 방문자 수 카운터 — countapi 의존 제거, Supabase 집계로 이전
--  · 누구도 테이블을 직접 읽거나 쓰지 못한다(RLS 켜짐 + 정책 없음). SECURITY DEFINER RPC 만 열어 둔다.
--  · record_visit(p_count) : true 면 오늘(KST) 카운트 +1, false 면 조회만. {today,total,date} 반환

create table if not exists public.site_visits (
  visit_date date primary key,
  count      bigint not null default 0,
  updated_at timestamptz not null default now()
);

alter table public.site_visits enable row level security;

create or replace function public.record_visit(p_count boolean default true) returns jsonb
language plpgsql security definer set search_path=public as $f$
declare
  d date := (now() at time zone 'Asia/Seoul')::date;
  t bigint;
  tot bigint;
begin
  if coalesce(p_count, true) then
    insert into public.site_visits as sv (visit_date, count) values (d, 1)
      on conflict (visit_date) do update set count = sv.count + 1, updated_at = now();
  end if;
  select coalesce(count, 0) into t from public.site_visits where visit_date = d;
  select coalesce(sum(count), 0) into tot from public.site_visits;
  return jsonb_build_object('today', coalesce(t, 0), 'total', tot, 'date', d);
end $f$;

grant execute on function public.record_visit(boolean) to anon, authenticated;

-- 기존 countapi 수치 이어받기: 누적 715(오늘 150 포함) → 기준일 565 + 오늘 150
insert into public.site_visits (visit_date, count) values
  ('2026-11-01', 565),
  ('2026-12-09', 150)
on conflict (visit_date) do nothing;
