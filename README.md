# 공동 작업 서버 (Caelestis 기반)

wplace.live 얼라이언스가 **자기 서버 한 대에 직접 띄워 쓰는** 공동 작업 도구입니다.
공용 서비스가 아니라, 이 저장소를 받아 각자 서버에 설치하고 한 디스코드 서버에 고정해서 씁니다.

- **공동 작업 서버**(`core/`): [Caelestis](https://github.com/mia-cx/Caelestis)의 백엔드·대시보드·유저스크립트를
  한 릴리스에 고정해 가져와 다시 조립한 것. 도안 공유, 구역 선점, 다른 사람이 작업 중인 칸 표시, 진행률.
- **인증 봇**(`bot/`): 디스코드 멤버가 본인 wplace 계정을 증명하면 그 계정에만 쓸 수 있는 토큰을 DM으로 줍니다.
  밴·탈퇴·역할 회수 시 토큰을 회수하고 접속을 끊습니다.
- **백업**(`scripts/backup.sh`): 매시간, 무결성 검사 후 보관.

원본 Caelestis에서 무엇을 왜 바꿨는지는 [docs/MODIFICATIONS.md](docs/MODIFICATIONS.md)에 정리돼 있습니다.

## 작동 방식

```
디스코드 멤버 ──/계정등록 (본인이 칠한 픽셀 링크)──▶ 인증 봇 ──wplace에 "그 칸을 누가 칠했나" 조회
                                                       │
관리자 ◀──검토 채널에 승인/거절 버튼────────────────────┘
   │ 승인
   ▼
인증 봇 ──토큰 발급(라벨 끝 [wplace:번호])──▶ 공동 작업 서버
   │
   └──DM: 유저스크립트 설치 주소, 서버 주소, 토큰 ──▶ 멤버가 wplace.live에서 접속
```

- 토큰은 **그 wplace 계정 전용**입니다. 다른 번호로 접속하거나 구역을 잡으려 하면 서버가 거부합니다
  (원래 Caelestis는 클라이언트가 보내는 번호를 그대로 믿습니다).
- 디스코드 계정 하나에 wplace 계정을 여러 개 기록할 수 있지만 토큰은 **공동 작업 계정 하나**에만 나옵니다.
  두 번째부터는 '추가 계정(자진 신고)'으로 기록만 됩니다.
- 기기·IP로 계정을 엮는 기능(Caelestis의 linked accounts)은 꺼져 있습니다.

## 설치

필요한 것: Docker(Compose v2), 외부에서 HTTPS로 들어오는 주소(리버스 프록시 또는 Cloudflare Tunnel).

### 1. 디스코드 봇 만들기

1. [Discord Developer Portal](https://discord.com/developers/applications) → New Application → Bot.
2. **Privileged Gateway Intents**에서 *Server Members Intent*를 켭니다(탈퇴·역할 변경 감지).
3. 토큰을 복사해 둡니다(`.env`의 `DISCORD_TOKEN`).
4. OAuth2 → URL Generator: scopes `bot`, `applications.commands`.
   권한: View Channels, Send Messages, Attach Files, Read Message History. 디스코드 밴까지 함께 하려면 Ban Members.
5. 만든 URL로 **고정할 서버 하나에만** 초대합니다. 다른 서버에 초대되면 봇이 스스로 나갑니다.
6. 디스코드 설정 → 고급 → 개발자 모드를 켜고, 서버 ID와 검토 채널 ID(필요하면 로그 채널·역할 ID)를 복사합니다.

### 2. 설정

```bash
cp .env.example .env && chmod 600 .env
openssl rand -hex 32   # ADMIN_TOKEN
openssl rand -hex 32   # CAELESTIS_READ_TOKEN (다른 값)
```

`.env`에 위 두 값, `ORIGIN`(외부 주소), 봇 항목을 채우고 `COMPOSE_PROFILES=bot` 주석을 풉니다.

### 3. 빌드와 실행

```bash
docker compose build        # 처음엔 몇 분 걸립니다
docker compose up -d
docker compose ps           # backend가 healthy인지
```

프론트엔드는 `127.0.0.1:3000`에 열립니다. 리버스 프록시(또는 Cloudflare Tunnel)가 `ORIGIN`을 여기로 보내게 하세요.
WebSocket 업그레이드와 오래 유지되는 연결을 허용해야 합니다.

`ORIGIN`을 바꾸면 유저스크립트에 박힌 설치·업데이트 주소도 바뀌어야 하므로 **다시 빌드**해야 합니다.

### 4. 기존 인증 기록 가져오기(선택)

다른 봇(예: 미르봇)의 `verified_members.json`이 있으면 재인증 없이 가져올 수 있습니다. 원본은 읽기만 합니다.

```bash
docker compose cp /path/verified_members.json bot:/tmp/members.json
docker compose exec bot python import_verified_members.py /tmp/members.json --dry-run
docker compose exec bot python import_verified_members.py /tmp/members.json
```

### 5. 백업 켜기

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/taeguk-collab-backup.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now taeguk-collab-backup.timer
loginctl enable-linger "$USER"   # 로그아웃해도 타이머가 돌게(이미 켜져 있으면 생략)
```

저장소가 `~/taeguk-collab`이 아니면 `.service`의 경로를 고치세요.
백업은 `backups/<날짜-시각>/`에 쌓입니다(48시간은 매시간, 그 이전은 하루 하나, 14일 보관).
`.env`에 `BACKUP_DIR`로 위치를, `BACKUP_PASSPHRASE_FILE`로 gpg 암호화를 켤 수 있습니다.
**같은 디스크에만 있으면 디스크 고장에 대비가 안 됩니다.** 다른 장치로 복사하는 것도 꼭 설정하세요.

복원: `scripts/restore.sh backups/<날짜-시각> --yes`. 서비스를 멈추고 덮어쓴 뒤 다시 띄웁니다.
백업 이후의 밴·토큰 회수는 백업에 없으니, 복원 뒤 로그 채널을 보고 다시 처리하세요.

## 사용법

멤버:

| 명령어 | 하는 일 |
|---|---|
| `/계정등록 링크 [스크린샷]` | 본인이 칠한 칸의 wplace 공유 링크로 계정 등록 요청 |
| `/내계정` | 등록 상태와 토큰 수 |
| `/토큰재발급` | 새 토큰을 DM으로 받고 이전 토큰은 막힘 |
| `/계정해제 번호` | 내 wplace 계정 연결 삭제 |

관리자(`ADMIN_ROLE_ID` 역할 또는 서버 관리 권한):

| 명령어 | 하는 일 |
|---|---|
| 검토 채널의 승인/거절 버튼 | 등록 요청 처리. 첫 계정이면 토큰 DM 발송 |
| `/관리 계정조회 사용자` | 그 사람의 wplace 계정·토큰·제한 상태 |
| `/관리 번호조회 번호` | wplace 번호가 누구 것인지 |
| `/관리 밴 사용자 사유 [디스코드밴]` | 이용 제한 + 토큰 전부 회수(+ 디스코드 밴) |
| `/관리 밴해제 사용자` | 제한 해제(토큰은 본인이 다시 받음) |
| `/관리 토큰회수 사용자` | 토큰만 회수 |
| `/관리 관리자토큰 사용자` | 공동 작업 서버 관리자 토큰 DM 발급(그 사람 계정에 묶임) |
| `/관리 관리자해제 사용자` | 관리자 토큰만 회수 |
| `/관리 활성계정변경 사용자 번호` | 그 사람의 다른 확인된 계정을 공동 작업 계정으로 |

디스코드에서 밴하면 자동으로 이용 제한이 걸립니다. 서버를 나가거나 `MEMBER_ROLE_ID` 역할을 잃으면 토큰이 회수됩니다.
관리 명령 기록은 봇 DB에 `AUDIT_KEEP_DAYS`(기본 30일) 동안 남습니다.

## Caelestis 새 버전 반영

1. upstream 저장소에서 새 릴리스 커밋을 고릅니다.
2. 새 브랜치에서 `core/`를 그 커밋의 같은 경로들로 교체합니다(첫 커밋과 같은 `git archive` 범위).
3. 우리 수정분(`NOTICE.md` 표)을 다시 적용하고 `docker compose build`.
4. 백업을 뜬 뒤 교체하고, 문제가 있으면 이전 이미지와 백업으로 되돌립니다.

DB 스키마는 손대지 않았으므로 upstream 마이그레이션이 그대로 적용됩니다.

## 라이선스

`NOTICE.md`를 보세요. Caelestis 부분은 MCX License v1.0이며,
서비스로 운영할 때는 사이트에 출처를 표시하고 수정한 소스를 공개해야 합니다.
