"""다른 인증 봇의 기록을 가져와 재인증 없이 '공동 작업 계정'으로 등록한다(일회성).

미르봇 verified_members.json 형식을 읽는다: {"<디스코드ID>": {"name", "wplace_id", "coords"}}.
원본 파일은 읽기만 한다. 토큰은 발급하지 않으니 사용자가 /토큰재발급으로 받으면 된다.

    python import_verified_members.py /path/verified_members.json [--db /data/bot.sqlite] [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys

from store import Store


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("--db", default="/data/bot.sqlite")
    parser.add_argument("--source-name", default="mirbot")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    with open(args.source, encoding="utf-8") as f:
        members = json.load(f)
    if not isinstance(members, dict):
        print("형식이 다릅니다: 최상위가 객체여야 합니다", file=sys.stderr)
        return 1

    store = Store(":memory:" if args.dry_run else args.db)
    imported = skipped = invalid = 0
    for discord_id, entry in members.items():
        wplace_id = entry.get("wplace_id") if isinstance(entry, dict) else None
        name = entry.get("name") if isinstance(entry, dict) else None
        if not discord_id.isdigit() or not isinstance(wplace_id, int) or not isinstance(name, str):
            invalid += 1
            continue
        coords = entry.get("coords")
        coords_text = ",".join(str(int(c)) for c in coords) if isinstance(coords, list) and len(coords) == 4 else None
        if store.import_active(discord_id, wplace_id, name, coords_text, args.source_name):
            imported += 1
        else:
            skipped += 1
    if not args.dry_run:
        store.audit("import", "import", args.source_name, f"{imported} imported, {skipped} skipped, {invalid} invalid")
    print(f"가져옴 {imported}, 건너뜀(중복·충돌) {skipped}, 형식 오류 {invalid}{' (dry-run)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
