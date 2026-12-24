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

## 큰돈 추적 자료 (매출 예측과 별개)

`python -m c2r bigmoney`를 실행하면 저장소 최상위 `bigmoney/data/`에 `index.json`과 `{티커}.json`이 생깁니다. 한 회사만은 `--ticker RKLB`, 다른 폴더에 만들려면 `--out 폴더`입니다. SEC의 재무제표 숫자 자료와 공시 목록만 쓰고 AI는 부르지 않습니다.

- 새 회사는 `config/outflow.yaml`의 `companies`에 `- 티커` 한 줄을 더합니다.
- `income`은 최신 분기의 매출(`revenue`)과 영업이익(`operating_income`, 음수면 영업손실)이고 `year_ago`는 1년 전 같은 분기입니다. 같은 꼬리표의 값이 없으면 `year_ago`는 `null`입니다.
- `value`가 `null`이면 모르는 값입니다. 이유는 `reason_text`, 예전 값은 `last_known`에 있습니다. `last_known`을 지금 값처럼 보여 주면 안 됩니다.
- 숫자 자료에 없고 본문이나 재무상태표에만 있는 값은 `overrides`의 `stated`에 분기 말 날짜(`period`)와 함께 적습니다. 다음 분기 자료가 나오면 저절로 안 쓰입니다. 영업손실 줄이 없는 회사는 `operating_expenses_tag`로 매출에서 총영업비용을 뺍니다.
- `debt_due_soon.basis`가 `maturity_table`이면 1년이 넘을 수 있으니 `through` 날짜를 그대로 보여 주세요.
- `events_after_period`의 `424B`는 새 주식·채권 발행 서류(424B2, 424B5)입니다. 분기 뒤 계산이 바뀌었다는 표시(`changed_after_period`)에는 넣지 않습니다.
- 화면의 `HAND`(index.html)는 사람이 본문에서 확인한 글입니다. 적힌 분기에만 나타나므로 새 분기가 나오면 다시 확인해 적어야 합니다.
- `caution`은 "눈여겨볼 변화"(`earnings_drop`, `unpaid_or_stock`)과 선수금 사실(`advance_payments`)입니다. 규칙은 `bigmoney/caution.py`이고 시험에서 고정한 숫자라 바꾸지 않습니다. `status`가 `not_covered`면 대상이 아니고, `on`이 `null`이면 확인하지 못한 것입니다. `false`와 다르게 보여 주세요. 미국 회사에만 씁니다.
- `big`은 총자산의 10% 이상이라는 뜻이고 위험하다는 뜻이 아닙니다. `null`이면 판단할 수 없음입니다.
- `obligations`의 `is_latest_quarter`가 `false`이면 작년 말 표입니다. `partial_total`은 보이는 칸만 더한 값입니다.
- `affordability.status`: `covered`(남음), `short`(모자람), `covered_debt_unknown`(곧 갚을 빚을 몰라서 빚 빼기 전까지만 남음), `unknown`(판단 불가).
- `changed_after_period`가 `true`이면 분기 말 뒤에 인수 완료나 새 빚 공시가 있어 계산이 이미 옛것일 수 있습니다. 꼭 함께 보여 주세요. 공시는 `events_after_period`에 있습니다.
- 회사가 본문에만 적은 약정이나 회사 고유 꼬리표는 잡지 못합니다.

### 자동 갱신과 알림

`python -m c2r bigmoney-update --send`는 자료를 새로 받고, 새로 생긴 것만 알립니다. AI는 부르지 않습니다.

- 알리는 것: 첫 화면의 "크게 달라진 것" 네 가지와 "눈여겨볼 변화". 새 분기 실적은 분기마다 한 번, 눈여겨볼 변화는 꺼져 있다가 켜질 때만, 분기 뒤 소식(인수·매각 완료, 새 빚)은 공시마다 한 번입니다.
- 주식 수를 늘리는 발행도 알립니다. 새 주식·채권 발행 서류(424B2, 424B5)와 8-K 3.02의 원문을 `bigmoney/issuance.py`로 읽어 유상증자, 워런트, 전환사채, 사모 등을 가립니다. 채권만 파는 서류는 알리지 않습니다. 같은 종류가 7일 안에 또 나오면 같은 발행의 뒤 절차로 보고 한 번만 알립니다. S-1로 하는 발행(424B4)과 기존 주주가 파는 서류는 잡지 않습니다.
- 새로 딴 큰 계약도 알립니다. 8-K(1.01, 7.01, 8.01)와 붙은 보도자료 앞부분에서 1년 매출(최근 분기 매출의 네 배)의 10% 이상인 계약 금액을 `bigmoney/contracts.py`의 문장 규칙으로 찾습니다. 금액을 밝히지 않았거나 8-K로 내지 않은 계약은 놓칩니다. 이런 계약은 분기보고서의 수주잔고가 크게 늘 때 알게 됩니다. 실적 발표문은 옛 계약이 섞여 읽지 않습니다. 금액이 없는 1.01은 "중요한 계약을 맺었어요"나 "다른 회사를 사거나 합치기로 했어요"로 알립니다. 같은 금액이 30일 안에 또 나오면 같은 계약으로 봅니다.
- 이미 알린 것과 아직 못 보낸 글은 `data/bigmoney-alerts.json`에 있습니다. 이 파일을 지우면 다음 실행은 알리지 않고 지금 상태만 다시 적습니다. 새로 넣은 회사도 처음에는 알리지 않습니다.
- 회사 자료를 못 받으면 전 자료를 그대로 두고 알립니다. 이어지면 7일마다 다시, 풀리면 한 번 알립니다. 새 보고서가 SEC 숫자 자료에 5일 넘게 안 들어와도 알립니다.
- 손으로 적은 값(`stated`, `HAND`)이 새 분기에 안 쓰이게 되면 "다시 확인할 것"으로 한 번 알립니다. `dilution.yaml` 값이 지난 분기 것이면 S-3 등록 여부를 공시 목록에서 자동으로 찾습니다. 등록이 없으면 판단하지 않습니다.
- `NOTIFY_ENABLED=true`가 아니면 보내지 않고 화면에만 찍습니다. 연결 확인은 `python -m c2r notify test`입니다.
- 텔레그램이 받았는데 답이 끊긴 드문 경우에는 같은 글이 한 번 더 갈 수 있습니다.

### 실적 급증 순위

`python -m c2r jump-update`는 SEC의 그날 공시 목록을 읽어 새 분기보고서를 낸 회사만 다시 계산하고 `bigmoney/jump/data.json`을 고칩니다. 회사 목록은 Earning Lens 화면(`earningslens/v4/index.html`)에서 읽습니다.

- 알리는 때: 1년 전 매출 100원마다 본업 이익이 20원 넘게 늘어난 회사가 새로 나왔을 때, 그리고 50원을 새로 넘었을 때. 지난 분기에도 같은 수준이었으면 다시 알리지 않습니다.
- 실적 발표 당일이 아니라 분기보고서가 올라오고 숫자 자료가 나온 뒤에 알립니다. 회사에 따라 발표보다 며칠에서 2주쯤 늦습니다.
- 한 번뿐인 이익일 수 있는 회사는 "확인 필요"로 나눠 이유와 함께 알립니다(`calc.doubts`). 이익이 매출보다 더 늘었거나, 1년 전 그 분기만 나빴거나, 두 분기 매출의 기준이 다르거나, 평가이익이 섞였거나, 금융회사가 갑자기 뛴 경우입니다. 다음 분기에도 이어져 의심이 풀리면 급증으로 다시 알립니다.
- 원문과 대조한 결과(2026-12-24): 규칙을 정할 때 보지 않은 2019~2023년 급증에서 무작위로 고른 회사 30곳을 발표문·공시 숫자와 맞춰 보니 2건(델타항공의 정부 지원금, MGM의 카지노 매각 이익)이 한 번뿐인 이익이었습니다. 1년 전이 코로나로 나빴던 회복도 섞여 있습니다. 2026년 3분기에는 30곳이 급증, 5곳(보잉, BXP, 셈프라, APA, 옥시덴털)이 확인 필요였고, 뒤 두 곳은 진짜 급증인데도 걸렸습니다. 콘스텔레이션과 코노코필립스는 원문 기준 18원대인데 20원을 넘긴 것으로 나옵니다.
- TSMC와 네비우스는 미국식 분기보고서를 내지 않아 자동으로 고치지 못합니다(`config/jump.yaml`의 `by_hand`). 분기 말에서 170일이 지난 줄은 순위에서 빠집니다.
- 원문에서 확인한 한 번뿐인 금액은 `config/jump-oneoffs.json`에 적습니다. 늘어난 이유 같은 설명은 사람이 적은 것이라 새 분기에는 비워 둡니다.
- 점수 규칙이나 목록 읽는 법을 고쳤으면 `jump-update --all`로 모두 다시 계산합니다(알림 없음).

GitHub 자동 실행은 `.github/workflows/bigmoney.yml`입니다. main에 병합된 뒤에만 하루 세 번 돕니다. 저장소 Settings의 Secrets and variables, Actions에 적습니다.

| 이름 | 종류 | 값 |
|---|---|---|
| `SEC_USER_AGENT` | Variable | SEC가 요구하는 연락처(선택). 없으면 `SEC_UA`, 그것도 없으면 일반 주소를 씀 |
| `NOTIFY_ENABLED` | Variable | `true` |
| `TELEGRAM_BOT_TOKEN` | Secret | BotFather가 준 봇 토큰 |
| `TELEGRAM_CHAT_ID` | Secret | 알림을 받을 대화방 번호 |

GitHub 예약 실행은 늦거나 건너뛸 수 있습니다. 다음 실행이 빠진 것을 따라잡고, 앱 첫 화면에 마지막으로 확인한 날이 나옵니다.

내 컴퓨터(Windows)에서 돌리려면 `.env`를 채우고 `scripts/update-bigmoney.ps1`을 작업 스케줄러에 넣습니다. GitHub 자동 실행과 함께 켜면 같은 소식이 두 번 올 수 있으니 하나만 씁니다. Windows에서 실제로 돌려 보지는 않았습니다.

```
schtasks /Create /TN bigmoney /SC DAILY /ST 08:00 /TR "powershell -ExecutionPolicy Bypass -File C:\경로\contract-tracker\scripts\update-bigmoney.ps1"
```

## 고칠 곳

종목은 `config/watchlist.yaml`, 가중치와 병합 점수는 `config/scoring.yaml`, 모델과 수집 설정은 `config/settings.yaml`, LLM 지시문은 `config/prompts/`입니다.

## 테스트

`pip install pytest` 후 `python -m pytest`. 인터넷 없이 돕니다.

정보 제공용이며 투자 권유가 아닙니다.
