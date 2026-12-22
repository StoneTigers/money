"""검토 창구의 공통 모양. CLI, GitHub Issues, 로컬 웹이 같은 규칙으로 결정을 저장한다."""
import datetime as dt
import hashlib
import json

from ..extract.validate import DATES, ENUM, INTS, TEXT
from ..ledger.fold import fold_contracts
from ..store.db import latest_reviews, reviewed_events
from ..timeutil import now_utc

EDITABLE = {*ENUM, *TEXT, *DATES, *INTS, "tier"}
RELATIONS = ("TASK_ORDER", "AMENDMENT_ADDITIVE", "OPTION_EXERCISE", "RENEWAL")
BASELINE_EDITABLE = {"revenue", "guidance_low", "guidance_mid", "guidance_high", "rpo", "rpo_12m_pct", "backlog", "backlog_12m_pct",
                     "backlog_funded", "backlog_definition", "deferred_rev_current", "deferred_rev_noncurrent", "rpo_excludes_short_term"}


class ReviewError(Exception):
    pass


class ReviewAdapter:
    """publish: 대기 중인 후보를 창구에 올린다. poll: 사람이 내린 결정을 가져온다."""

    channel = "CLI"

    def publish(self, pending):
        raise NotImplementedError

    def poll(self):
        raise NotImplementedError


def coerce(key, value, allowed=EDITABLE):
    """화면에서 온 글자를 알맞은 값으로. 잘못된 값은 저장 전에 막는다."""
    if key not in allowed:
        raise ReviewError(f"고칠 수 없는 항목: {key}")
    if value is None or str(value).strip().lower() in ("", "null", "none"):
        return None
    v = str(value).strip()
    try:
        if key == "tier":
            if int(v) not in (1, 2, 3):
                raise ValueError
            return int(v)
        if key.endswith("_pct"):
            f = float(v)
            if not 0 <= f <= 1:
                raise ValueError
            return f
        if key in INTS or (allowed is BASELINE_EDITABLE and key != "backlog_definition"):
            n = int(v.replace(",", "").replace("_", ""))
            if n < 0:
                raise ValueError
            return n
        if key in DATES:
            return dt.date.fromisoformat(v).isoformat()
    except ValueError:
        raise ReviewError(f"{key} 값이 잘못됨: {v}") from None
    if key in ENUM and v.upper() not in ENUM[key]:
        raise ReviewError(f"{key}는 다음 중 하나: {', '.join(ENUM[key])}")
    return v.upper() if key in ENUM else v


class ReviewService:
    def __init__(self, ledger):
        self.ledger = ledger

    def events(self, ticker):
        return reviewed_events(self.ledger.read(ticker, "events"), self.ledger.read(ticker, "reviews"))

    def contracts(self, ticker):
        return fold_contracts(self.events(ticker), self.ledger.read(ticker, "calendar"))

    def find(self, prefix):
        """앞 몇 글자만으로 사건을 찾는다."""
        hits = [(tk, e) for tk in self.ledger.tickers() for e in self.ledger.read(tk, "events") if e["event_key"].startswith(prefix)]
        if len(hits) != 1:
            raise ReviewError(f"'{prefix}'에 맞는 후보가 {len(hits)}건입니다")
        return hits[0]

    def _save(self, ticker, rec, channel, note, at):
        rec = {**rec, "channel": channel, "note": note, "reviewed_at": at or now_utc()}
        rec["review_id"] = hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest()[:16]
        self.ledger.append(ticker, "reviews", [rec])
        return rec

    def decide(self, prefix, action, contract=None, parent=None, relation=None, edits=None, channel="CLI", note=None, at=None):
        """action: APPROVE | REJECT | RESET. contract: 기존 계약 id 또는 'new'."""
        ticker, raw = self.find(prefix)
        key = raw["event_key"]
        rec = {"target": key, "action": action}
        if action != "APPROVE":
            left = self._without(ticker, key)
            linked = {c["contract_id"] for c in left.values()}
            orphan = [c["contract_id"] for c in left.values() if c["parent_contract_id"] and c["parent_contract_id"] not in linked]
            if orphan:
                raise ReviewError(f"하위 계약이 연결돼 있어 뺄 수 없습니다: {', '.join(orphan)}")
            return self._save(ticker, rec, channel, note, at)
        clean = {k: coerce(k, v) for k, v in (edits or {}).items()}
        clean = {k: v for k, v in clean.items() if raw.get(k) != v}
        e = {**raw, **clean}
        if e["event_class"] == "CUSTOMER_CONTRACT":
            rec.update(self._link(ticker, key, e, contract, parent, relation))
        elif contract or parent:
            raise ReviewError("고객 계약이 아닌 사건은 계약에 연결할 수 없습니다")
        if clean:
            rec["edits"] = clean
        return self._save(ticker, rec, channel, note, at)

    def _without(self, ticker, key):
        return fold_contracts([e for e in self.events(ticker) if e["event_key"] != key])

    def _link(self, ticker, key, e, contract, parent, relation):
        if not contract:
            raise ReviewError("새 계약이면 --contract new, 있는 계약이면 --contract 계약번호를 적어 주세요")
        known = self._without(ticker, key)
        opens = contract.lower() == "new"
        if opens and e["event_type"] == "DELAY":
            raise ReviewError("지연은 있는 계약에 연결해야 합니다. 맞는 계약이 없으면 --set event_class=OTHER 로 기록만 남기세요")
        if not opens and contract not in known:
            raise ReviewError(f"없는 계약: {contract}")
        if e.get("tier") is None and (opens or e["event_type"] in ("NEW", "UPGRADE")):
            raise ReviewError("Tier가 비어 있습니다. --set tier=1 처럼 적어 주세요")
        if (e.get("amount_usd") is None) != (e.get("amount_type") in (None, "UNDISCLOSED")) and e.get("amount_type") != "TERMINATION":
            raise ReviewError("금액과 금액 종류가 맞지 않습니다. amount_usd와 amount_type을 함께 고쳐 주세요")
        if e.get("service_start") and e.get("service_end") and e["service_start"] > e["service_end"]:
            raise ReviewError("계약 시작일이 종료일보다 늦습니다")
        if bool(parent) != bool(relation):
            raise ReviewError("--parent와 --relation은 함께 써야 합니다")
        cid = f"{ticker}-{key[:6]}" if opens else contract
        if parent:
            if relation not in RELATIONS:
                raise ReviewError(f"--relation은 다음 중 하나: {', '.join(RELATIONS)}")
            if parent not in known:
                raise ReviewError(f"없는 상위 계약: {parent}")
            p = parent
            while p:
                if p == cid:
                    raise ReviewError("상위 계약이 서로 물리게 됩니다")
                p = known[p]["parent_contract_id"] if p in known else None
        return {"contract_id": cid, "parent_contract_id": parent, "relation_to_parent": relation}

    def decide_baseline(self, ticker, quarter, version, action, edits=None, channel="CLI", note=None, at=None):
        rows = [b for b in self.ledger.read(ticker, "baselines") if b["fiscal_quarter"] == quarter and b["version"] == version]
        if not rows:
            raise ReviewError(f"없는 기준점: {ticker}:{quarter}:{version}")
        rec = {"target": f"baseline:{ticker}:{quarter}:{version}", "action": action}
        clean = {k: coerce(k, v, BASELINE_EDITABLE) for k, v in (edits or {}).items()}
        if clean:
            rec["edits"] = clean
        return self._save(ticker, rec, channel, note, at)

    def pending(self, ticker):
        ev = [e for e in self.events(ticker) if e["review_status"] == "PENDING_REVIEW"]
        last = latest_reviews(self.ledger.read(ticker, "reviews"))
        base = [b for b in self.ledger.read(ticker, "baselines") if b["review_status"] == "PENDING_REVIEW"
                and f"baseline:{ticker}:{b['fiscal_quarter']}:{b['version']}" not in last]
        return sorted(ev, key=lambda e: (e["filing_or_pub_date"], e["event_key"])), base
