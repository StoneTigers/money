# 대형계약 매출 예측 툴 (contract-tracker)

실적발표와 다음 실적발표 사이에 나온 계약을 모아, 다음 분기 매출 범위를 추정하는 도구입니다.
지금은 **Phase 1**(수집, 파싱, 중복 병합, 명령줄 승인)까지 됩니다. 예측과 화면은 아직 없습니다.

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
| 과거 시점의 계약, 기준점 | `python -m c2r contracts --as-of 2026-06-30`, `python -m c2r baselines --as-of 2026-06-30` |

## 알아 둘 것

- 승인하지 않은 후보는 계약 목록에 들어가지 않습니다.
- 원본은 `ledger/{티커}/*.jsonl`입니다. git에 저장하고, 고치지 않고 덧붙이기만 합니다. `data/c2r.sqlite`는 이 기록으로 매번 다시 만드는 작업용 파일이라 지워도 됩니다.
- 이 저장소는 공개입니다. 승인 기록과 메모(`--note`)도 공개됩니다.
- 인수, 유상증자, 부채는 규칙으로 찾아 기록만 하고 매출에는 넣지 않습니다.
- 미국 회사(8-K를 내는 회사)만 됩니다. 외국 기업은 건너뜁니다.

## 고칠 곳

종목은 `config/watchlist.yaml`, 가중치와 병합 점수는 `config/scoring.yaml`, 모델과 수집 설정은 `config/settings.yaml`, LLM 지시문은 `config/prompts/`입니다.

## 테스트

`pip install pytest` 후 `python -m pytest`. 인터넷 없이 돕니다.

정보 제공용이며 투자 권유가 아닙니다.
