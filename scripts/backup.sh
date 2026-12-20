#!/usr/bin/env bash
# 공동 작업 서버 백업: 백엔드 DB, 봇 DB, 업로드 파일(objects).
#
#   scripts/backup.sh            # 저장소 루트의 .env를 읽는다
#
# - SQLite는 실행 중에도 일관된 사본이 나오도록 VACUUM INTO / sqlite3 backup API로 뜬다.
# - 뜬 사본은 무결성 검사(PRAGMA integrity_check)를 통과해야 남긴다.
# - 보관: 최근 48시간은 전부, 그 이전은 하루 첫 백업만, BACKUP_KEEP_DAYS(기본 14일) 지나면 삭제.
# - BACKUP_PASSPHRASE_FILE이 있으면 gpg 대칭 암호화(.gpg)로 저장한다.
# - 임시 선택·접속 같은 실시간 상태는 DB에 없으므로 백업 대상이 아니다(설계안 v3 15장).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
env_value() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -n1 || true; }

BACKUP_DIR="${BACKUP_DIR:-$(env_value BACKUP_DIR)}"; BACKUP_DIR="${BACKUP_DIR:-$ROOT/backups}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-$(env_value BACKUP_KEEP_DAYS)}"; KEEP_DAYS="${KEEP_DAYS:-14}"
PASSPHRASE_FILE="${BACKUP_PASSPHRASE_FILE:-$(env_value BACKUP_PASSPHRASE_FILE)}"
PROJECT="$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"

STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="$BACKUP_DIR/$STAMP"
umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
WORK="$(mktemp -d "$BACKUP_DIR/.partial-$STAMP-XXXX")"
trap 'rm -rf "$WORK"' EXIT

check_sqlite() {
  python3 - "$1" <<'PY'
import sqlite3, sys
# immutable=1: 검사하면서 -wal/-shm 파일을 만들지 않게 한다.
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro&immutable=1", uri=True)
result = db.execute("PRAGMA integrity_check").fetchone()[0]
tables = db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
if result != "ok" or tables == 0:
    sys.exit(f"integrity check failed for {sys.argv[1]}: {result}, tables={tables}")
PY
}

running() { [ -n "$(docker compose ps --status running -q "$1" 2>/dev/null)" ]; }

# 1) 백엔드 DB
if ! running backend; then echo "backend is not running" >&2; exit 1; fi
docker compose exec -T backend sh -c '
  rm -f /tmp/backup.sqlite
  node -e "const D=require(\"node:sqlite\").DatabaseSync; const d=new D(process.env.DATA_DIRECTORY+\"/caelestis.sqlite\"); d.exec(\"VACUUM INTO '"'"'/tmp/backup.sqlite'"'"'\"); d.close()"
  cat /tmp/backup.sqlite; rm -f /tmp/backup.sqlite' > "$WORK/backend.sqlite"
check_sqlite "$WORK/backend.sqlite"

# 2) 봇 DB (봇을 쓰지 않으면 건너뜀). 봇 DB는 WAL 모드라 본 파일만 복사하면 안 되고,
#    sqlite backup API로 독립된 사본(journal_mode=DELETE)을 만든다.
BOT_COPY='
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst); dst.execute("PRAGMA journal_mode=DELETE"); dst.close(); src.close()'
if running bot; then
  docker compose exec -T bot sh -c "python -c '$BOT_COPY' /data/bot.sqlite /tmp/backup.sqlite && cat /tmp/backup.sqlite && rm -f /tmp/backup.sqlite" > "$WORK/bot.sqlite"
  check_sqlite "$WORK/bot.sqlite"
elif docker volume inspect "${PROJECT}_botdata" >/dev/null 2>&1; then
  # 봇이 멈춰 있으면 파일이 바뀌지 않으므로 본 파일과 -wal/-shm을 함께 꺼내 여기서 사본을 만든다.
  RAW="$WORK/.botraw"; mkdir -p "$RAW"
  docker run --rm -v "${PROJECT}_botdata:/d:ro" alpine sh -c 'cd /d && ls bot.sqlite* >/dev/null 2>&1 && tar -cf - bot.sqlite*' | tar -xf - -C "$RAW" || true
  if [ -f "$RAW/bot.sqlite" ]; then
    python3 -c "$BOT_COPY" "$RAW/bot.sqlite" "$WORK/bot.sqlite"
    check_sqlite "$WORK/bot.sqlite"
  fi
  rm -rf "$RAW"
fi

# 3) 업로드 파일
docker run --rm -v "${PROJECT}_objects:/o:ro" alpine tar -C /o -czf - . > "$WORK/objects.tar.gz"
tar -tzf "$WORK/objects.tar.gz" >/dev/null

for f in "$WORK"/*.sqlite; do [ -f "$f" ] && gzip "$f"; done
if [ -n "$PASSPHRASE_FILE" ]; then
  for f in "$WORK"/*.gz; do
    gpg --batch --yes --quiet --pinentry-mode loopback --passphrase-file "$PASSPHRASE_FILE" \
      --symmetric --cipher-algo AES256 -o "$f.gpg" "$f"
    rm -f "$f"
  done
fi
(cd "$WORK" && sha256sum -- * > SHA256SUMS)
mv "$WORK" "$OUT"
trap - EXIT

# 보관 정리: 48시간 이내 전부, 그 이전은 하루 첫 백업만, KEEP_DAYS 초과 삭제.
python3 - "$BACKUP_DIR" "$KEEP_DAYS" <<'PY'
import datetime as dt, os, re, shutil, sys
root, keep_days = sys.argv[1], int(sys.argv[2])
now = dt.datetime.now()
seen_days = set()
for name in sorted(os.listdir(root)):
    if not re.fullmatch(r"\d{8}-\d{6}", name):
        continue
    at = dt.datetime.strptime(name, "%Y%m%d-%H%M%S")
    age = now - at
    first_of_day = at.date() not in seen_days
    seen_days.add(at.date())
    if age > dt.timedelta(days=keep_days) or (age > dt.timedelta(hours=48) and not first_of_day):
        shutil.rmtree(os.path.join(root, name))
PY

echo "backup ok: $OUT ($(du -sh "$OUT" | cut -f1))"
