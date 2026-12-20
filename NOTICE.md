# 출처와 라이선스

## Caelestis

`core/`는 [Caelestis](https://github.com/mia-cx/Caelestis)
(© 2026 Mia Riezebos and contributors)의 일부입니다. **MCX License (mia.cx) v1.0**
(`core/LICENSE`)을 따릅니다.

- 가져온 시점: 커밋 `7d8a7a79` (태그 `server-backend-2.2.0-frontend-1.3.2`, `userscript-v1.18.0`, 2026-12-18)
- 가져온 범위: `apps/backend`, `apps/frontend`, `apps/userscript`, `packages/*`, 빌드 파일
- 이 저장소의 첫 커밋이 손대지 않은 원본입니다. `git diff <첫 커밋> -- core`로 바꾼 부분을 모두 볼 수 있습니다.

### 바꾼 파일(MCX License 3.1: 수정한 소스는 같은 라이선스로 공개)

| 파일 | 내용 |
|---|---|
| `core/apps/backend/src/auth/painter-binding.ts` (새 파일) | 토큰 라벨의 `[wplace:<번호>]`로 토큰을 wplace 계정 하나에 묶음 |
| `core/apps/backend/src/auth/painter-binding.test.ts` (새 파일) | 위 기능 시험 |
| `core/apps/backend/src/routes/telemetry-live.ts` | 작업자 접속 시 묶인 계정만 허용, 기기·IP 기록(`ACCOUNT_SIGHTINGS`) 기본 꺼짐 |
| `core/apps/backend/src/routes/work.ts` | 구역 선점·해제·작업 변경 때 묶인 계정만 허용 |
| `core/apps/backend/tests/account-links.test.ts` | 기기·IP 기록 시험에서 `ACCOUNT_SIGHTINGS`를 켜고 돌림 |
| `core/apps/userscript/build-config.mjs`, `build.mjs`, `src/userscript-update.ts` | 설치·업데이트 주소를 이 배포의 서버로, upstream 릴리스 확인 끔, 스크립트 이름 설정 |
| `core/apps/frontend/src/routes/+layout.svelte` | 설치 버튼을 이 서버의 유저스크립트로, 하단에 출처 표기와 소스 링크 |
| `core/Dockerfile` | 유저스크립트를 함께 빌드해 프론트엔드가 제공 |

### 서비스로 운영할 때의 의무(MCX License 3.6)

네트워크로 다른 사람에게 제공하는 것도 배포로 봅니다.

- 사이트 하단에 Caelestis 이름, 저작권자와 기여자 표기를 둡니다(이미 들어 있음).
- 수정한 소스를 받을 수 있는 곳을 알려야 합니다. `.env`의 `SOURCE_URL`에 공개 저장소 주소를 넣으면 사이트 하단에 링크됩니다.

## 이 저장소에서 새로 만든 부분

`bot/`, `scripts/`, `deploy/`, `compose.yaml`과 문서는 Caelestis 코드를 담고 있지 않은 별도 파일입니다.
배포 편의를 위해 같은 MCX License v1.0으로 함께 배포합니다.
`bot/wplace.py`의 좌표 변환은 keibot-verify(미르봇 인증 웹)에서 쓰던 방식을 다시 구현한 것입니다.
