"""텍스트 분석: 문자열을 색인 가능한 term으로 바꾼다.

한국어는 '엔진이', '엔진을'처럼 조사가 붙어서 공백 분리만으로는 검색이 안 된다.
형태소 사전 없이 아래 세 종류의 term을 같은 위치(position)에 겹쳐 색인한다.

  표면형  검색엔진을
  어간형  검색엔진        (조사 제거)
  바이그램 ~검색 ~색엔 ~엔진 (복합어 안의 부분 단어 매칭)
"""
import re
import unicodedata

WORD = re.compile(r"[가-힣]+|[a-z0-9]+(?:\.[0-9]+)+|[a-z0-9]+[+#]*")

JOSA = sorted(
    """은 는 이 가 을 를 의 에 와 과 도 로 만 에서 에게 으로 부터 까지 처럼 보다 이나 이란 란
    에는 에도 에서는 에서도 으로는 으로도 로는 로도 으로서 로서 으로써 로써 이라 라는 이라는
    이라고 라고 이며 이다 입니다 들은 들이 들을 들의 에게서 마다 조차 밖에""".split(),
    key=len, reverse=True)
JOSA_SET = set(JOSA)


def is_hangul(word):
    return "가" <= word[0] <= "힣" or "ㄱ" <= word[0] <= "ㅣ"


def normalize(text):
    return unicodedata.normalize("NFKC", text).lower()


def stem(word):
    """조사 또는 영어 어미를 하나 제거한다. 바뀐 게 없으면 원래 단어."""
    if is_hangul(word):
        for josa in JOSA:
            if len(word) > len(josa) and word.endswith(josa):
                return word[:-len(josa)]
        return word
    if word.isalpha() and len(word) > 4:
        if word.endswith("ies"):
            return word[:-3] + "y"
        for suffix in ("ing", "ed"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                return word[:-len(suffix)]
        if word.endswith("s") and not word.endswith(("ss", "us", "is")):
            return word[:-1]
    return word


def words(text):
    """단어와 원문 위치 (word, start, end)를 순서대로 낸다. 입력은 normalize된 문자열."""
    prev_end, prev_latin = -1, False
    for m in WORD.finditer(text):
        word = m.group()
        # 'GPU를'의 '를'처럼 영문/숫자에 붙은 조사는 단어로 세지 않는다.
        if prev_latin and m.start() == prev_end and word in JOSA_SET:
            prev_latin = False
            continue
        prev_end, prev_latin = m.end(), not is_hangul(word)
        yield word, m.start(), m.end()


def bigrams(word):
    return ["~" + word[i:i + 2] for i in range(len(word) - 1)]


def index_terms(word):
    """한 단어가 같은 position에 남기는 모든 term."""
    terms = {word, stem(word)}
    if is_hangul(word) and len(word) >= 3:
        terms.update(bigrams(word))
    return terms
