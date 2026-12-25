"""raw/<CIK>.json → out/<CIK>.json (회사 화면 그림 자료: q 분기 현금, sh 주식 수, ev 낸 서류, px 주가).
점수·계산용 값은 넣지 않는다. 튀는 값은 아래 규칙으로 거른다.
쓰는 법: python3 -I build.py <scores.json> [prices.json] [--only 티커,티커]"""
import json,sys,os
from datetime import date
def days(a,b): return (date.fromisoformat(b)-date.fromisoformat(a)).days
def r2(v): return int(float(f'{v:.1e}')) if v else 0
def latest(rows,dur=False):
    o={}
    for s,e,v,f in rows:
        if bool(s)!=dur: continue
        k=(s,e) if dur else e
        if k not in o or f>o[k][1]: o[k]=(v,f)
    return {k:v[0] for k,v in o.items()}
LX='DebtSecuritiesCurrent DebtSecuritiesAvailableForSaleExcludingAccruedInterestCurrent HeldToMaturitySecuritiesCurrent DebtSecuritiesHeldToMaturityExcludingAccruedInterestAfterAllowanceForCreditLossCurrent OtherShortTermInvestments TimeDepositsAtCarryingValue BankTimeDeposits ShortTermInvestments MarketableSecuritiesCurrent AvailableForSaleSecuritiesDebtSecuritiesCurrent AvailableForSaleSecuritiesCurrent CertificatesOfDepositAtCarryingValue'.split()
NONCUR=['MarketableSecuritiesNoncurrent','AvailableForSaleSecuritiesDebtSecuritiesNoncurrent']
def money(F,by_date=None,report_end=None):
    """가진 돈(현금 + 팔 수 있는 투자). 화면의 '가진 돈' 숫자와 같은 뜻.
    by_date 를 주면 그날까지 낸 보고서의 값만 쓴다. report_end 는 가장 새 보고서의 기준일.
    'Cash' 태그는 보고서별 값에서는 읽지 않는다(화면의 두 숫자를 하나로)."""
    tags=['CashAndCashEquivalentsAtCarryingValue','Cash','CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents',*LX,*NONCUR,'CashCashEquivalentsAndShortTermInvestments','MarketableSecurities','RestrictedCashCurrent','RestrictedCashAndCashEquivalentsAtCarryingValue','RestrictedCashNoncurrent','RestrictedCashAndCashEquivalentsNoncurrent','RestrictedCash','RestrictedCashAndCashEquivalents']
    V={t:latest([x for x in F.get(t,[]) if not by_date or x[3]<=by_date]) for t in tags}
    ends=set()
    for t in tags[:3]+['CashCashEquivalentsAndShortTermInvestments']: ends|=set(V[t])
    out={}
    for d in ends:
        g=lambda *t:max((V[k][d] for k in t if d in V[k]),default=0)
        cash=g('CashAndCashEquivalentsAtCarryingValue','Cash') or g('CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents')
        st=g('ShortTermInvestments','MarketableSecuritiesCurrent','AvailableForSaleSecuritiesDebtSecuritiesCurrent','AvailableForSaleSecuritiesCurrent')
        liq0=max(cash+st,g('CashCashEquivalentsAndShortTermInvestments'))+g(*NONCUR)
        if d==report_end:      # 가장 새 분기는 점수와 같이 그 보고서에 실린 값만
            same={t:latest([x for x in F.get(t,[]) if x[3]==by_date]) for t in tags}
            g=lambda *t:max((same[k][d] for k in t if d in same[k]),default=0)
        c0=g('CashAndCashEquivalentsAtCarryingValue')
        c1=c0 or max(0,g('CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents')-max(g('RestrictedCashCurrent','RestrictedCashAndCashEquivalentsAtCarryingValue')+g('RestrictedCashNoncurrent','RestrictedCashAndCashEquivalentsNoncurrent'),g('RestrictedCash','RestrictedCashAndCashEquivalents')))
        s1=g(*LX);l1=g(*NONCUR)
        if not s1 and not l1: s1=g('MarketableSecurities')
        l=max(c1+s1,g('CashCashEquivalentsAndShortTermInvestments'))+l1
        liq=l if c0 or not liq0 else (l if c1 and l else liq0)
        if l==0: liq=liq0
        if cash or liq: out[d]=liq
    return out
def quarters(F,by_date=None,report_end=None):
    if by_date: F={**F,**{t:[x for x in F.get(t,[]) if x[3]<=by_date] for t in('NetCashProvidedByUsedInOperatingActivities','NetCashProvidedByUsedInOperatingActivitiesContinuingOperations')}}
    d={}
    for t in('NetCashProvidedByUsedInOperatingActivitiesContinuingOperations','NetCashProvidedByUsedInOperatingActivities'):
        d.update(latest(F.get(t,[]),True))
    by={}
    for (s,e),v in d.items(): by.setdefault(s,{})[e]=v
    ocf={e:v for (s,e),v in d.items() if 80<=days(s,e)<=100}
    # 누적 값의 차이를 먼저 쓴다(누적 값을 '한 분기'로 잘못 적은 보고서가 있음)
    for s,m in by.items():
        es=sorted(m)
        for a,b in zip(es,es[1:]):
            if 80<=days(a,b)<=100 and 80<=days(s,a): ocf[b]=m[b]-m[a]
    # 네 분기 합이 한 해 값과 크게 다른 회사는 그리지 않는다
    for (s,e),v in d.items():
        if 350<=days(s,e)<=380 and e>='2024-06-30':
            qs=[x for k,x in ocf.items() if s<k<=e]
            if len(qs)==4 and abs(sum(qs)-v)>0.2*max(map(abs,qs))+0.03*abs(v): return None
    use=money(F,by_date,report_end)
    ends=[e for e in sorted(set(use)&set(ocf)) if e>='2023-09-30'][-13:]
    # 앞뒤보다 200배 넘게 작은 값은 단위를 잘못 적은 것
    def odd(m,i):
        n=[abs(m[ends[j]]) for j in(i-2,i-1,i+1,i+2) if 0<=j<len(ends) and m[ends[j]]]
        return n and abs(m[ends[i]])*200<sorted(n)[len(n)//2]
    bad={e for i,e in enumerate(ends) if odd(use,i) or (odd(ocf,i) and abs(ocf[e])<10000)}
    ends=[e for e in ends if e not in bad]
    # 중간이 6개월 넘게 비면 그 뒤만 쓴다
    for i in range(len(ends)-1,0,-1):
        if days(ends[i-1],ends[i])>200: ends=ends[i:];break
    q=[[e,r2(use[e]),r2(ocf[e])] for e in ends if use[e]>=0]
    return q if len(q)>=4 and q[-1][0]>='2025-12-31' else None
def restated(F,ratios):
    """같은 기간의 주식 수를 뒤 보고서가 다시 적은 값이, 한 보고서 안에서 두 군데 넘게 같은 배수면 병합·분할. (앞 보고일, 뒤 보고일, k=옛 값/새 값)"""
    rows=[]
    for t in('CommonStockSharesOutstanding','WeightedAverageNumberOfSharesOutstandingBasic'):
        for st,e,v,f in F.get(t,[]):
            if v>0: rows.append((f,t,st,e,v))
    seen={};by={}
    for f,t,st,e,v in sorted(rows,key=lambda x:x[0]):
        key=(t,st,e)
        if key in seen and f>seen[key][1]:
            old,of=seen[key];k=old/v;m=max(k,1/k)
            r=round(m)
            if m>=1.9 and abs(m/r-1)<0.02: by.setdefault(f,[]).append((r if k>1 else 1/r,of))
            elif abs(m-1.5)<0.02: by.setdefault(f,[]).append((1.5 if k>1 else 1/1.5,of))
        seen[key]=(v,f)
    out=[]
    for f,l in sorted(by.items()):
        for k in sorted({k for k,_ in l}):
            same=[of for k2,of in l if abs(k2/k-1)<0.05]
            if len(same)<2: continue
            of=max(same)
            if any(abs(g[2]/k-1)<0.05 and days(g[1],f)<430 for g in out): continue
            out.append([of,f,k,None])
    return out
def shares(F):
    """주식 수. 돌려주는 값: (목록, 병합·분할 목록, 버린 까닭). 확실하지 않으면 짧게 보여 주거나 비운다."""
    def series(t):
        o={}
        for _,e,v,f in sorted(F.get(t,[]),key=lambda x:x[3]):
            if e>f or e<'2023-09-30' or v<10000: continue      # 보고일보다 뒤 날짜·1만 주 미만은 잘못 적은 값
            o[e]=(v,f)
        out=[]
        for e,(v,f) in sorted(o.items()):
            if out and days(out[-1][0],e)<60:
                if f>=out[-1][2]: out[-1]=[e,v,f]
            else: out.append([e,v,f])
        return out
    s=series('EntityCommonStockSharesOutstanding')
    if len(s)<2: s=series('CommonStockSharesOutstanding')
    if len(s)<2: return None,[],'없음'
    tagged=[max(v,1/v) for _,e,v,_ in F.get('StockholdersEquityNoteStockSplitConversionRatio1',[]) if v and v>0 and max(v,1/v)>=1.45]
    splits=[]
    for a,b,k,_ in restated(F,tagged):
        # 옛 기준 점과 새 기준 점의 경계: a~b 사이에서 배수와 가장 잘 맞는 자리
        lg=__import__('math').log
        cand=[i for i in range(1,len(s)) if s[i-1][2]<=b and s[i][2]>=a]
        if not cand:
            for p in s:
                if p[2]<=a: p[1]/=k
            continue
        i=min(cand,key=lambda i:abs(lg(s[i][1]*k/s[i-1][1])))
        if abs(lg(s[i][1]*k/s[i-1][1]))<min(abs(lg(s[i][1]/s[i-1][1])),lg(4)):
            for p in s[:i]: p[1]/=k
            splits.append((s[i-1][0],s[i][0],max(k,1/k),'rev' if k>1 else 'fwd'))
        else:                                   # 어디서 바뀌었는지 모르면 새 기준 점만
            keep=[p for p in s if p[2]>=b]
            s=keep;splits=[]
        if len(s)<2: break
    if len(s)<2: return None,[],'병합 뒤 짧음'
    # 병합을 반영한 뒤에: 앞뒤와 동떨어진 한 점은 버린다
    i=1
    while i<len(s)-1:
        a,b,c=s[i-1][1],s[i][1],s[i+1][1]
        if (b>1.6*a and b>1.6*c or b<a/1.6 and b<c/1.6) and 1/1.5<c/a<1.5: del s[i]
        else: i+=1
    def cut(i):
        nonlocal s,splits
        d=s[i][0];s=s[i:];splits=[x for x in splits if x[1]>d]
    for i in range(len(s)-1,0,-1):
        if not 1/100<s[i][1]/s[i-1][1]<100: cut(i);break     # 100배 넘게 뛰면 단위 오류나 빠뜨린 병합
    # 설명되지 않는 급감(1/3 넘게)은 빠뜨린 병합일 수 있으므로 그 뒤만
    for i in range(len(s)-1,0,-1):
        if s[i][1]<0.67*s[i-1][1]: cut(i);break
    # 가장 새 보고서가 다시 적은 평균 주식 수와 어긋나는 점은 옛 기준 → 그 뒤만
    w={}
    for st,e,v,f in sorted(F.get('WeightedAverageNumberOfSharesOutstandingBasic',[]),key=lambda x:x[3]):
        if st and 80<=days(st,e)<=100 and v>0: w[e]=v
    def near(d):
        c=[(abs(days(e,d)),v) for e,v in w.items() if -45<=days(e,d)<=120]
        return min(c)[1] if c else None
    for i in range(len(s)-1,-1,-1):
        v=near(s[i][0])
        if v and not 0.6<s[i][1]/v<6:
            if i==len(s)-1 and s[i][1]/v<0.6: return None,[],'주식 종류'
            if i<len(s)-1: cut(i+1)
            break
    v=near(s[-1][0])
    if v and s[-1][1]/v<0.7: return None,[],'주식 종류'
    flips=sum(1 for a,b,c in zip(s,s[1:],s[2:]) if (b[1]/a[1]>1.5 and c[1]/b[1]<0.67) or (b[1]/a[1]<0.67 and c[1]/b[1]>1.5))
    if flips: return None,[],'오르내림'
    if len(s)<2 or s[-1][0]<'2026-01-01': return None,[],'오래됨'
    return [[e,round(v)] for e,v,_ in s],splits,''
def mismatch(F,sh):
    """마지막 확인: 뒤 보고서가 다시 적은 주식 수로 구한 병합 배수와 어긋나는 점이 있으면 주식 수를 통째로 뺀다."""
    by={}
    for _,e,x,f in F.get('CommonStockSharesOutstanding',[]):
        if x>0 and f>'2023-08': by.setdefault(f,{}).setdefault(e,x)
    fs=sorted(by);ev=[]
    for i in range(1,len(fs)):
        for j in range(i-1,max(-1,i-6),-1):
            c=set(by[fs[j]])&set(by[fs[i]])
            if c:
                r=min((by[fs[j]][e]/by[fs[i]][e] for e in c),key=lambda r:abs(r-1))
                if (r>1.2 or r<1/1.2) and not 700<r<1300 and not 1/1300<r<1/700: ev.append((fs[j],fs[i],r))
                break
    raw={}
    for _,e,x,f in F.get('EntityCommonStockSharesOutstanding',[]):
        if e not in raw or f<raw[e][1]: raw[e]=(x,f)
    for e,x in sh:
        if e not in raw or not x: continue
        v,f=raw[e];t=1.0;amb=False
        for a,b,r in ev:
            if f<=a: t*=r
            elif f<b: amb=True
        if not amb and not 1/1.2<v/x/t<1.2: return True
    return False
def events(raw,cik,sh,splits,cap):
    ev=[]
    for dt,form,items,acc,doc in raw['filings']:
        if dt<'2024-01-01': continue
        it=items.split(',')
        kind='sale' if form in('424B5','424B4') else 'reg' if form in('S-3','S-1','S-3ASR') else 'pp' if form=='8-K' and '3.02' in it else 'list' if form=='8-K' and '3.01' in it else None
        if not kind: continue
        if kind=='sale':
            if 'exfilingfees' in doc.lower().replace('-','').replace('_',''): continue
            if any('2.03' in i2.split(',') and abs(days(d2,dt))<=14 for d2,f2,i2,_,_ in raw['filings'] if f2=='8-K'): continue   # 빚을 낸 때의 서류
            if any(x[1]=='sale' and abs(days(x[0],dt))<=5 for x in ev): continue
            # 채권 발행 서류를 '새 주식 판매'로 읽지 않도록: 앞뒤 주식 수가 2% 넘게 늘었을 때만
            # 작은 회사의 판매 서류는 거의 주식이라 그대로 두고, 큰 회사는 채권이 많아 주식 수가 5% 넘게 늘었을 때만
            before=[v for e,v in sh or [] if e<=dt];after=[v for e,v in sh or [] if e>dt]
            ok=cap<2e9 or bool(before and after and after[min(1,len(after)-1)]>before[-1]*1.05)
            if not ok: continue
        ev.append([dt,kind,form,acc.replace('-','')+'/'+doc])
    for a,b,r,w in splits:
        n=f'{r:g}주를 1주로' if w=='rev' else f'1주를 {r:g}주로'
        ev.append([b,'split',n,''])
    ev.sort(reverse=True);return ev[:60]
HOLD_SH={'SNEX','DVLT','DBGI','CIMG','MBLY','HG','AMZE','ZSPC','GWAV','CYN','UAVS','VIVK','KITT','AMOD','TNXP','BIAF','ALLR','KALA','SDOT','INHD','NVVE','CIIT','GRDX','CING','CYCU','LNAI','YARW','BLNE','XCUR','OKUR','FCUV','FTFT','CDIX','SNES','DIT','REED','NXXT'}
HOLD_Q={'ZURA','BKTI','SMID','BGSF','VSEE','ELAB','STRZ','RJET','FRNM','BXBL'}
if __name__=='__main__':
    D=json.load(open(sys.argv[1]));c=D['cols']
    args=sys.argv[2:];only=None
    if '--only' in args: i=args.index('--only');only=set(args[i+1].split(','));del args[i:i+2]
    PX=json.load(open(args[0])) if args else {}
    os.makedirs('out',exist_ok=True)
    from collections import Counter
    n=Counter();why=Counter()
    for r in D['rows']:
        o=dict(zip(c,r))
        if only and o['k'] not in only: continue
        p=f"raw/{o['c']}.json"
        if not os.path.exists(p): n['원자료 없음']+=1;continue
        raw=json.load(open(p));F=raw['facts'];n['회사']+=1
        q=quarters(F,o['f'],o['e']);sh,sp,w=shares(F)
        if sh and mismatch(F,sh): sh,sp,w=None,[],'병합 확인 안 됨'
        # 대조에서 원자료 자체가 틀렸거나 규칙으로 못 거른 곳은 비워 둔다
        if o['k'] in HOLD_SH: sh,sp,w=None,[],'대조에서 뺌'
        if o['k'] in HOLD_Q: q=None
        why[w or '씀']+=1
        ev=events(raw,o['c'],sh,sp,o['cap'])
        out={}
        if q: out['q']=q;n['현금 그림']+=1
        if sh:
            out['sh']=sh;n['주식 수 숫자']+=1
            if len(sh)>=4: n['주식 수 그림']+=1
        if ev: out['ev']=ev;n['서류']+=1
        if q or (sh and len(sh)>=4): n['그림 하나 이상']+=1
        f=f"out/{o['c']}.json"
        if out: json.dump(out,open(f,'w'),ensure_ascii=False,separators=(',',':'))
        elif os.path.exists(f): os.remove(f)
    print(dict(n));print('주식 수',dict(why))
