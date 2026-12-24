# 매일 NBA 보고서 자동 전송

## 실행 경로

`python -m sporton.dispatch`는 한국시간 당일 NBA 일정을 최신 조회하고 경기별
최근 결과·부상 표기·시장선을 수집한다. NBA 공식 일정과 ESPN을 교차 확인한다.
수집 원본은 SHA256과 함께 DB에 저장하고, 보고서를 변경 불가 RESEARCH로 보관한
뒤 Telegram 문서로 보낸다. 같은 날짜 성공 기록이 있으면 재발송하지 않는다.

최근 최대 5경기 득실점에서 계산한 점수 시나리오는 비검증 탐색 기준선이다.
기존 운영 모델을 대체하지 않으며 자체 확률·EV·적중률을 만들어내지 않는다.
현재 자동 결과 감사와 Champion 모델의 실전 성능 검증은 미완료다.

```bash
.venv/bin/python -m sporton.dispatch --dry-run
.venv/bin/python -m sporton.dispatch
.venv/bin/python tools/start_nba_dispatch.py
```

preview는 보고서·수집 원본만 저장하며 전송·사전 보고서 등록은 하지 않는다.
실전 실행은 날짜별 최초 보고서를 고정하고 전송 실패 시 해당 원본을 재사용한다.
원본은 `professional_reports`, 날짜별 식별자는 `briefings`, 발송·실패는
`briefing_events`, 파일 사본은 `var/daily-reports`에 남는다.

## 현재 클라우드 환경용 프로세스

시작 도구는 중복 프로세스를 막고 06:30 KST에 자동 실행하며, 실패 시 5분마다
재시도한다. 최초 실패는 Telegram 알림을 시도하고 heartbeat/다음 실행 시각을
`var/nba-daemon.json`에 기록한다. `var/nba-daemon.log`는 실행 요약이다.
이미 오후인 최초 설치에서는 다음날부터 시작하고 해당 시작 날짜를 보존한다.

이 프로세스는 **현재 클라우드 실행 환경이 살아 있는 동안만 동작**한다.
노트북 터미널 종료와 분리된 프로세스로 시작하지만, 클라우드 머신 종료·정지·환경
교체 후까지 유지되는 상시 서비스로 간주하지 않는다. PID 1이 systemd가 아닌
현재 환경에는 systemd 상주 서비스를 활성화했다고 주장하지 않는다.

## 채팅과 독립적인 GitHub Actions

`.github/workflows/nba-daily.yaml`은 기본 브랜치에서 매일 UTC 21:30,
21:40, 21:50, 22:00에 복구 실행한다. 기본 실행은 UTC 21:30 = 한국시간 다음날 06:30이다.
현재 사용자 지시대로 06:30 시작과 실제 완료/전송 시각을 분리 기록한다.
GitHub 예약은 지연될 수 있으므로 **06:30 도착의 절대 SLA는 아니다**.
엄격한 SLA에는 전용 상시 호스트와 독립 외부 모니터가 필요하다.

저장소 Settings → Secrets and variables → Actions에 필요한 두 비밀:

- `SPORTON_TELEGRAM_BOT_TOKEN`: 사용자의 실제 BotFather 토큰
- `SPORTON_TELEGRAM_CHAT_ID`: 이미 연결한 개인 수신 채팅 ID

Codex 환경 비밀은 GitHub Actions로 자동 이전되지 않는다. Codex의 네트워크
비밀은 목적지 제한이 있는 프록시 바인딩이므로 값을 추출하거나 GitHub로
복사하지 않는다. 사용자가 GitHub Secret에 실제 값을 등록해야 한다.
토큰을 소스·커밋·워크플로·로그·artifact에 기록하지 않는다.

첫 수동 실행은 Actions → NBA daily Telegram → Run workflow. 성공 로그와
Telegram 수신을 확인한다. 활성화 확인 후 로컬 daemon은 중지해 서로 다른 DB를
사용하는 두 호스트가 중복 전송하지 않도록 한다. 프로세스 중지는 heartbeat의
PID와 프로세스 명령이 `sporton.dispatch --daemon`인지 확인한 뒤 SIGTERM을 보낸다.

Actions는 concurrency로 중복 실행을 직렬화하고 신뢰한 동일 워크플로의 완료된
schedule/workflow_dispatch 실행에서 최신 DB와 전송 영수증을 복원한다.
실패 후에도 artifact를 업로드한다. artifact 보존은 90일이며 누적 DB가 다음 실행에
포함된다. 이는 외부 불변 원격 백업·PostgreSQL·PITR을 대체하지 않는다.
저장소가 public이므로 raw 스포츠 자료와 보고서 artifact에 개인 정보·토큰·chat ID를
넣지 않는다. artifact는 인증된 저장소 읽기 권한 보유자가 다운로드할 수 있다.

## 실패와 남은 한계

- 수집은 요청별 3회 재시도, 전송은 최소 5분 간격 재시도한다.
- 송신 오류는 토큰이 포함된 Telegram URL/응답 본문을 노출하지 않는다.
- Telegram 수신 직후 DB 기록 전에 장애가 나면 중복될 수 있다. Telegram은
  멱등 키가 없어 정확히 한 번 전달을 보장하지 않는다.
- DB/artifact가 유실되면 이전 전송 성공을 알 수 없다.
- runner가 아예 시작하지 않거나 Telegram이 중단되면 같은 채널로 장애를 알릴
  수 없다. GitHub 실패 알림은 계정 알림 설정에 의존한다.
- 작업 활성화·실제 도착은 실행 증거를 확인하기 전에는 완료로 표시하지 않는다.

## 실제 외부 활성화 검증 · 2026-11-11 KST

GitHub repository secrets 등록 후 외부 runner에서 실행했다.

- 최초 외부 실행: https://github.com/ppkuk0416/sporton-data/actions/runs/43037547787
  — success, 로그 `status=sent`, `date_kst=2026-11-11`. 실제 Telegram Bot API 발송 성공과
  DB·보고서 artifact 업로드를 확인했다. 오후 수동 검증이어서 `late=true`를 보존했다.
- 두 번째 외부 실행: https://github.com/ppkuk0416/sporton-data/actions/runs/43037926066
  — success, 로그 `status=already_sent`. 이전 artifact에서 성공 영수증을 복원해
  실제 재발송을 막았다.
- 워크플로는 main의 active 상태이며 KST 06:00/06:15/06:25/06:35 예약을 확인했다.
  다음 기본 실행 대상일은 2026-11-12 KST다. 미래 cron 발동·06:30 도착을 사전에
  성공으로 기록하지 않는다.
- 현재 클라우드의 로컬 daemon은 SIGTERM으로 중지했고 lock 해제를 확인했다.
  `var/nba-daemon-service.json`의 disabled 표시로 시작 도구의 자동 재시작도 막았다.
  외부와 로컬의 서로 다른 DB로 인한 이중 발송을 방지한다.

자동 전송 활성화가 모델 검증·공식 추천 정확도 확보를 뜻하지 않는다. 보고서는
수집한 증거와 탐색 기준선, 결측·오류를 구분하는 연구 보고서다.


## 품질 개선 v2

[원인·수정·A–I 회귀·실데이터·모델·복원 검증](nba-quality-repair.md). v1의 실행 증거는 이력으로 유지한다. 현재 예약은 06:30/06:40/06:50/07:00 KST이며 수동 실행 키는 예약과 별도다.


## 예약 신뢰성 수정 · 2026-11-17

### 실제 관측 (11-12 ~ 11-17)

하루 5개 cron 중 실제로 발동한 것은 1–3개였고 모두 3–8시간 늦었다. 06:30 KST
cron(UTC 21:30)은 정시에 한 번도 발동하지 않았다. 예: 11-17은 UTC 16:00 warm start가
**KST 09:01**에 발동해 09:03에 전송했고, 나머지 4개 cron은 아예 발동하지 않았다.

warm start 실행에 `--wait-for-schedule`이 전달되지 않아 06:30을 기다리지 않고 즉시
보냈다. 그래서 날마다 05:29, 05:52(06:30 전, 시장선·부상 정보 미확정)이나 09:01(늦음)처럼
들쭉날쭉하게 도착했다.

### 수정

- 예약 실행(`schedule`, 또는 `mode=scheduled` 수동/외부 실행)은 항상 `--wait-for-schedule`로
  돌린다. 06:30 전이면 runner 자체 시계로 기다리고, 늦었으면 바로 복구한다.
- KST 자정 이후로 밀린 전날 트리거는 `skipped_too_early`로 정상 종료한다. 다음날 보고서를
  새벽에 미리 보내지 않으며 실패 알림도 보내지 않는다.
- GitHub 혼잡 시각(:00/:30)을 피해 정각이 아닌 분에 cron 8개를 둔다. 하나라도 발동하면 된다.
  concurrency 그룹이 대기 중인 실행을 1개로 줄이고, 날짜 영수증이 중복 전송을 막는다.

### 데이터 누적 수정

이전 복원 단계는 `gh run list --limit 30`의 for-루프였다. (1) 명령 치환이 실패해도 `-e`가
걸리지 않고, (2) 최근 30개 실행에 artifact가 없으면(취소된 대기 실행 등) **빈 DB로 시작해
업로드하면서 누적 이력이 끊길 수 있었다.** 지금은 artifacts API를 최신순으로 직접 조회하고,
이 워크플로의 schedule/workflow_dispatch 실행인지 확인하며, 오류가 나면 단계를 실패시킨다.
복원이 실패한 실행은 artifact를 업로드하지 않는다.

### 정시 도착이 꼭 필요하면: 외부 스케줄러

GitHub cron은 정시를 보장하지 않는다. cron-job.org 같은 외부 스케줄러가 매일 KST 06:20쯤
아래 API를 호출하게 하면 된다(`mode=scheduled`는 cron과 같은 날짜 영수증을 쓰므로 중복 전송 없음).

```
POST https://api.github.com/repos/ppkuk0416/sporton-data/actions/workflows/nba-daily.yaml/dispatches
Authorization: Bearer <이 저장소만 허용한 fine-grained PAT, Actions: Read and write>
Accept: application/vnd.github+json
{"ref":"main","inputs":{"mode":"scheduled"}}
```


## 예약 지연 재점검과 채팅 전달 · 2026-12-18

### 실제 발송 시각 (Actions 로그의 `status=sent` 기준, KST)

11-25 09:10 · 11-26 08:49 · 11-28 08:46 · 11-29 07:16 · 11-30 07:18 · 12-01 15:11 ·
12-02 22:19 · 12-03 06:31 · 12-04 06:31 · 12-05 07:46 · 12-06 07:31 · 12-07 07:31 ·
12-08 13:40 · 12-09 10:29 · 12-11 16:51 · 12-13 15:08 · 12-14 14:57 · 12-15 21:16 ·
12-16 06:31 · 12-17 07:49 · 12-18 06:31 (12-10·12-12는 `no_games`).

8개 cron이 매일 한 묶음으로 4–20시간 늦게 도착한다. 06:30 전에 하나라도 도착한 날만
runner 시계로 기다려 06:31에 보냈고, 나머지 날은 처음 도착한 시각에 보냈다. 코드나
수집 실패가 아니라 GitHub 예약 트리거 자체의 지연이며, 저장소 안의 cron 조정으로는
더 줄일 수 없다.

### 수정

- 완성된 보고서를 `reports` 브랜치에 공개 게시한다: `nba/<날짜>.md`(전체),
  `nba/<날짜>.summary.txt`(Telegram 캡션과 같은 요약), `nba/latest.json`.
  인증 없이 `https://raw.githubusercontent.com/ppkuk0416/sporton-data/reports/nba/latest.json`
  으로 읽을 수 있다. 늦은 트리거는 같은 내용을 다시 게시해도 변경이 없으면 커밋하지 않는다.
- 시각을 지키는 주체를 GitHub cron에서 외부(채팅 비서의 정시 예약)로 옮긴다. 정시에
  `latest.json`의 `date_kst`가 오늘이 아니면 `mode=scheduled`로 이 워크플로를 실행하고
  게시를 기다린다. 같은 날짜 영수증을 쓰므로 중복 전송은 없다.
- 저장소 변수 `SPORTON_TELEGRAM=off`이면 Telegram 전송·실패 알림·비밀 확인을 건너뛰고
  `published_only` 영수증만 남긴다. 기본값은 `on`이며 비밀(`SPORTON_TELEGRAM_BOT_TOKEN`,
  `SPORTON_TELEGRAM_CHAT_ID`)은 그대로 둔다.

## 매일 학습과 성적표

`sporton/nba_learning.py`가 하루 한 번, 수집 직전에 실행됩니다.

1. 30개 팀 일정에서 새로 끝난 경기의 점수만 추가합니다(원문은 저장하지 않음).
2. 상대 전력, 홈 이점, 연속 경기를 반영한 팀별 공격력·수비력을 다시 계산합니다.
3. 기존 계산과 섞는 비중(0·25·50%)을 오래된 70% 구간에서 고르고, 고를 때 쓰지 않은 최근 30% 구간에서도
   오차가 유의하게 줄어야(z ≥ 1.64) 반영합니다. 실제 운영 예측 50경기 이상에서 오차가 늘면 반영하지 않습니다.
4. 매일 다시 판정하므로 나빠지면 자동으로 기존 계산으로 돌아갑니다. 학습이 실패해도 보고서는 기존 계산으로 나갑니다.

보고서에는 누적 승률·손익분기·참고 수익률, 미적중 원인 분해, 그날의 학습 판정이 들어갑니다.
2024~2027시즌 시장선으로 되짚은 결과 예상 오차는 줄었지만 시장 기준점을 꾸준히 이긴다는 증거는 없었습니다.
