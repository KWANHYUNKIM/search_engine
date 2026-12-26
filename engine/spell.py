"""오타 교정: 모든 단어를 두벌식 자판의 키 입력열로 바꿔 비교한다.

검색 -> rjator. 이렇게 하면 두 가지 실수가 하나의 문제가 된다.
  한/영 전환을 잊은 입력   rjator  -> 키 입력열이 '검색'과 같다 (거리 0)
  자모 하나를 틀린 입력    검섹    -> 키 하나만 다르다         (거리 1)
Shift는 무시하므로 ㅅ/ㅆ, ㅐ/ㅒ의 혼동은 거리 0이다.
"""
import math
import re
from bisect import bisect_left

from .text import is_hangul

INITIALS = "r r s e e f a q q t t d w w c z x v g".split()
VOWELS = "k o i o j p u p h hk ho hl y n nj np nl b m ml l".split()
FINALS = [""] + "r r rt s sw sg e f fr fa fq ft fx fv fg a q qt t t d w c z x v g".split()
# NFKC를 거치지 않은 낱자(ㄱ~ㅣ)
LETTERS = dict(zip("ㄱㄲㄳㄴㄵㄶㄷㄸㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅃㅄㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ",
                   "r r rt s sw sg e e f fr fa fq ft fx fv fg a q q qt t t d w w c z x v g".split()))
LETTERS |= dict(zip("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ", VOWELS))

ROWS = ("qwertyuiop", "asdfghjkl", "zxcvbnm")
NEIGHBORS = {a: {b for r2, other in enumerate(ROWS) for x2, b in enumerate(other)
                 if a != b and abs(r - r2) <= 1 and abs(x + r / 2 - x2 - r2 / 2) <= 1}
             for r, row in enumerate(ROWS) for x, a in enumerate(row)}

MIN_DF = 2        # 한 문서에만 나온 단어는 그 자체가 오타일 수 있어 정답 후보로 쓰지 않는다.
AUTO_LENGTH = 8   # 키 입력열이 이보다 짧은 단어의 오타는 자동으로 바꾸지 않는다.
EDIT_COST = 4.0   # 편집 1회는 단어가 e^4(약 55)배 드문 것만큼 불리하다.


def keys(word):
    """단어 -> 소문자 키 입력열"""
    out = []
    for c in word:
        code = ord(c) - 0xAC00
        if 0 <= code < 11172:
            out += INITIALS[code // 588], VOWELS[code % 588 // 28], FINALS[code % 28]
        else:
            out.append(LETTERS.get(c, c.lower()))
    return "".join(out)


def max_edits(length):
    """짧은 단어는 키 하나만 바꿔도 다른 단어가 되므로 자판 전환만 확인한다.

    2회까지 허용하면 멀쩡한 단어를 잘못 고치는 일이 크게 늘어 1회로 제한한다.
    """
    return 0 if length < 5 else 1


class SpellChecker:
    def __init__(self, frequencies):
        """frequencies: {단어: 문서 수}"""
        self.best = {}  # 키 입력열 -> (문서 수, 단어). 같은 입력열이면 흔한 단어가 대표다.
        for word, df in frequencies.items():
            if df >= MIN_DF and len(word) > 1:
                k = keys(word)
                self.best[k] = max(self.best.get(k, (0, "")), (df, word))
        self.sorted = sorted(self.best)

    def correct(self, word, exclude=()):
        """가장 그럴듯한 단어, 없으면 None. exclude는 평가용으로 후보에서 뺄 입력열."""
        typed = keys(word)
        if typed in self.best and typed not in exclude and self.best[typed][1] != word:
            return self.best[typed][1]
        found = [(cost * EDIT_COST - math.log(self.best[k][0]), self.best[k][1])
                 for k, cost in self._within(typed, max_edits(len(typed)))
                 # 언어를 넘나드는 교정은 입력열이 완전히 같을 때만 한다(위에서 처리).
                 if k not in exclude and self.best[k][1] != word
                 and is_hangul(self.best[k][1]) == is_hangul(word)]
        return min(found)[1] if found else None

    def _within(self, typed, limit):
        """편집 거리가 limit 이하인 입력열을 모두 찾는다.

        정렬된 목록에서는 앞부분이 같은 단어가 이웃하므로, 앞 단어에서 계산한 행을 재사용한다.
        한 행의 최솟값이 이미 limit을 넘으면 그 접두어로 시작하는 단어를 통째로 건너뛴다.
        즉 정렬된 목록을 트라이처럼 쓴다.
        """
        if limit == 0:
            if typed in self.best:
                yield typed, 0
            return
        rows, prefix, i, n = [list(range(len(typed) + 1))], "", 0, len(self.sorted)
        while i < n:
            word = self.sorted[i]
            same = 0
            while same < min(len(prefix), len(word)) and prefix[same] == word[same]:
                same += 1
            del rows[same + 1:]
            for depth in range(same, len(word)):
                rows.append(self._row(rows, word, depth, typed))
                if min(rows[-1]) > limit:
                    prefix = word[:depth + 1]
                    # 이 접두어로 시작하는 마지막 단어 다음으로 건너뛴다.
                    i = bisect_left(self.sorted, prefix + "\U0010ffff", i)
                    break
            else:
                if rows[-1][-1] <= limit:
                    yield word, rows[-1][-1]
                prefix = word
                i += 1

    @staticmethod
    def _row(rows, word, depth, typed):
        c, above, row = word[depth], rows[depth], [depth + 1]
        for j, t in enumerate(typed, 1):
            if c == t:
                change = 0
            else:  # 옆 키를 잘못 누른 것은 조금 더 흔한 실수로 본다.
                change = 0.8 if t in NEIGHBORS.get(c, ()) else 1
            cost = min(above[j] + 1, row[j - 1] + 1, above[j - 1] + change)
            if j > 1 and depth and c == typed[j - 2] and word[depth - 1] == t:
                cost = min(cost, rows[depth - 1][j - 2] + 1)  # 두 키의 순서가 바뀜
            row.append(cost)
        return row

    def same_keys(self, a, b):
        """자판 전환이나 Shift만 다른가. 이 경우는 오타라고 확신할 수 있다."""
        return keys(a) == keys(b)

    def safe_to_replace(self, word, better):
        """묻지 않고 바꿔도 될 만한가.

        '계획'과 '기획'처럼 짧은 한국어 단어는 키 하나 차이로 뜻이 달라지는 일이 흔해서,
        짧은 단어의 교정은 제안만 한다.
        """
        return self.same_keys(word, better) or len(keys(word)) >= AUTO_LENGTH

    def fix_layout(self, raw):
        """'해ㅐ힏'처럼 낱자가 섞인 입력이 실은 영어 단어의 키 입력열이면 바꾼다."""
        def replace(m):
            k = keys(m.group())
            return k if k in self.best and self.best[k][1] == k else m.group()
        return re.sub(r"[가-힣ㄱ-ㅣ]*[ㄱ-ㅣ][가-힣ㄱ-ㅣ]*", replace, raw)
