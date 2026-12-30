"""새 보고서가 반영된 회사의 분기 매출·본업 이익(dilution/fin)을 data.sec.gov에서 다시 받아 고친다. 화면에 fin 폴더가 생긴 뒤부터 돈다.
대상: 화면의 기준 분기(scores.json의 e)까지 실적이 없는 회사. 쓰는 법: python3 tools/dilution/fin_update.py <저장소 폴더> <일할 폴더>"""
import json,os,sys,shutil,subprocess
from datetime import date
H=os.path.dirname(os.path.abspath(__file__));repo=os.path.abspath(sys.argv[1]);work=os.path.abspath(sys.argv[2])+'/fin'
F=repo+'/dilution/fin'
if not os.path.isdir(F): print('fin 폴더 없음');sys.exit(0)
S=json.load(open(repo+'/dilution/scores.json'));c=S['cols']
dd=lambda a,b:abs((date.fromisoformat(b)-date.fromisoformat(a)).days)
def stale(o):
    p=f"{F}/{o['c']}.json";rv=json.load(open(p)).get('rv') if os.path.exists(p) else None
    # 실적이 있던 회사 가운데 기준 분기가 새로워졌고, 그 보고서가 최근 3주 안에 나온 곳
    return dd(o['f'],date.today().isoformat())<=21 and (not rv or dd(rv[-1][0],o['e'])>10)
rows=[r for r in S['rows'] if stale(dict(zip(c,r)))]
if not rows: print('새로 고칠 실적 없음');sys.exit(0)
if len(rows)>1200: sys.exit(f'대상이 {len(rows)}곳')
shutil.rmtree(work,ignore_errors=True);os.makedirs(work+'/raw')
for f in('fetch_fin.py','build_fin.py'): shutil.copy(f'{H}/{f}',work)
json.dump({'cols':c,'rows':rows},open(work+'/scores.json','w'))
subprocess.run([sys.executable,work+'/fetch_fin.py',work+'/scores.json'],check=True)
subprocess.run([sys.executable,work+'/build_fin.py',work+'/scores.json',work+'/fin.json'],check=True)
new=json.load(open(work+'/fin.json'));n=0;k=c.index('k');ci=c.index('c')
for r in rows:
    rv=new.get(r[k])
    if not rv or rv[-1][1] is None: continue
    p=f'{F}/{r[ci]}.json';o=json.load(open(p)) if os.path.exists(p) else {}
    if o.get('rv')!=rv: o['rv']=rv;json.dump(o,open(p,'w'),ensure_ascii=False,separators=(',',':'));n+=1
print('분기 실적 고친 회사',n,'/',len(rows))
