-- 구독. id는 기기에만 있는 비밀값의 해시라서, 이 표만으로는 구독을 바꾸거나 지울 수 없다.
CREATE TABLE IF NOT EXISTS subs (
  id       TEXT PRIMARY KEY,
  endpoint TEXT NOT NULL UNIQUE,
  p256dh   TEXT NOT NULL,
  auth     TEXT NOT NULL,
  favs     TEXT NOT NULL,              -- 단지 id 목록(JSON)
  kinds    TEXT NOT NULL,              -- 켠 알림 종류(JSON)
  created  TEXT NOT NULL,              -- 등록한 날(한국 날짜). 그날까지의 일은 보내지 않는다
  last_day TEXT NOT NULL DEFAULT '',   -- 마지막으로 보낸 날. 하루 한 번만 보내는 기준
  seen     TEXT NOT NULL DEFAULT '[]'  -- 이미 다룬 일의 id(JSON)
);
-- 하루 요청 횟수. 접속 주소는 비밀값과 섞은 해시로만 적고 다음 날 지운다.
CREATE TABLE IF NOT EXISTS hits (
  day TEXT NOT NULL,
  key TEXT NOT NULL,
  n   INTEGER NOT NULL,
  PRIMARY KEY (day, key)
);
