"""분기 매출·본업 이익: raw/<CIK>.json(fetch.py가 받은 SEC 숫자 자료) → 회사별 분기 값. AI를 쓰지 않고 코드로만 만든다.
쓰는 법: python3 -I build_fin.py <scores.json> <나갈 파일.json>
- 분기 값은 석 달짜리 값을 그대로 쓰고, 없으면(주로 4분기) 같은 날 시작한 더 긴 값에서 앞 기간 값을 빼서 구한다.
- 매출 이름표는 회사마다 다르다. 가장 새 분기까지 있는 이름표를 쓰고 빈 분기만 다른 이름표로 메운다.
- 공개 값은 다른 공개 숫자와 같이 앞 두 자리 어림. 매출이 네 분기 넘게 없으면 그 회사는 넣지 않는다(빈칸을 지어내지 않는다).
"""
import json,sys,os
from datetime import date
D=os.path.dirname(os.path.abspath(__file__))
REV=['Revenues','RevenueFromContractWithCustomerExcludingAssessedTax','RevenueFromContractWithCustomerIncludingAssessedTax','SalesRevenueNet','RevenuesNetOfInterestExpense']
dd=lambda a,b:(date.fromisoformat(b)-date.fromisoformat(a)).days
def r2(v): return int(float(f'{v:.1e}')) if v else 0
def quarters(rows):
    """[[start,end,val,filed,form]] → {분기 끝날: 값}. 석 달짜리 값은 가장 나중에 낸 것을 쓴다.
    긴 기간 값에서 빼서 구할 때(주로 4분기)는 그 긴 값을 낸 날까지 알려진 앞 기간 값으로 뺀다. 앞 기간 값이 그 뒤에 5% 넘게 고쳐졌으면
    (사업을 떼어 내 숫자를 다시 적은 경우 등) 기준이 달라 뺄 수 없으므로 그 분기는 비운다."""
    V={}
    for s,e,v,f,_ in rows: V.setdefault((s,e),[]).append((f,v))
    for k in V: V[k].sort()
    last=lambda k:V[k][-1]
    def asof(k,f):
        x=[z for z in V[k] if z[0]<=f]
        if not x: return None
        v=x[-1][1];n=last(k)[1]
        return v if abs(v-n)<=0.05*max(abs(v),abs(n),1) else None
    Q={}
    for (s,e) in V:
        if 80<=dd(s,e)<=100: Q[e]=last((s,e))[1]
    for (s,e) in sorted(V,key=lambda k:dd(*k)):
        if e in Q or dd(s,e)<=100: continue
        f,v=last((s,e))
        prev=[k for k in V if k[0]==s and 80<=dd(k[1],e)<=100]
        if prev:
            p=asof(prev[0],f)
            if p is not None: Q[e]=v-p
            continue
        inside=sorted(k for k in V if 80<=dd(*k)<=100 and s<k[1]<e and dd(k[1],e)>=80)
        ends=sorted({k[1] for k in inside});need=round(dd(s,e)/91.3)-1
        if need>=1 and len(ends)==need and all(80<=dd(a,b)<=100 for a,b in zip(ends,ends[1:])) and 80<=dd(ends[-1],e)<=100:
            parts=[asof(next(k for k in inside if k[1]==x),f) for x in ends]
            if all(p is not None for p in parts): Q[e]=v-sum(parts)
    return Q
def one(raw):
    """매출 이름표는 섞지 않는다: 가장 새 분기까지 있는 이름표 가운데 최근 네 분기 합이 가장 큰 것 하나(전체 매출이 부분 매출보다 크다).
    그 이름표에 없는 분기는, 겹치는 분기에서 두 이름표 값이 2% 안으로 같을 때만 다른 이름표로 메운다(회사가 이름표를 바꾼 경우)."""
    tags=[(t,quarters(raw[t])) for t in REV if raw.get(t)]
    tags=[(t,q) for t,q in tags if q]
    rev={}
    if tags:
        top=max(max(q) for t,q in tags)
        cand=[(sum(q[e] for e in sorted(q)[-4:]),t,q) for t,q in tags if max(q)==top]
        _,bt,rev=max(cand);rev=dict(rev)
        for t,q in tags:
            if t==bt: continue
            both=[e for e in q if e in rev]
            if both and all(abs(q[e]-rev[e])<=0.02*max(abs(q[e]),abs(rev[e]),1) for e in both):
                for e in q: rev.setdefault(e,q[e])
    rev={e:v for e,v in rev.items() if v>=0}                  # 음수 매출은 기준이 섞인 값이라 비운다
    op=quarters(raw['OperatingIncomeLoss']) if raw.get('OperatingIncomeLoss') else {}
    return rev,op
if __name__=='__main__':
    S=json.load(open(sys.argv[1]));c=S['cols'];out={};n={'회사':0,'자료없음':0,'매출있음':0,'매출_기준분기까지':0,'본업이익도':0,'매출0뿐':0,'비운 분기':0}
    for r in S['rows']:
        o=dict(zip(c,r));p=f"{D}/raw/{o['c']}.json";n['회사']+=1
        if not os.path.exists(p): n['자료없음']+=1;continue
        rev,op=one(json.load(open(p)))
        ends=sorted(e for e in rev if e>='2023-09-01')[-13:]
        if len(ends)<4: continue
        if not any(rev[e] for e in ends): n['매출0뿐']+=1;continue
        n['매출있음']+=1
        if not o.get('e') or abs(dd(ends[-1],o['e']))>10: continue      # 화면의 기준 분기와 같은 때까지 있어야 넣는다
        n['매출_기준분기까지']+=1
        # 분기가 빠진 자리는 비운 줄로 둔다(석 달씩 이어지지 않으면 그 사이에 [끝날, None, None])
        rows=[]
        for e in ends:
            while rows and dd(rows[-1][0],e)>100:
                y,m=int(rows[-1][0][:4]),int(rows[-1][0][5:7])+3
                if m>12:y,m=y+1,m-12
                nd=date(y+(m==12),1 if m==12 else m+1,1).toordinal()-1
                rows.append([date.fromordinal(nd).isoformat(),None,None]);n['비운 분기']+=1
            rows.append([e,r2(rev[e]) if rev[e] else 0,(r2(op[e]) if e in op else None)])
        rows=rows[-13:]
        if sum(1 for x in rows if x[2] is not None)>=4: n['본업이익도']+=1
        out[o['k']]=rows
    json.dump(out,open(sys.argv[2],'w'),separators=(',',':'))
    print(n)
