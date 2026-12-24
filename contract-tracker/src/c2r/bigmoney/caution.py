"""'실적 조심' 표시 두 가지와 '선수금 증가' 사실. 인터넷을 쓰지 않는다.

evaluate(companyfacts, sic) -> dict. 규칙과 숫자는 시험(2026-12-24) 전에 고정한 그대로다.
바꾸면 화면의 "100곳 중 몇 곳" 비율을 쓸 수 없고 새 보고서로 다시 시험해야 한다.
미국 회사(10-Q/10-K)로만 시험했다. 한국 회사와 20-F를 내는 회사에는 쓰지 않는다.
"""
import collections, datetime as D
TAGS = dict(
    rev=['RevenueFromContractWithCustomerExcludingAssessedTax', 'Revenues', 'SalesRevenueNet', 'RevenueFromContractWithCustomerIncludingAssessedTax', 'SalesRevenueGoodsNet'],
    oi=['OperatingIncomeLoss'], ni=['NetIncomeLoss'],
    cfo=['NetCashProvidedByUsedInOperatingActivities', 'NetCashProvidedByUsedInOperatingActivitiesContinuingOperations'],
    cogs=['CostOfRevenue', 'CostOfGoodsAndServicesSold', 'CostOfGoodsSold'], acq=['PaymentsToAcquireBusinessesNetOfCashAcquired'],
    ar=['AccountsReceivableNetCurrent', 'ReceivablesNetCurrent'], ca=['ContractWithCustomerAssetNetCurrent'], inv=['InventoryNet'],
    cl=['ContractWithCustomerLiabilityCurrent', 'DeferredRevenueCurrent'], gw=['Goodwill'], at=['Assets'])
FLOW = ('rev', 'oi', 'ni', 'cfo', 'cogs', 'acq')
_o = lambda s: D.date.fromisoformat(s).toordinal()


def quarters(cf):
    """분기마다 처음 낸 10-Q/10-K 한 건을 골라 이번 값(q)과 같은 서류의 1년 전 값(p)을 뽑는다."""
    g = cf.get('facts', {}).get('us-gaap', {})
    allv, by, A = collections.defaultdict(list), collections.defaultdict(lambda: collections.defaultdict(dict)), {}
    for n, tags in TAGS.items():
        for tg in tags:
            for x in g.get(tg, {}).get('units', {}).get('USD', []):
                if x['form'][:4] not in ('10-Q', '10-K') or x['filed'] < '2010':
                    continue
                s = _o(x['start']) if x.get('start') else None
                e = _o(x['end']); k = (n, tg); a = A.setdefault(x['accn'], [x['filed'], x['form'], 0])
                by[x['accn']][k][s, e] = x['val']; allv[k].append((s, e, x['filed'], x['val']))
                if s and n in ('rev', 'oi', 'ni', 'cfo') and e > a[2]:
                    a[2] = e

    def flow(facts, k, E, fd):
        c = [(s, e, v) for (s, e), v in facts.items() if s and abs(e - E) <= 6]
        for s, e, v in c:
            if 80 <= e - s <= 100:
                return v
        for s, e, v in sorted(c, key=lambda x: x[0] - x[1]):
            if e - s > 100:
                z = [(f2, v2) for s2, e2, f2, v2 in allv[k] if s2 and f2 <= fd and abs(s2 - s) <= 6 and 80 <= e - e2 <= 100]
                if z:
                    return v - max(z)[1]
    rows = {}
    for ac, (fd, fm, E) in A.items():
        if not E or fm not in ('10-K', '10-Q', '10-KT') or not 0 <= _o(fd) - E <= 200:
            continue
        r = dict(accession=ac, filed=fd, form=fm, E=E)
        for n, tags in TAGS.items():
            for tg in tags:
                f = by[ac].get((n, tg))
                if not f:
                    continue
                if n in FLOW:
                    a = flow(f, (n, tg), E, fd)
                    p = flow(f, (n, tg), E - 365, fd) if a is not None else None
                    if a is None or (n + 'q' in r and p is None):
                        continue
                    r[n + 'q'], r[n + 'p'] = a, p
                    if p is not None:
                        break
                else:
                    v = [v for (s, e), v in f.items() if abs(e - E) <= 6]
                    if v:
                        r[n], r[n + 't'] = v[0], tg
                        break
        if E not in rows or fd < rows[E]['filed']:
            rows[E] = r
    return [rows[e] for e in sorted(rows)]


def _calc(R, i):
    r = R[i]; m = {}
    def lag(k):
        return R[i - k] if i >= k and abs(r['E'] - R[i - k]['E'] - 91.25 * k) < 12 else None
    def ttm(n):
        if i < 3 or not 255 <= r['E'] - R[i - 3]['E'] <= 290:
            return None
        v = [x.get(n) for x in R[i - 3:i + 1]]
        return None if None in v else sum(v)
    def growth(n):
        y = lag(4)
        return r[n] / y[n] - 1 if y and r.get(n) is not None and y.get(n) and y[n] > 0 and r[n + 't'] == y[n + 't'] else None
    m['yoy'] = r['revq'] / r['revp'] - 1 if r.get('revq') is not None and (r.get('revp') or 0) > 0 else None
    m['ttm'] = ttm('revq'); y = lag(4)
    m['cl_growth'], m['inv_growth'], m['gw_growth'] = growth('cl'), growth('inv'), growth('gw')
    def days(x, a, b):
        return a / b * 91.25 if a is not None and b else None
    ds = lambda x: days(x, x['ar'] + (x.get('ca') or 0) if x.get('ar') is not None else None, x.get('revq'))
    di = lambda x: days(x, x.get('inv'), x.get('cogsq'))
    a, b = ds(r), ds(y) if y else None
    m['dso'], m['dso_up'] = a, a - b if a is not None and b is not None and r['art'] == y.get('art') and r['revq'] > 0 else None
    a, b = di(r), di(y) if y else None
    m['dio'], m['dio_up'] = a, a - b if a is not None and b is not None and r['cogsq'] > 0 else None
    q = [x.get('acqq') or 0 for x in R[max(0, i - 3):i + 1]]
    m['acquired'] = (len(q) == 4 and bool(r.get('at')) and sum(q) > .05 * r['at']) or (m['gw_growth'] or 0) > .10
    return m


def evaluate(cf, sic):
    """status: ok / not_covered. 확인하지 못한 항목은 None이며 '괜찮음'으로 보여 주면 안 된다."""
    R = quarters(cf)
    if 6000 <= int(sic or 0) <= 6799:
        return dict(status='not_covered', reason='financial')
    if len(R) < 9:
        return dict(status='not_covered', reason='short_history')
    i = len(R) - 1; r, m = R[i], _calc(R, i); pm = _calc(R, i - 1) if abs(r['E'] - R[i - 1]['E'] - 91.25) < 12 else None
    if m['ttm'] is None or m['ttm'] < 50e6:
        return dict(status='not_covered', reason='revenue_missing' if m['ttm'] is None else 'revenue_under_50m')
    out = dict(status='ok', period_end=D.date.fromordinal(r['E']).isoformat(), filed=r['filed'], accession=r['accession'])
    y, y1 = m['yoy'], pm['yoy'] if pm else None
    v = None
    if None not in (y, y1) and r.get('oiq') is not None and r.get('oip') is not None:
        v = y1 - y >= .10 and r['oip'] - r['oiq'] >= .02 * m['ttm']
    out['earnings_drop'] = dict(on=v, revenue_growth=y, revenue_growth_prev_quarter=y1, operating_income=r.get('oiq'), operating_income_year_ago=r.get('oip'))
    ar = None if m['dso_up'] is None or not pm or pm['dso_up'] is None else m['dso_up'] >= 15 and pm['dso_up'] >= 15
    iv = None if None in (m['dio_up'], m['inv_growth'], y) else m['dio_up'] >= 30 and m['inv_growth'] > y
    v = None if ar is None and iv is None else bool(ar or iv)
    if v and m['acquired']:
        v = None   # 큰 인수 뒤에는 비교가 어긋나므로 판단하지 않음
    out['unpaid_or_stock'] = dict(on=v, receivables=ar, inventory=iv, receivable_days=m['dso'], receivable_days_change=m['dso_up'], inventory_days=m['dio'], inventory_days_change=m['dio_up'], skipped_for_acquisition=bool((ar or iv) and m['acquired']))
    g = m['cl_growth']
    v = None if g is None or y is None else g - y >= .15 and r['cl'] >= .10 * m['ttm']
    out['advance_payments'] = dict(on=v, growth=g, revenue_growth=y, balance=r.get('cl'))
    return out
