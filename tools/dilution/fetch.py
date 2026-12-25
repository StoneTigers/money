"""회사별 SEC 자료(data.sec.gov)를 받아 필요한 것만 raw/<CIK>.json 에 남긴다. 다시 부르면 이미 받은 것은 건너뛴다.
쓰는 법: python3 -I fetch.py <scores.json> [티커 ...]   (티커를 주면 그 회사만 새로 받음: 새 공시가 난 회사 갱신용)"""
import json,sys,gzip,time,threading,urllib.request,os
from concurrent.futures import ThreadPoolExecutor
LIQ='Cash ShortTermInvestments MarketableSecuritiesCurrent AvailableForSaleSecuritiesDebtSecuritiesCurrent AvailableForSaleSecuritiesCurrent CashCashEquivalentsAndShortTermInvestments MarketableSecuritiesNoncurrent AvailableForSaleSecuritiesDebtSecuritiesNoncurrent MarketableSecurities DebtSecuritiesCurrent DebtSecuritiesAvailableForSaleExcludingAccruedInterestCurrent HeldToMaturitySecuritiesCurrent DebtSecuritiesHeldToMaturityExcludingAccruedInterestAfterAllowanceForCreditLossCurrent OtherShortTermInvestments TimeDepositsAtCarryingValue BankTimeDeposits CertificatesOfDepositAtCarryingValue RestrictedCashCurrent RestrictedCashAndCashEquivalentsAtCarryingValue RestrictedCashNoncurrent RestrictedCashAndCashEquivalentsNoncurrent RestrictedCash RestrictedCashAndCashEquivalents'.split()
TAGS={'us-gaap':LIQ+['NetCashProvidedByUsedInOperatingActivities','NetCashProvidedByUsedInOperatingActivitiesContinuingOperations','CashAndCashEquivalentsAtCarryingValue','CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents','StockholdersEquityNoteStockSplitConversionRatio1','CommonStockSharesOutstanding','WeightedAverageNumberOfSharesOutstandingBasic'],'dei':['EntityCommonStockSharesOutstanding']}
L=threading.Lock();last=[0]
def get(u):
    for n in range(5):
        with L:
            w=last[0]+0.13-time.time()
            if w>0: time.sleep(w)
            last[0]=time.time()
        try:
            r=urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'dilution-research','Accept-Encoding':'gzip'}),timeout=60)
            b=r.read()
            return json.loads(gzip.decompress(b) if r.headers.get('Content-Encoding')=='gzip' else b)
        except urllib.error.HTTPError as e:
            if e.code==404: return None
            time.sleep(3*(n+1))
        except Exception: time.sleep(3*(n+1))
    raise RuntimeError(u)
def one(cik):
    cf=get(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json')
    sub=get(f'https://data.sec.gov/submissions/CIK{cik:010d}.json')
    out={'facts':{},'filings':[]}
    for tx,tags in TAGS.items():
        for t in tags:
            u=((cf or {}).get('facts',{}).get(tx,{}).get(t) or {}).get('units')
            if u: out['facts'][t]=[[x.get('start'),x['end'],x['val'],x['filed']] for xs in u.values() for x in xs if x['end']>='2022-09-01']
    r=(sub or {}).get('filings',{}).get('recent',{})
    for i,f in enumerate(r.get('form',[])):
        d=r['filingDate'][i]
        if d>='2023-01-01' and f in('424B5','424B4','424B2','S-3','S-1','S-3ASR','8-K'):
            out['filings'].append([d,f,r['items'][i],r['accessionNumber'][i],r['primaryDocument'][i]])
    json.dump(out,open(f'raw/{cik}.json','w'),separators=(',',':'))
if __name__=='__main__':
    d=json.load(open(sys.argv[1]));c=d['cols'];only=set(sys.argv[2:])
    todo=sorted({r[c.index('c')] for r in d['rows'] if (r[0] in only if only else not os.path.exists(f"raw/{r[c.index('c')]}.json"))})
    print('받을 곳',len(todo),flush=True);err=[]
    def safe(k):
        try: one(k)
        except Exception as e: err.append(k)
    with ThreadPoolExecutor(8) as p: list(p.map(safe,todo))
    print('끝 실패',len(err),err[:10])
