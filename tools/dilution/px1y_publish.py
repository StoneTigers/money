"""최근 1년 주가 변화: <저장소>/dilution/co/<CIK>.json 의 px → <저장소>/dilution/px1y.json (공개용, 시작 화면의 "아직 안 빠진 곳" 단추가 읽음)

쓰는 법: python3 -I px1y_publish.py <money 저장소 경로>     (co/의 주가가 바뀔 때마다 다시 돌린다)
- 모양: {"day":"2026-11-27","chg":{"<scores.json의 k>":<1년 변화 %, 정수>}}. day는 자료에서 가장 새 주가 날짜.
- 주가는 SEC 결제 실패(FTD) 자료의 종가이고 병합·분할은 co/를 만들 때 이미 맞춰져 있다(build/co/px.py).
- 넣지 않는 회사(화면에서는 "주가 모름"으로 치고 단추를 눌렀을 때 보이지 않는다):
  마지막 주가가 day보다 30일 넘게 옛것, 1년 전 날짜의 앞뒤 30일 안에 값이 없음,
  그 사이 이웃한 두 값이 3배 넘게 벌어짐(반영 못 한 병합·분할일 수 있음).
"""
import json,os,sys
from datetime import date
repo=sys.argv[1].rstrip('/')
S=json.load(open(repo+'/dilution/scores.json'));c=S['cols']
D=lambda s:date.fromisoformat(s).toordinal()
P={}
for r in S['rows']:
    o=dict(zip(c,r));f=f"{repo}/dilution/co/{o['c']}.json"
    if not os.path.exists(f):continue
    px=json.load(open(f)).get('px')
    if px and len(px)>1:P[o['k']]=px
day=max(px[-1][0] for px in P.values())
out={};skip={'옛 주가':0,'1년 전 값 없음':0,'값이 크게 끊김':0}
for k,px in P.items():
    L=px[-1]
    if D(day)-D(L[0])>30:skip['옛 주가']+=1;continue
    t0=D(L[0])-365;best=None
    for i,(d,v) in enumerate(px):
        g=abs(D(d)-t0)
        if g<=30 and (best is None or g<best[0]):best=(g,i)
    if best is None:skip['1년 전 값 없음']+=1;continue
    w=px[best[1]:]
    if any(not 1/3<w[i][1]/w[i-1][1]<3 for i in range(1,len(w))):skip['값이 크게 끊김']+=1;continue
    out[k]=round((L[1]/w[0][1]-1)*100)
json.dump({'day':day,'chg':dict(sorted(out.items()))},open(repo+'/dilution/px1y.json','w',encoding='utf-8'),ensure_ascii=False,separators=(',',':'))
print(f"주가 있는 회사 {len(P)}곳 중 {len(out)}곳 넣음, 뺀 곳 {skip}, 가장 새 주가 {day}")
