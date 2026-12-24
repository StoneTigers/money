"""증자·워런트·전환사채처럼 주식 수를 늘리는 자금조달 공시인지 원문에서 가려낸다. 인터넷을 쓰지 않는다.

classify()는 2026-12-24 주주 몫 깎기 시험에서 쓴 규칙을 글자까지 그대로 옮긴 것이다(프로젝트 파일 dilution-test/code/cls.py).
직접 읽어 본 34건 중 30건에서 "자금조달이 있었나"가 맞았다. 전환사채와 사모 구분은 덜 정확하다.
고치면 새 공시로 다시 확인해야 한다.
"""
import html
import re
I=re.I
def rx(p):return re.compile(p,I)
WAR0=rx(r'(?<!pre-funded )(?<!prefunded )(?<!placement agent )(?<!underwriter )(?<!representative )\bwarrants? to purchase')
WAR=rx(r'(?:issu|sold|sell|purchas|offer|togeth|accompany)\w*[^.]{0,300}(?<!agent )(?<!agent’s )(?<!underwriter )(?<!representative )\bwarrants?\b')
def classify(form,t):
    """공시 원문 하나 -> 수법 집합"""
    o=set();t=re.sub(r'(?<=\d)\.(?=\d)','·',t);t=re.sub(r'(?i)item(\s*)(\d)·(\d\d)',r'Item\1\2.\3',t)
    if form.startswith('424B'):
        t=re.sub(r'(?i)description of (?:[a-z]+,? ){1,4}(?:and [a-z]+ [a-z]+ )?\d+|selling \w+holders? \d+|\bdescription of (?:the |our )?(?:depositary shares|debt securities|warrants)',' ',t[:14000]);h=t[:9000]
        atm=re.search(r'at[- ]the[- ]market|(?:sales|distribution) agreement[^.]{0,400}(?:from time to time)|from time to time[^.]{0,300}(?:sales|distribution) agreement',h,I)
        eloc=re.search(r'equity line|committed equity|standby equity|(?:common stock )?purchase agreement[^.]{0,200}(?:lincoln park|aspire capital|yorkville|b\. riley principal|tumim|keystone capital|white lion|arena business|chef)|(?:lincoln park|aspire capital|yorkville|tumim|white lion)',h,I)
        debt=re.search(r'% (?:[a-z\-]+ ){0,4}notes? due|senior notes|debentures due|(?<!american )depositary shares,? each|asset[- ]backed|exchange notes',h[:4000],I)
        stock=re.search(r'(?:shares|units)[^.]{0,120}(?:common stock|common shares|ordinary shares|class a|common units)|common stock',h[:5000],I)
        resale=re.search(r'selling (?:stock|share|security|unit)holders?',h[:5000],I) and not re.search(r'we are offering|offered by us|we are selling',h,I)
        if resale or form=='424B7' and not re.search(r'we are offering',h,I):return o
        if eloc:o.add('T4');return o
        if atm:o.add('T3');return o
        if debt:
            if 'convertible' in h[:3000].lower():o.add('T5')
            return o
        if stock and re.search(r'offering price|we are offering|proceeds,? (?:before expenses,? )?to (?:us|the company|[a-z ]{3,30})|underwriter|placement agent',h,I):
            o.add('T1')
            k=re.sub(r'(?i)pre-?\s?funded warrants?( to purchase)?','',h[:6000])
            if re.search(r'accompanying (?:[a-z\-]+ ){0,3}warrants?|warrants? to purchase (?:up to )?(?:an aggregate of )?(?:up to )?[\d,]+|series [a-z\d\-]+ (?:common )?(?:stock )?(?:purchase )?warrants?|(?:one|a|half of one|half of a) (?:[a-z\-]+ ){0,3}warrant to purchase|(?<!agent )(?<!agent’s )common warrants',k,I) and not re.search(r'warrants? to purchase (?:up to )?[\d,]+[^.]{0,120}(?:placement agent|underwriter|representative)',k,I):o.add('T2')
        return o
    i=re.search(r'item\s*3\.02',t,I);
    s=t[:60000]; q=re.split(r'(?i)signatures? pursuant|forward[- ]looking statements',s)[0] if len(s)>3000 else s
    if len(q)<1500:q=s
    # 합병 대가, 직원 보상만인 3.02는 제외
    if re.search(r'trust account|initial business combination|initial public offering',q[:12000],I) and re.search(r'private placement (?:units|warrants|shares)|sponsor|consummated (?:its|the|an) (?:initial public offering|IPO)|concurrent private placement',q[:12000],I):return o
    if re.search(r'(?:reduc\w*|lower(?:ed|ing)?|repric\w*)(?: of| in| to)?(?: the)?(?: \w+){0,3} exercise price|exercise price of (?:[^.]{0,80})?warrants?[^.]{0,120}(?:was|were|is|be|been) (?:reduced|lowered)|inducement (?:letter|offer|agreement|warrant)|warrant (?:inducement|repricing)',q,I) and re.search(r'warrant',q,I):o.add('T7')
    if re.search(r'equity line|committed equity|standby equity|purchase agreement[^.]{0,250}(?:lincoln park|aspire capital|yorkville|tumim|white lion|keystone capital|b\. riley principal)|right,? but not the obligation,? to (?:sell|direct)|sole discretion[^.]{0,80}to (?:sell|direct)[^.]{0,60}(?:shares|common)',q,I):o.add('T4')
    if re.search(r'convertible (?:[a-z]+ ){0,3}(?:promissory )?(?:note|debenture|preferred)|(?:notes?|debentures?|preferred stock)[^.]{0,120}convertible into',q,I) and re.search(r'(?:issu|sold|sell|purchase)\w*[^.]{0,250}convertible|convertible[^.]{0,200}(?:issu|sold|purchase)',q,I):o.add('T5')
    cash=re.search(r'private placement|securities purchase agreement|stock purchase agreement|subscription agreement|gross proceeds|aggregate purchase price|registered direct',q,I)
    sh=re.search(r'(?:shares|units)[^.]{0,100}(?:common stock|common shares|ordinary shares)|common stock',q,I)
    acq=re.search(r'merger agreement|merger consideration|as (?:partial )?consideration for the acquisition|acquisition of all|all of the (?:issued and )?outstanding (?:shares|capital|equity|membership)|asset purchase agreement|share exchange agreement',q,I)
    if cash and sh and not o&{'T4','T5','T7'} and not(acq and not re.search(r'gross proceeds',q,I)):o.add('T6')
    if o&{'T6','T5','T7'} or cash:
        k=re.sub(r'(?i)pre-?funded warrants?','',q)
        if WAR.search(k):o.add('T2')
    return o

NAMES = {"T1": "새 주식을 팔아요(유상증자)", "T2": "주식을 정한 값에 살 권리(워런트)를 줘요", "T3": "시장에서 새 주식을 조금씩 팔 수 있게 했어요",
         "T4": "정해 둔 투자자에게 새 주식을 나눠 팔 수 있게 했어요", "T5": "주식으로 바뀔 수 있는 빚이나 우선주(전환사채 등)를 냈어요",
         "T6": "정해 둔 투자자에게 새 주식을 팔았어요(사모)", "T7": "이미 준 워런트의 조건을 바꿨어요"}


def plain(page):
    """시험 때와 같은 방법으로 공시 HTML에서 글만 남긴다."""
    t = re.sub(r"(?is)<(script|style|ix:header).*?</\1>", " ", page)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))[:400000]


def kinds(form, page):
    return sorted(classify(form, plain(page)))
