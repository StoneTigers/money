-- Contract-to-Revenue DB 스키마 v1 (SQLite 3.35+). ledger/의 기록으로 언제든 다시 만든다.
-- 공통 규칙
--   금액: 원 단위까지의 정수 USD (INTEGER). 백만 달러 표시는 화면에서만 한다.
--   시각: UTC ISO-8601 문자열 'YYYY-MM-DDTHH:MM:SSZ'. 날짜만 아는 값은 'YYYY-MM-DD'.
--   날짜만 아는 공표일은 그날 뉴욕 시각 23:59:59로 바꿔 넣는다 (미리 안 것으로 처리되지 않게).
--   분기: 회사 회계분기 'YYYYQn'. 실제 날짜 범위는 fiscal_calendar가 정한다.
--   원장(contract_events, earnings_baselines, forecasts)은 고치지 않고 새 행을 덧붙인다.
PRAGMA foreign_keys = ON;

CREATE TABLE tickers (
  ticker             TEXT PRIMARY KEY,
  cik                TEXT NOT NULL CHECK (length(cik) = 10),   -- 앞을 0으로 채운 10자리
  company_name       TEXT NOT NULL,
  sector_tags        TEXT NOT NULL DEFAULT '[]',               -- JSON 배열
  active             INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
  filer_type         TEXT NOT NULL DEFAULT 'DOMESTIC' CHECK (filer_type IN ('DOMESTIC','FOREIGN')),
  reporting_currency TEXT NOT NULL DEFAULT 'USD',
  ir_rss_url         TEXT,
  config_hash        TEXT NOT NULL,                            -- watchlist.yaml 해당 줄의 지문
  recorded_at        TEXT NOT NULL
);

-- [추가] 회계분기의 시작·끝. 회사마다 분기 끝 날짜가 다르다.
CREATE TABLE fiscal_calendar (
  ticker         TEXT NOT NULL REFERENCES tickers(ticker),
  fiscal_quarter TEXT NOT NULL,
  period_start   TEXT NOT NULL,
  period_end     TEXT NOT NULL,
  is_estimated   INTEGER NOT NULL DEFAULT 0 CHECK (is_estimated IN (0,1)),
  PRIMARY KEY (ticker, fiscal_quarter),
  CHECK (period_start < period_end)
);

-- [추가] 원문 저장소. 같은 문서를 두 번 LLM에 보내지 않는 근거이기도 하다.
CREATE TABLE source_documents (
  doc_id             TEXT PRIMARY KEY,                         -- 'sec:{accession}:{파일명}' 또는 'pr:{sha256 앞 16자}'
  ticker             TEXT NOT NULL REFERENCES tickers(ticker),
  source_type        TEXT NOT NULL CHECK (source_type IN ('SEC_8K','SEC_10Q','SEC_10K','SEC_6K','SEC_OTHER','PR_WIRE','IR_RSS','XBRL','MANUAL')),
  form_items         TEXT,                                     -- '1.01,9.01'
  url                TEXT NOT NULL,
  filing_or_pub_date TEXT NOT NULL,                            -- SEC는 acceptanceDateTime
  pub_precision      TEXT NOT NULL CHECK (pub_precision IN ('SECOND','DAY')),
  content_sha256     TEXT NOT NULL,
  triage_result      TEXT NOT NULL CHECK (triage_result IN ('SEND_TO_LLM','RULE_ONLY','SKIPPED')),
  triage_reason      TEXT NOT NULL,                            -- 어떤 규칙으로 걸렀는지
  recorded_at        TEXT NOT NULL
);
CREATE INDEX ix_docs_ticker_pub ON source_documents (ticker, filing_or_pub_date);
CREATE INDEX ix_docs_hash       ON source_documents (content_sha256);

-- 기준점(N기). 8-K가 먼저 나오고 10-Q가 나중에 나오므로 분기당 여러 버전이 쌓인다.
CREATE TABLE earnings_baselines (
  baseline_id             INTEGER PRIMARY KEY,
  ticker                  TEXT NOT NULL REFERENCES tickers(ticker),
  fiscal_quarter          TEXT NOT NULL,
  version                 INTEGER NOT NULL DEFAULT 1,
  revenue                 INTEGER,
  revenue_ltm             INTEGER,                             -- 최근 4개 분기 합
  revenue_inorganic       INTEGER,                             -- 인수한 회사가 보탠 매출 (밝힌 경우만)
  guidance_quarter        TEXT,                                -- 가이던스가 가리키는 분기
  guidance_low            INTEGER,
  guidance_mid            INTEGER,
  guidance_high           INTEGER,
  guidance_basis          TEXT CHECK (guidance_basis IN ('QUARTER','FULL_YEAR_REMAINDER')),
  rpo                     INTEGER,                             -- ASC 606 미이행 수행의무
  rpo_12m_pct             REAL CHECK (rpo_12m_pct BETWEEN 0 AND 1),
  rpo_excludes_short_term INTEGER CHECK (rpo_excludes_short_term IN (0,1)), -- 1년 이하 계약 면제를 썼는지
  backlog                 INTEGER,                             -- 회사 자체 정의. RPO와 절대 합치지 않는다
  backlog_12m_pct         REAL CHECK (backlog_12m_pct BETWEEN 0 AND 1),
  backlog_funded          INTEGER,                             -- 예산이 배정된 부분 (방산)
  backlog_definition      TEXT,                                -- 회사가 쓴 정의 원문
  backlog_equals_rpo      INTEGER CHECK (backlog_equals_rpo IN (0,1)),
  deferred_rev_current    INTEGER,
  deferred_rev_noncurrent INTEGER,
  field_sources           TEXT NOT NULL,                       -- JSON: 필드별 {method, tag, doc_id, quote, confidence}
  filing_or_pub_date      TEXT NOT NULL,
  recorded_at             TEXT NOT NULL,
  review_status           TEXT NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (review_status IN ('PENDING_REVIEW','AUTO_XBRL','APPROVED','EDITED','REJECTED')),
  UNIQUE (ticker, fiscal_quarter, version)
);
CREATE INDEX ix_base_asof ON earnings_baselines (ticker, filing_or_pub_date);

-- 계약 1건 = 1행. 상태는 contract_events로 언제든 다시 만들 수 있는 '현재 모습'이다.
CREATE TABLE contracts (
  contract_id          TEXT PRIMARY KEY,                       -- 'RKLB-3fa9c1' (첫 사건의 지문. PC와 GitHub에서 따로 만들어도 겹치지 않는다)
  ticker               TEXT NOT NULL REFERENCES tickers(ticker),
  parent_contract_id   TEXT REFERENCES contracts(contract_id), -- 기본계약 아래 개별 주문, 증액분
  relation_to_parent   TEXT CHECK (relation_to_parent IN ('TASK_ORDER','AMENDMENT_ADDITIVE','OPTION_EXERCISE','RENEWAL')),
  counterparty         TEXT,
  counterparty_norm    TEXT,                                   -- 비교용으로 다듬은 이름
  program_name         TEXT,
  external_ref         TEXT,                                   -- 정부 계약번호 등
  stage                TEXT NOT NULL CHECK (stage IN ('MOU','CONDITIONAL','DEFINITIVE','COMPLETED','TERMINATED')),
  tier                 INTEGER NOT NULL CHECK (tier IN (1,2,3)),
  amount_type          TEXT NOT NULL CHECK (amount_type IN ('TCV','ARR_ACV','CEILING','UNDISCLOSED')),
  amount_usd           INTEGER,                                -- 현재 유효 금액 1개만. 단계별 금액을 더하지 않는다
  funded_usd           INTEGER,                                -- 한도 계약 중 확정된 금액
  signed_date          TEXT,
  service_start        TEXT,
  service_end          TEXT,
  term_is_assumed      INTEGER NOT NULL DEFAULT 0 CHECK (term_is_assumed IN (0,1)),
  recognition_pattern  TEXT NOT NULL DEFAULT 'STRAIGHT_LINE' CHECK (recognition_pattern IN ('STRAIGHT_LINE','POINT_IN_TIME','MILESTONE','USAGE')),
  can_cancel           TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (can_cancel IN ('YES','NO','UNKNOWN')),
  termination_fee_usd  INTEGER,
  cancel_risk_note     TEXT,                                   -- 무산되면 무엇이 빠지는지
  rpo_absorbed_quarter TEXT,                                   -- 이 분기 RPO부터 포함됨 = 신규 계약분에서 0
  last_event_id        INTEGER,
  updated_at           TEXT NOT NULL,
  CHECK (parent_contract_id IS NULL OR parent_contract_id <> contract_id),
  CHECK ((amount_type = 'UNDISCLOSED') = (amount_usd IS NULL))
);
CREATE INDEX ix_contract_match  ON contracts (ticker, counterparty_norm, signed_date);
CREATE INDEX ix_contract_parent ON contracts (parent_contract_id);
CREATE UNIQUE INDEX ux_contract_ref ON contracts (ticker, external_ref) WHERE external_ref IS NOT NULL;

-- 뉴스·공시 1건에서 뽑은 사건 1개 = 1행. 검토 대기함(PENDING_REVIEW)을 겸한다.
CREATE TABLE contract_events (
  event_id            INTEGER PRIMARY KEY,
  event_key           TEXT NOT NULL,                           -- sha256(doc_id|순번). 재수집해도 같은 값
  revision            INTEGER NOT NULL DEFAULT 1,
  supersedes_event_id INTEGER REFERENCES contract_events(event_id), -- 수정(EDITED) 전 원본
  ticker              TEXT NOT NULL REFERENCES tickers(ticker),
  contract_id         TEXT REFERENCES contracts(contract_id),  -- 승인 전에는 비어 있을 수 있다
  proposed_contract_id TEXT,                                   -- 중복 병합 규칙이 추천한 연결 대상
  match_score         REAL,
  match_reasons       TEXT,                                    -- JSON 배열
  doc_id              TEXT NOT NULL REFERENCES source_documents(doc_id),
  event_class         TEXT NOT NULL CHECK (event_class IN ('CUSTOMER_CONTRACT','FINANCING','M_AND_A','DEBT','SUPPLIER','OTHER')),
  event_type          TEXT NOT NULL CHECK (event_type IN ('NEW','UPGRADE','AMENDMENT','OPTION_EXERCISE','RE_MENTION','DELAY','TERMINATION','REDUCTION')),
  event_date          TEXT,                                    -- 체결·발생일
  filing_or_pub_date  TEXT NOT NULL,                           -- 실제 공표 시각
  fiscal_quarter      TEXT,                                    -- 처음 인식이 시작될 회계분기
  recorded_at         TEXT NOT NULL,                           -- 적재 시각
  tier                INTEGER CHECK (tier IN (1,2,3)),
  amount_type         TEXT CHECK (amount_type IN ('TCV','ARR_ACV','CEILING','UNDISCLOSED','TERMINATION')),
  amount_usd          INTEGER,
  amount_original     TEXT,                                    -- 원문 표기 ('up to $50 million')
  service_start       TEXT,
  service_end         TEXT,
  delay_quarters      INTEGER,                                 -- DELAY일 때
  counterparty        TEXT,                                    -- 아래 9개는 사건에서 계약의 현재 모습을 다시 만들 때 쓴다
  program_name        TEXT,
  external_ref        TEXT,
  funded_usd          INTEGER,
  recognition_pattern TEXT CHECK (recognition_pattern IN ('STRAIGHT_LINE','POINT_IN_TIME','MILESTONE','USAGE')),
  can_cancel          TEXT CHECK (can_cancel IN ('YES','NO','UNKNOWN')),
  termination_fee_usd INTEGER,
  parent_contract_id  TEXT,
  relation_to_parent  TEXT CHECK (relation_to_parent IN ('TASK_ORDER','AMENDMENT_ADDITIVE','OPTION_EXERCISE','RENEWAL')),
  capital_kind        TEXT,                                    -- 유상증자·인수일 때 capital_events.kind
  quote               TEXT NOT NULL,                           -- 원문 인용. 원문에 실제로 있는지 코드가 검사
  assumptions         TEXT NOT NULL DEFAULT '[]',              -- JSON 배열: 추정한 것
  confidence          REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  extractor           TEXT NOT NULL,                           -- 'rule:v1' 또는 '모델이름@프롬프트버전'
  review_status       TEXT NOT NULL DEFAULT 'PENDING_REVIEW' CHECK (review_status IN ('PENDING_REVIEW','APPROVED','EDITED','REJECTED')),
  reviewed_at         TEXT,
  review_channel      TEXT CHECK (review_channel IN ('CLI','LOCAL_WEB','GITHUB_ISSUE')),
  review_note         TEXT,
  is_backfill         INTEGER NOT NULL DEFAULT 0 CHECK (is_backfill IN (0,1)), -- 과거를 나중에 채운 기록
  UNIQUE (event_key, revision),
  CHECK (review_status = 'PENDING_REVIEW' OR reviewed_at IS NOT NULL),
  CHECK (review_status NOT IN ('APPROVED','EDITED') OR event_class <> 'CUSTOMER_CONTRACT' OR contract_id IS NOT NULL)
);
CREATE INDEX ix_ev_queue    ON contract_events (review_status, ticker, filing_or_pub_date);
CREATE INDEX ix_ev_asof     ON contract_events (ticker, filing_or_pub_date);
CREATE INDEX ix_ev_contract ON contract_events (contract_id, filing_or_pub_date);

-- 계약 금액을 분기별로 나눈 값. 가중치를 곱하기 전 금액이다.
CREATE TABLE quarter_allocations (
  allocation_id   INTEGER PRIMARY KEY,
  contract_id     TEXT NOT NULL REFERENCES contracts(contract_id),
  source_event_id INTEGER NOT NULL REFERENCES contract_events(event_id), -- 어느 사건 때문에 생긴 안분인지
  fiscal_quarter  TEXT NOT NULL,
  component       TEXT NOT NULL CHECK (component IN ('NEW_CONTRACT','TERMINATION_CUT','DELAY_SHIFT')),
  gross_usd       INTEGER NOT NULL,                            -- 차감은 음수
  overlap_days    INTEGER,
  total_days      INTEGER,
  method          TEXT NOT NULL,
  in_rpo          INTEGER NOT NULL DEFAULT 0 CHECK (in_rpo IN (0,1)), -- 1이면 예측 합계에서 0으로 친다
  filing_or_pub_date TEXT NOT NULL,                            -- 근거 사건의 공표 시각 (시점 재구성용)
  recorded_at     TEXT NOT NULL,
  UNIQUE (source_event_id, contract_id, fiscal_quarter, component)
);
CREATE INDEX ix_alloc_quarter ON quarter_allocations (fiscal_quarter, contract_id);

CREATE TABLE forecasts (
  forecast_id       INTEGER PRIMARY KEY,
  ticker            TEXT NOT NULL REFERENCES tickers(ticker),
  target_quarter    TEXT NOT NULL,                             -- N+1
  baseline_id       INTEGER NOT NULL REFERENCES earnings_baselines(baseline_id),
  as_of_date        TEXT NOT NULL,
  run_type          TEXT NOT NULL CHECK (run_type IN ('LIVE','BACKTEST')),
  bear_usd          INTEGER NOT NULL,
  base_usd          INTEGER NOT NULL,
  bull_usd          INTEGER NOT NULL,
  comp_anchor       INTEGER NOT NULL DEFAULT 0,                -- 기준: 회사 전망치 중간값 또는 직전 분기 매출
  comp_non_rpo      INTEGER NOT NULL,                          -- 이 줄부터 comp_guidance까지는 예전 식(전망치 섞기)의 항목. 지금은 0
  comp_backlog_draw INTEGER NOT NULL,
  comp_new_contract INTEGER NOT NULL,
  comp_haircut      INTEGER NOT NULL,                          -- 0 또는 음수
  comp_guidance     INTEGER NOT NULL DEFAULT 0,                -- 가이던스를 섞어 바뀐 금액 (기본은 0)
  comp_calibration  INTEGER NOT NULL,                          -- 보정으로 바뀐 금액
  components_json   TEXT NOT NULL,                             -- Bear/Base/Bull 전체 내역과 계약별 기여
  draw_source       TEXT NOT NULL CHECK (draw_source IN ('RPO_12M','BACKLOG_12M','RPO_DEFAULT_PCT','LEARNED_RATE','CONTRACT_LEDGER','NONE')),
  guidance_mid      INTEGER,                                   -- 비교용. 합산하지 않는다
  scoring_hash      TEXT NOT NULL,                             -- scoring.yaml 지문. 같은 값이면 같은 결과
  flags             TEXT NOT NULL DEFAULT '[]',                -- 'M_AND_A','GUIDANCE_GAP','LOW_DATA' 등
  is_final_pre_earnings INTEGER NOT NULL DEFAULT 0 CHECK (is_final_pre_earnings IN (0,1)),
  recorded_at       TEXT NOT NULL,
  CHECK (bear_usd <= base_usd AND base_usd <= bull_usd)
);
CREATE INDEX ix_fc_lookup ON forecasts (ticker, target_quarter, as_of_date);
CREATE UNIQUE INDEX ux_fc_final ON forecasts (ticker, target_quarter, run_type, scoring_hash) WHERE is_final_pre_earnings = 1;

-- 실적이 나올 때마다 종목당 1행 추가. ticker='*'는 전체 종목(Global Prior) 행이다.
CREATE TABLE calibration_metrics (
  metric_id           INTEGER PRIMARY KEY,
  ticker              TEXT NOT NULL,
  through_quarter     TEXT NOT NULL,                           -- 이 분기 실적까지 반영
  run_type            TEXT NOT NULL CHECK (run_type IN ('LIVE','BACKTEST')),
  forecast_id         INTEGER REFERENCES forecasts(forecast_id),
  actual_usd          INTEGER,
  ape                 REAL,                                    -- |실제-Base| / 실제
  log_error           REAL,                                    -- ln(실제/Base). 양수 = 과소 추정
  in_band             INTEGER CHECK (in_band IN (0,1)),
  guidance_ape        REAL,                                    -- 가이던스 중간값의 오차 (비교 기준)
  n_quarters          INTEGER NOT NULL,
  mape                REAL,
  bias                REAL,
  band_coverage       REAL,
  slippage_n          INTEGER NOT NULL DEFAULT 0,
  slippage_rate       REAL,
  slippage_avg_quarters REAL,
  pr_n                INTEGER NOT NULL DEFAULT 0,
  pr_reliability      REAL,
  adj_bias            REAL NOT NULL,                           -- 수축 뒤 실제로 적용할 값
  adj_sigma           REAL NOT NULL,
  adj_slip            REAL NOT NULL,
  adj_tier_weights    TEXT NOT NULL,                           -- JSON
  scoring_hash        TEXT NOT NULL,
  filing_or_pub_date  TEXT NOT NULL,                           -- 실제 매출이 공표된 시각
  recorded_at         TEXT NOT NULL,
  UNIQUE (ticker, through_quarter, run_type, scoring_hash)
);
CREATE INDEX ix_cal_asof ON calibration_metrics (ticker, filing_or_pub_date);

-- [추가] 유상증자·인수·부채. 매출 식에 넣지 않고 시간순 화면과 경고에만 쓴다.
CREATE TABLE capital_events (
  capital_event_id    INTEGER PRIMARY KEY,
  event_id            INTEGER NOT NULL UNIQUE REFERENCES contract_events(event_id),
  kind                TEXT NOT NULL CHECK (kind IN ('ATM','FOLLOW_ON','PRIVATE_PLACEMENT','CONVERTIBLE','DEBT','ACQUISITION','DIVESTITURE')),
  amount_usd          INTEGER,
  is_ceiling          INTEGER NOT NULL DEFAULT 0 CHECK (is_ceiling IN (0,1)),
  shares_issued       INTEGER,
  dilution_pct        REAL,
  closing_date        TEXT,
  acquired_ltm_revenue INTEGER                                 -- 인수 대상의 연매출 (밝힌 경우)
);
