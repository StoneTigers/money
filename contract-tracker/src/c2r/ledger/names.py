"""회사·기관 이름 비교. 'Space Development Agency (SDA)'와 'SDA'를 같은 곳으로 본다."""
import difflib
import re

SUFFIX = {"inc", "corp", "corporation", "co", "company", "llc", "ltd", "limited", "plc", "lp", "sa", "ag", "nv", "gmbh", "the", "holdings"}
UNKNOWN = re.compile(r"\b(undisclosed|unnamed|confidential|not (named|disclosed)|a customer)\b", re.I)


def normalize_name(name):
    if not name or UNKNOWN.search(name):
        return None
    s = re.sub(r"\bu\.\s*s\.(\s*a\.)?", "us", name.lower())
    s = re.sub(r"\([^)]*\)", " ", s).replace("&", " and ")
    words = [w for w in re.findall(r"[a-z0-9가-힣]+", s) if w not in SUFFIX]
    return " ".join(words) or None


def _acronyms(name):
    found = set(re.findall(r"\(\W*([A-Z][A-Z0-9]{1,7})\W*\)", name))
    words = [w for w in re.findall(r"[A-Za-z]+", re.sub(r"\([^)]*\)", " ", name)) if w.lower() not in SUFFIX | {"of", "and", "for"}]
    if len(words) >= 3:
        found.add("".join(w[0] for w in words).upper())
    if re.fullmatch(r"[A-Z][A-Z0-9]{1,7}", name.strip()):
        found.add(name.strip())
    return found


def similarity(a, b):
    """0~1. 어느 한쪽 이름을 모르면 None."""
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return None
    if na == nb or _acronyms(a) & _acronyms(b):
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    if (ta <= tb or tb <= ta) and max(map(len, ta & tb), default=0) >= 4:
        return 0.9
    return difflib.SequenceMatcher(None, na, nb).ratio()
