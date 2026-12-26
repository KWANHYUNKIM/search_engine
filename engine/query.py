"""질의 이해: 사용자가 친 문자열을 구조화된 Query로 바꾼다."""
import re
from dataclasses import dataclass, field

from .text import bigrams, is_hangul, normalize, stem, words

PART = re.compile(r'(-?)"([^"]+)"|(\S+)')
# 최신 정보를 원하는 질의에만 최신성을 반영한다 (구글의 'query deserves freshness').
FRESH = re.compile(r"최신|최근|오늘|속보|뉴스|이번\s?주|latest|news|today|20[2-9]\d년?")


@dataclass
class Query:
    raw: str
    words: list = field(default_factory=list)     # 순서를 지킨 고유 단어
    phrases: list = field(default_factory=list)   # 반드시 이어서 나와야 하는 단어열
    excluded: list = field(default_factory=list)  # 나오면 안 되는 단어열
    site: str = ""
    collection: str = ""
    wants_fresh: bool = False


def parse(raw):
    text = normalize(raw)
    q = Query(raw=raw)
    # 'in:news'의 news처럼 검색 조건에 든 글자는 의도로 보지 않는다.
    q.wants_fresh = bool(FRESH.search(re.sub(r"\b(?:in|site):\S+", "", text)))
    for m in PART.finditer(text):
        minus, quoted, plain = m.groups()
        if quoted:
            target = q.excluded if minus else q.phrases
        elif plain.startswith("site:"):
            q.site = plain[5:]
            continue
        elif plain.startswith("in:"):
            q.collection = plain[3:]
            continue
        elif plain.startswith("-") and len(plain) > 1:
            target, quoted = q.excluded, plain[1:]
        else:
            target, quoted = None, plain
        found = [w for w, _, _ in words(quoted)]
        if target is not None and found:
            target.append(found)
        if target is not q.excluded:
            q.words.extend(w for w in found if w not in q.words)
    return q


def variants(word):
    """질의 단어를 대신할 수 있는 term과 가중치. 정확할수록 가중치가 높다."""
    result = {word: 1.0}
    s = stem(word)
    if s != word:
        # 한 글자 어간은 '나이 -> 나'처럼 틀린 분리일 가능성이 크다.
        result[s] = 0.8 if len(s) > 1 else 0.3
    return result


def splits(word):
    """붙여 쓴 질의를 띄어 쓴 문서와 맞추기 위한 분할: 검색엔진 -> (검색, 엔진)

    '검색결과'의 '과'처럼 조사가 아닌데 잘리는 경우가 있어 표면형도 함께 나눈다.
    """
    if not is_hangul(word):
        return []
    return sorted({(w[:i], w[i:]) for w in (word, stem(word)) for i in range(2, len(w) - 1)})


def compound_grams(word):
    """복합어 안에 든 부분 단어('엔진' in '검색엔진')를 찾기 위한 바이그램."""
    s = stem(word)
    base = s if len(s) > 1 else word
    return bigrams(base) if is_hangul(base) and len(base) >= 2 else []
