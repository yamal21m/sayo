-- 2026-12-09 (1/2, rev2) 매매 체크(trade_checks) 서버 측 도배·금지어 방어
--  · 기존 CHECK 제약(닉네임 1~12자·코멘트 60자·URL 차단)은 그대로 두고 BEFORE INSERT 트리거만 추가한다.
--  · 오류 메시지 코드: invalid_nickname / invalid_comment / blank_comment / banned_word /
--    rate_limit_nickname / rate_limit_global  (PostgREST 는 P0001 + message 로 돌려준다)
--  · rev2: 공백만 있는 코멘트는 정규화로 삼키지 않고 blank_comment 로 거절한다(검사는 trim 전 원문 기준).
--  · 금지어는 한글을 U& 이스케이프로 적었다: 씨발 시발 ㅅㅂ 병신 좆 새끼 오픈채팅 텔레그램 리딩방 수익보장 폭등주 무료상담

create or replace function public.tc_guard() returns trigger
language plpgsql security definer set search_path=public as $f$
declare
  bans text[] := array[
    U&'\c528\bc1c', U&'\c2dc\bc1c', U&'\3145\3142', U&'\bcd1\c2e0', U&'\c886', U&'\c0c8\b07c',
    U&'\c624\d508\cc44\d305', U&'\d154\b808\adf8\b7a8', U&'\b9ac\b529\bc29',
    U&'\c218\c775\bcf4\c7a5', U&'\d3ed\b4f1\c8fc', U&'\bb34\b8cc\c0c1\b2f4',
    'fuck', 'shit', 'bitch', 'asshole', 'casino'
  ];
  w text;
  n int;
begin
  if new.nickname is null or btrim(new.nickname) = '' then
    raise exception 'invalid_nickname';
  end if;
  if coalesce(new.comment, '') <> ''
     and btrim(translate(coalesce(new.comment, ''), chr(9)||chr(10)||chr(13), chr(32))) = '' then
    raise exception 'blank_comment';
  end if;
  new.nickname := btrim(new.nickname);
  new.comment := coalesce(btrim(new.comment), '');
  if char_length(new.nickname) > 12 then
    raise exception 'invalid_nickname';
  end if;
  if char_length(new.comment) > 60 then
    raise exception 'invalid_comment';
  end if;
  foreach w in array bans loop
    if position(w in lower(new.nickname||chr(32)||new.comment)) > 0 then
      raise exception 'banned_word';
    end if;
  end loop;
  select count(*) into n from trade_checks
    where created_at > now() - interval '30 seconds' and lower(btrim(nickname)) = lower(new.nickname);
  if n > 0 then
    raise exception 'rate_limit_nickname';
  end if;
  select count(*) into n from trade_checks where created_at > now() - interval '5 seconds';
  if n >= 3 then
    raise exception 'rate_limit_global';
  end if;
  select count(*) into n from trade_checks where created_at > now() - interval '1 minute';
  if n >= 15 then
    raise exception 'rate_limit_global';
  end if;
  return new;
end $f$;
