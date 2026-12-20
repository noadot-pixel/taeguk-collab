#!/usr/bin/env bash
# 백업 하나를 되돌린다. 서비스를 멈추고 볼륨 내용을 백업으로 바꾼 뒤 다시 띄운다.
#
#   scripts/restore.sh backups/20261220-030000 --yes
#
# 되돌린 뒤 확인할 것(설계안 v3 15장): 백업 이후에 있었던 밴·토큰 회수·계정 해제는
# 백업에 없다. 외부 접속을 다시 열기 전에 봇 로그 채널을 보고 그 처리들을 다시 해야 한다.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$(cd "${1:?usage: restore.sh <backup-dir> --yes}" && pwd)"
[ "${2:-}" = "--yes" ] || { echo "기존 데이터를 덮어씁니다. 확인했다면 --yes를 붙이세요." >&2; exit 1; }
cd "$ROOT"
env_value() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -n1 || true; }
PASSPHRASE_FILE="${BACKUP_PASSPHRASE_FILE:-$(env_value BACKUP_PASSPHRASE_FILE)}"
PROJECT="$(docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"

(cd "$SRC" && sha256sum -c --quiet SHA256SUMS)
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
for f in "$SRC"/*; do
  case "$f" in
    *.gpg) gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$PASSPHRASE_FILE" -d -o "$WORK/$(basename "${f%.gpg}")" "$f" ;;
    *SHA256SUMS) ;;
    *) cp "$f" "$WORK/" ;;
  esac
done
gunzip -f "$WORK"/*.sqlite.gz

docker compose --profile bot stop
restore_file() { # volume, file, target name
  docker run --rm -v "${PROJECT}_$1:/d" -v "$WORK:/src:ro" alpine sh -c \
    "rm -f /d/$3 /d/$3-wal /d/$3-shm && cp /src/$2 /d/$3 && chown 1000:1000 /d/$3"
}
restore_file data backend.sqlite caelestis.sqlite
[ -f "$WORK/bot.sqlite" ] && docker run --rm -v "${PROJECT}_botdata:/d" -v "$WORK:/src:ro" alpine sh -c \
  "rm -f /d/bot.sqlite /d/bot.sqlite-wal /d/bot.sqlite-shm && cp /src/bot.sqlite /d/bot.sqlite && chown 10001 /d/bot.sqlite"
docker run --rm -v "${PROJECT}_objects:/o" -v "$WORK:/src:ro" alpine sh -c \
  "find /o -mindepth 1 -delete && tar -C /o -xzf /src/objects.tar.gz && chown -R 1000:1000 /o"
docker compose up -d
echo "restored from $SRC"
