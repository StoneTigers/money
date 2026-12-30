"""분기 매출·본업 이익 원자료: data.sec.gov companyfacts에서 필요한 이름표만 raw/<CIK>.json에 남긴다. 받은 회사는 건너뛴다.
쓰는 법: python3 -I fetch.py <scores.json>   (초당 8번 이하, 연락처 없는 일반 이름으로 접속)"""
import json,sys,gzip,time,threading,urllib.request,urllib.error,os
from concurrent.futures import ThreadPoolExecutor
TAGS=['Revenues','RevenueFromContractWithCustomerExcludingAssessedTax','RevenueFromContractWithCustomerIncludingAssessedTax','SalesRevenueNet','RevenuesNetOfInterestExpense','OperatingIncomeLoss']
L=threading.Lock();last=[0]
def get(u):
    for n in range(4):
        with L:
            w=last[0]+0.125-time.time()
            if w>0:time.sleep(w)
            last[0]=time.time()
        try:
            r=urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'research-script/1.0','Accept-Encoding':'gzip'}),timeout=60)
            b=r.read();return json.loads(gzip.decompress(b) if r.headers.get('Content-Encoding')=='gzip' else b)
        except urllib.error.HTTPError as e:
            if e.code==404:return None
            time.sleep(4*(n+1))
        except Exception:time.sleep(4*(n+1))
    raise RuntimeError(u)
def one(cik):
    cf=get(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json');out={}
    for t in TAGS:
        u=((cf or {}).get('facts',{}).get('us-gaap',{}).get(t) or {}).get('units',{}).get('USD')
        if u:out[t]=[[x.get('start'),x['end'],x['val'],x['filed'],x.get('form')] for x in u if x['end']>='2023-01-01' and x.get('start')]
    json.dump(out,open(f'{D}/raw/{cik}.json','w'),separators=(',',':'))
D=os.path.dirname(os.path.abspath(__file__))
d=json.load(open(sys.argv[1]));c=d['cols']
todo=sorted({r[c.index('c')] for r in d['rows'] if not os.path.exists(f"{D}/raw/{r[c.index('c')]}.json")})
print('받을 곳',len(todo),flush=True);err=[]
def safe(k):
    try:one(k)
    except Exception as e:err.append(k)
with ThreadPoolExecutor(6) as p:list(p.map(safe,todo))
print('끝, 실패',len(err),err[:10])
