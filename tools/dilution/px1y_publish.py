"""최근 1년 주가 변화: <저장소>/dilution/co/<CIK>.json 의 px → <저장소>/dilution/px1y.json (공개용, 시작 화면의 "아직 안 빠진 곳" 단추가 읽음)

쓰는 법: python3 -I px1y_publish.py <money 저장소 경로>     (co/의 주가가 바뀔 때마다 다시 돌린다)
- 모양: {"day":"2026-11-27","chg":{"<scores.json의 k>":<1년 변화 %, 정수>},"hi":{k:<최근 1년 가장 높았던 값 대비 %>},"st":{k:<자료의 첫 값(길게는 3년 전) 대비 %>}}.
  day는 자료에서 가장 새 주가 날짜. 주가는 값이 있는 날만 있으므로 "가장 높았던 값"은 아는 날 가운데 가장 높은 값이다.
- 화면의 기준(home.html의 isStill): 1년 전보다 내리지 않음, 첫 값보다 내리지 않음, 1년 최고의 절반 이상. 셋 다 알아야 보인다.
  (2026-12-30 사용자: 1년 전 하루와만 견주니 3년 내내 내려온 ATER가 끼었다. 그림에서 보이는 흐름과 맞아야 한다.)
- 주가는 SEC 결제 실패(FTD) 자료의 종가이고 병합·분할은 co/를 만들 때 이미 맞춰져 있다(build/co/px.py).
- 넣지 않는 회사(화면에서는 "주가 모름"으로 치고 단추를 눌렀을 때 보이지 않는다):
  마지막 주가가 day보다 30일 넘게 옛것, 1년 전 날짜의 앞뒤 30일 안에 값이 없음,
  그 사이 이웃한 두 값이 3배 넘게 벌어짐(반영 못 한 병합·분할일 수 있음).
  1년보다 앞쪽에서 그렇게 벌어진 회사는 chg·hi만 넣고 st는 넣지 않는다(화면에서는 "모름"으로 쳐 단추에 안 보인다).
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
    J=json.load(open(f));px=J.get('px')
    # 값이 1년에 60일 미만으로 드물거나 주식 수 기록이 없어 병합을 맞춰 볼 수 없는 회사는 목록의 "아직 안 빠진 곳" 판정에 쓰지 않는다(회사 화면에만 그림)
    if px and len(px)>1 and J.get('sh') and sum(D(px[-1][0])-D(d)<=365 for d,_ in px)>=60:P[o['k']]=px
day=max(px[-1][0] for px in P.values())
out={};hi={};st={};skip={'옛 주가':0,'1년 전 값 없음':0,'값이 크게 끊김':0}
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
    hi[k]=round((L[1]/max(v for d,v in w)-1)*100)
    if all(1/3<px[i][1]/px[i-1][1]<3 for i in range(1,len(px))):st[k]=round((L[1]/px[0][1]-1)*100)
json.dump({'day':day,'chg':dict(sorted(out.items())),'hi':dict(sorted(hi.items())),'st':dict(sorted(st.items()))},open(repo+'/dilution/px1y.json','w',encoding='utf-8'),ensure_ascii=False,separators=(',',':'))
print(f"주가 있는 회사 {len(P)}곳 중 {len(out)}곳 넣음(첫 값 대비까지 아는 곳 {len(st)}), 뺀 곳 {skip}, 가장 새 주가 {day}")
