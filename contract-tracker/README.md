# 대형계약 매출 예측 툴 (contract-tracker)

실적발표와 다음 실적발표 사이에 나온 계약을 모아, 다음 분기 매출 범위를 추정하는 도구입니다.
지금은 **Phase 3**(수집, 승인, 예측, 과거 검증, 자동 보정, 화면)까지 됩니다.

화면은 `docs/index.html`입니다. 저장소에 올리면 https://stonetigers.github.io/money/contract-tracker/docs/ 에서 열립니다. 내 컴퓨터에서는 `python -m http.server`를 `docs` 폴더에서 실행해 여세요. 파일을 직접 열면 데이터를 못 읽습니다.

## 처음 한 번

```
cd contract-tracker
pip install -e .
copy .env.example .env        (Mac, Linux는 cp)
```

`.env`에 두 가지를 적습니다.

- `SEC_USER_AGENT`: SEC가 요구하는 연락처. `이름 이메일` 모양. 비어 있으면 수집하지 않습니다.
- `ANTHROPIC_API_KEY` 또는 `GEMINI_API_KEY`: 하나만 있으면 됩니다. 있는 쪽을 알아서 씁니다. 없으면 규칙으로만 후보를 찾고 나머지는 직접 채웁니다.

## 매일 쓰는 명령

| 하고 싶은 일 | 명령 |
|---|---|
| 새 공시 모으기 | `python -m c2r collect` |
| 과거 2년 채우기 | `python -m c2r collect --ticker RKLB --since 2024-12-01` |
| 대기함 보기 | `python -m c2r review` |
| 한 건 자세히 보기 | `python -m c2r review 3fa9c1d2` |
| 새 계약으로 승인 | `python -m c2r review 3fa9c1d2 --approve --contract new` |
| 있는 계약에 연결 | `python -m c2r review 3fa9c1d2 --approve --contract RKLB-81ab03` |
| 고쳐서 승인 | `... --approve --contract new --set tier=1 --set amount_usd=816000000` |
| 상위 계약 아래 주문으로 | `... --approve --contract new --parent RKLB-81ab03 --relation TASK_ORDER` |
| 제외 / 되돌리기 | `... --reject` / `... --reset` |
| 기준점 승인 | `python -m c2r review baseline:RKLB:2026Q3:2 --approve` |
| 한 종목 기준점 모두 승인 | `python -m c2r review baseline:RKLB:all --approve` |
| 다음 분기 예측 | `python -m c2r forecast --ticker RKLB` |
| 과거 특정일 기준으로 예측 | `python -m c2r forecast --ticker RKLB --as-of 2026-08-09` |
| 과거 분기로 검증 | `python -m c2r backtest --ticker RKLB` |
| 화면용 JSON 만들기 | `python -m c2r export` |
| 과거 시점의 계약, 기준점 | `python -m c2r contracts --as-of 2026-06-30`, `python -m c2r baselines --as-of 2026-06-30` |

## 알아 둘 것

- 승인하지 않은 후보는 계약 목록에 들어가지 않습니다.
- 원본은 `ledger/{티커}/*.jsonl`입니다. git에 저장하고, 고치지 않고 덧붙이기만 합니다. `data/c2r.sqlite`는 이 기록으로 매번 다시 만드는 작업용 파일이라 지워도 됩니다.
- 이 저장소는 공개입니다. 승인 기록과 메모(`--note`)도 공개됩니다.
- 인수, 유상증자, 부채는 규칙으로 찾아 기록만 하고 매출에는 넣지 않습니다.
- 미국 회사(8-K를 내는 회사)만 됩니다. 외국 기업은 건너뜁니다.

## 예측을 읽는 법

**기준 예측 = 회사 전망치 + 버릇 보정**

- 버릇 보정: 회사가 지난 분기들에 자기 전망치를 얼마나 넘기거나 밑돌았는지 반영한 값입니다. 그 회사의 지난 분기만 보고 배우고, 자료가 적으면 조금만 반영합니다.
- 회사 전망치가 없으면 직전 분기 매출을 그대로 기준으로 쓰고 `NO_GUIDANCE`를 붙입니다. 참고용이고 믿을 만한 정도가 낮습니다.
- 전망치 발표 뒤에 맺거나 해지된 계약은 따로 보여 주고 기준 예측에 더하지 않습니다. 효과가 아직 확인되지 않았기 때문입니다.
- 수주잔고 식도 참고로만 보여 줍니다.

이렇게 정한 이유: 처음 보는 미국 기업 8곳, 78개 분기에서 회사 전망치의 평균 오차는 7.9%, 버릇 보정을 더하면 6.8%였습니다. 수주잔고 식은 20.1%였고, 전망치에 섞어도 나아지지 않았습니다. 전망치가 없는 분기에서는 수주잔고 식(30.5%)이 직전 분기 매출(18.5%)보다 나빴습니다.

- `backtest`는 분기마다 실적 발표 하루 전으로 돌아가, 그날까지 나온 자료만으로 예측하고 실제와 비교합니다. 계약 승인은 나중에 했을 수 있으므로 실시간 성적보다 좋게 나올 수 있습니다.
- `export`는 승인된 값만 쓰고, 숫자가 바뀔 때마다 예측을 `ledger/{티커}/forecasts.jsonl`에 남깁니다. 발표 뒤 이 기록으로 실시간 성적(`LIVE`)을 따로 냅니다.
- `--include-pending`은 승인 전 분기 기준값까지 써 보는 미리보기입니다. 승인 전 계약은 이때도 넣지 않습니다.

| 표시 | 뜻 |
|---|---|
| `LOW_DATA` | 같은 기준으로 비교할 과거 분기가 4개보다 적음 |
| `GUIDANCE_GAP` | 회사 전망치 중간값과 15% 넘게 다름 |
| `M_AND_A`, `M_AND_A_PENDING` | 기준 분기 뒤에 인수합병이 있음(승인됨 / 승인 대기). 인수한 회사 매출이 전망치에 들어 있는지 직접 확인해야 함 |
| `NO_GUIDANCE` | 회사 전망치가 없어 직전 분기 매출을 기준으로 씀. 범위가 실제보다 좁을 수 있음 |

아래는 참고용 수주잔고 식에만 붙습니다.

| 표시 | 뜻 |
|---|---|
| `BACKLOG_USED` | 10-Q가 나오기 전이라 발표문의 수주잔고를 씀 |
| `P12_CARRIED` | 12개월 내 인식 비율을 직전 분기 값으로 대신함 |
| `P12_LEARNED` | 회사가 비율을 밝히지 않아 과거 (매출 ÷ 직전 잔고)로 배움 |
| `P12_DEFAULT` | 배울 과거도 없어 시작값 40%를 씀. 믿기 어려움 |
| `NO_RPO` | 수주잔고를 밝히지 않아 승인된 계약으로만 계산 |

## 고칠 곳

종목은 `config/watchlist.yaml`, 가중치와 병합 점수는 `config/scoring.yaml`, 모델과 수집 설정은 `config/settings.yaml`, LLM 지시문은 `config/prompts/`입니다.

## 테스트

`pip install pytest` 후 `python -m pytest`. 인터넷 없이 돕니다.

정보 제공용이며 투자 권유가 아닙니다.
