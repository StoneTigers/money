"""매일 도는 갱신. 최근 서류를 낸 회사만 data.sec.gov에서 다시 받아 회사별 그림·발행 소식(dilution/co)을 고친다.
가진 돈·영업 돈 그림은 dilution/scores.json의 보고서 날짜까지만 쓰므로, 아래 숫자와 어긋나지 않는다.
쓰는 법: python3 tools/dilution/update.py <저장소 폴더> <일할 폴더>. 이상하면 0이 아닌 값으로 끝나고 아무것도 올리지 않는다."""
import json,sys,os,subprocess,gzip,time,threading,urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date,timedelta
H=os.path.dirname(os.path.abspath(__file__));repo=os.path.abspath(sys.argv[1]);work=os.path.abspath(sys.argv[2])
os.makedirs(work+'/raw',exist_ok=True);os.makedirs(work+'/out',exist_ok=True)
scores=repo+'/dilution/scores.json';D=json.load(open(scores));c=D['cols'];rows=[dict(zip(c,r)) for r in D['rows']]
def stop(why): print('멈춤:',why);sys.exit(1)
since=(date.today()-timedelta(days=8)).isoformat()
L=threading.Lock();last=[0]
def recent(o):
    u=f"https://data.sec.gov/submissions/CIK{o['c']:010d}.json"
    for n in range(4):
        with L:
            w=last[0]+0.15-time.time()
            if w>0: time.sleep(w)
            last[0]=time.time()
        try:
            r=urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'dilution-research','Accept-Encoding':'gzip'}),timeout=60)
            b=r.read();s=json.loads(gzip.decompress(b) if r.headers.get('Content-Encoding')=='gzip' else b)['filings']['recent']
            return o['k'],any(d>=since and f in('10-Q','10-K','424B5','424B4','S-1','S-3','S-3ASR','8-K') and (f!='8-K' or {'3.01','3.02'}&set(it.split(','))) for d,f,it in zip(s['filingDate'],s['form'],s['items']))
        except urllib.error.HTTPError as e:
            if e.code==404: return o['k'],False
        except Exception: pass
        time.sleep(3*(n+1))
    return o['k'],None
if len(rows)<2000: stop(f'회사가 {len(rows)}곳뿐')
with ThreadPoolExecutor(8) as p: R=list(p.map(recent,rows))
failed=[k for k,v in R if v is None]
if len(failed)>0.02*len(rows): stop(f'SEC에서 못 받은 곳 {len(failed)}곳')
fresh={k for k,v in R if v}
for o in rows:                                  # 점수 날짜가 바뀌었는데 그림이 옛 분기인 곳
    p=f"{repo}/dilution/co/{o['c']}.json"
    if os.path.exists(p):
        q=json.load(open(p)).get('q')
        if q and q[-1][0]<o['e']: fresh.add(o['k'])
ks=sorted(fresh)
if not ks: print('바뀐 회사 없음');sys.exit(0)
if len(ks)>900: stop(f'하루에 바뀐 회사가 {len(ks)}곳')
cik={o['k']:o['c'] for o in rows}
def run(*a): subprocess.run([sys.executable,*a],check=True,cwd=work)
run(H+'/fetch.py',scores,*ks)
got=[k for k in ks if os.path.exists(f'{work}/raw/{cik[k]}.json')]
if len(got)<0.98*len(ks): stop(f'{len(ks)-len(got)}곳의 자료를 못 받음')
run(H+'/build.py',scores,'--only',','.join(got))
todo={};lost=[]
for k in got:
    op=f'{repo}/dilution/co/{cik[k]}.json';np_=f'{work}/out/{cik[k]}.json'
    old=json.load(open(op)) if os.path.exists(op) else {}
    new=json.load(open(np_)) if os.path.exists(np_) else {}
    # 주가는 여기서 다시 만들지 않으므로 옮긴다. 병합·분할이 새로 생긴 회사는 뺀다.
    sp=lambda d:sorted(e[2] for e in d.get('ev',[]) if e[1]=='split')
    if 'px' in old and sp(old)==sp(new): new['px']=old['px']
    if any(x in old and x not in new for x in('q','sh')): lost.append(k)
    if new and new!=old: todo[op]=new
if len(lost)>max(10,0.05*len(got)): stop(f'그림이 사라지는 곳 {len(lost)}곳')
for p,v in todo.items(): json.dump(v,open(p,'w'),ensure_ascii=False,separators=(',',':'))
print('다시 받은 곳',len(got),'고친 파일',len(todo),'그림 빠진 곳',len(lost),lost[:10])
