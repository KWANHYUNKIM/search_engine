"""검색: 후보 추출 -> 1차 랭킹(BM25F) -> 2차 랭킹(신호 결합) -> 다양성 -> 스니펫."""
import math
import re
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timezone

from .semantic import dot, nearest, unit
from . import blend
from .feedback import query_key
from .query import compound_grams, parse, splits, variants
from .spell import SpellChecker
from .text import is_hangul, normalize, stem, words

DEFAULT_WEIGHTS = {
    "field": (3.0, 2.0, 1.0),   # 제목, 앵커, 본문
    "b": (0.4, 0.3, 0.75),      # 필드별 길이 정규화
    "k1": 1.2,
    "spaced": 0.9,              # '검색엔진' 질의가 '검색 엔진'과 맞을 때의 가중치
    "compound": 0.4,            # 복합어 부분 매칭의 가중치
    "min_match": 0.5,           # 질의 정보량(IDF 합) 중 문서가 가져야 하는 비율
    "title_exact": 3.0, "proximity": 2.0, "pagerank": 0.6, "source": 0.8, "freshness": 3.0,
    "semantic": 1.0,            # 의미 유사도(0~1)에 곱하는 가중치
    "radius": 0.6,              # 질의와의 코사인 거리가 이 안인 문서만 의미 후보로 쓴다
    "clicks": 2.0,              # 이 질의에서 기대보다 많이 눌린 문서 (-1~1)
    "source_clicks": 0.5,       # 모든 질의에서 기대보다 많이 눌린 출처 (-1~1)
    "nprobe": 6,                # 질의와 가까운 군집 몇 개를 읽을지
}
RERANK = 200          # 1차 랭킹 상위 몇 개를 정밀 평가할지
MAX_PER_SOURCE = 2    # 상위 결과에서 한 출처가 차지할 수 있는 자리
FRESH_HALF_LIFE = 30  # 일


class SearchEngine:
    def __init__(self, index, store_factory=None, weights=None, feedback=None):
        """store_factory: 스니펫용 원문을 읽을 Store를 여는 함수(스레드마다 새로 연다).
        feedback: 클릭 통계(feedback.Stats)를 돌려주는 함수."""
        self.index, self.store_factory, self.feedback = index, store_factory, feedback
        self.w = DEFAULT_WEIGHTS | (weights or {})
        n = len(index.docs)
        self.source_docs = Counter(d["source"] for d in index.docs)
        # PageRank는 분포가 치우쳐 있어 '평균의 몇 배인가'에 로그를 취해 쓴다.
        self.authority = [math.log2(1 + d["pagerank"] * n) for d in index.docs]
        self.centers = index.centers()
        self.spell = SpellChecker({t: entry[2] for t, entry in index.lexicon.items()
                                   if t[0] != "~" and ":" not in t})
        self.titles = sorted((normalize(d["title"]), i) for i, d in enumerate(index.docs))

    # ---------- 후보 추출 ----------
    def _match(self, word):
        """{doc: {field: {위치: 매칭 가중치}}}. 한 위치에서는 가장 정확한 매칭만 센다."""
        hits = {}

        def add(doc, f, pos, weight):
            if not self.w["field"][f]:  # 가중치 0인 필드는 후보 추출에서도 뺀다.
                return
            slot = hits.setdefault(doc, {}).setdefault(f, {})
            if weight > slot.get(pos, 0):
                slot[pos] = weight

        for term, weight in variants(word).items():
            for doc, fields in self.index.postings(term).items():
                for f, positions in fields.items():
                    for pos in positions:
                        add(doc, f, pos, weight)

        if self.w["spaced"]:
            for left, right in splits(word):
                if not (self.index.df(left) and self.index.df(right)):
                    continue
                rights = self.index.postings(right)
                for doc, fields in self.index.postings(left).items():
                    for f, positions in fields.items():
                        after = set(rights.get(doc, {}).get(f, ()))
                        for pos in positions:
                            if pos + 1 in after:
                                add(doc, f, pos, self.w["spaced"])

        grams = compound_grams(word)
        if grams and self.w["compound"]:
            lists = sorted((self.index.postings(g) for g in set(grams)), key=len)
            for doc in lists[0]:
                if not all(doc in p for p in lists[1:]):
                    continue
                for f, positions in lists[0][doc].items():
                    same = set(positions).intersection(*(p[doc].get(f, ()) for p in lists[1:]))
                    for pos in same:
                        add(doc, f, pos, self.w["compound"])
        return hits

    @staticmethod
    def _has_phrase(matches, doc, phrase):
        for f in range(3):
            slots = [matches[w].get(doc, {}).get(f, {}) for w in phrase]
            if any(all(start + i in s for i, s in enumerate(slots)) for start in slots[0]):
                return True
        return False

    def _allowed(self, q, matches, doc):
        d = self.index.docs[doc]
        if q.site:
            host = d["url"].split("/")[2]
            if host != q.site and not host.endswith("." + q.site):
                return False
        if q.collection and d["collection"] != q.collection:
            return False
        return (all(self._has_phrase(matches, doc, p) for p in q.phrases)
                and not any(self._has_phrase(matches, doc, p) for p in q.excluded))

    def _semantic(self, q, idf):
        """{doc: 코사인 유사도}. 메타의 (nn :radius r :nprobe n)에 해당한다."""
        if not self.w["semantic"] or not self.centers:
            return {}
        total = [0.0] * self.index.stats["dims"]
        for word in idf:
            for term, weight in variants(word).items():
                if v := self.index.term_vector(term):
                    total = [t + idf[word] * weight * x for t, x in zip(total, v)]
        vector = unit(total)
        if not vector:
            return {}
        found = {}
        for c in nearest(self.centers, vector, self.w["nprobe"]):
            for doc in self.index.postings(f"nn:{c}"):
                similarity = dot(vector, self.index.doc_vector(doc))
                if similarity >= 1 - self.w["radius"]:
                    found[doc] = similarity
        return found

    # ---------- 1차 랭킹 ----------
    def _bm25f(self, fields, lengths):
        """여러 필드의 등장 횟수를 먼저 합친 뒤 한 번만 포화시킨다(BM25F)."""
        tf = 0.0
        for f, positions in fields.items():
            avg = self.index.stats["avg_len"][f] or 1
            norm = 1 - self.w["b"][f] + self.w["b"][f] * lengths[f] / avg
            tf += self.w["field"][f] * sum(positions.values()) / norm
        return tf * (self.w["k1"] + 1) / (tf + self.w["k1"]) if tf else 0.0

    def rank(self, q):
        """(doc, 점수, 신호별 점수) 목록과, 색인에 아예 없는 질의 단어 목록."""
        needed = set(q.words).union(*q.excluded) if q.excluded else set(q.words)
        matches = {w: self._match(w) for w in needed}
        n = len(self.index.docs)
        idf = {w: math.log(1 + (n - len(matches[w]) + 0.5) / (len(matches[w]) + 0.5))
               for w in q.words if matches[w]}
        missing = [w for w in q.words if w not in idf]
        required = self.w["min_match"] * sum(idf.values())

        similar = self._semantic(q, idf)
        candidates = []
        for doc in set(similar).union(*(matches[w] for w in idf)):
            present = [w for w in idf if doc in matches[w]]
            enough = present and sum(idf[w] for w in present) >= required
            if not (enough or doc in similar) or not self._allowed(q, matches, doc):
                continue
            lengths = self.index.docs[doc]["len"]
            score = sum(idf[w] * self._bm25f(matches[w][doc], lengths) for w in present)
            candidates.append((score + self.w["semantic"] * similar.get(doc, 0), doc))
        candidates.sort(key=lambda c: (-c[0], c[1]))

        # ---------- 2차 랭킹 ----------
        in_source = Counter(self.index.docs[doc]["source"] for _, doc in candidates)
        clicks, key = self.feedback and self.feedback(), query_key(q.raw)
        ranked = []
        for score, doc in candidates[:RERANK]:
            meaning = self.w["semantic"] * similar.get(doc, 0)
            signals = {"bm25": score - meaning, "semantic": meaning,
                       **self._signals(q, matches, doc, in_source)}
            if clicks:
                d = self.index.docs[doc]
                signals["clicks"] = self.w["clicks"] * clicks.query_lift(key, d["url"])
                signals["source_clicks"] = (self.w["source_clicks"]
                                            * clicks.source_lift(d["source"]))
            ranked.append((doc, sum(signals.values()), signals))
        ranked.sort(key=lambda r: (-r[1], r[0]))
        ranked += [(doc, score, {"first_stage": score}) for score, doc in candidates[RERANK:]]
        return ranked, missing

    def _signals(self, q, matches, doc, in_source):
        d, w = self.index.docs[doc], self.w
        # 띄어쓰기 차이를 무시하려고 붙여서 비교한다. 제목이 질의보다 길수록 점수가 준다.
        title = "".join(stem(t) for t, _, _ in words(normalize(d["title"])))
        wanted = "".join(stem(t) for t in q.words)
        coverage = len(wanted) / len(title) if wanted and title.startswith(wanted) else 0
        signals = {
            "title_exact": w["title_exact"] * coverage,
            "proximity": w["proximity"] * self._proximity(q, matches, doc),
            "pagerank": w["pagerank"] * self.authority[doc],
            "source": w["source"] * self._source_trust(d["source"], in_source),
        }
        if q.wants_fresh:
            signals["freshness"] = w["freshness"] * freshness(d["published"])
        return signals

    @staticmethod
    def _proximity(q, matches, doc):
        """질의 단어가 모두 모인 가장 짧은 구간이 짧을수록 1에 가깝다."""
        if len(q.words) < 2:
            return 0.0
        best = 0.0
        for f in (0, 2):
            events = sorted((pos, i) for i, word in enumerate(q.words)
                            for pos in matches[word].get(doc, {}).get(f, ()))
            present = len({i for _, i in events})
            if present < 2:
                continue
            counts, left = Counter(), 0
            for pos, i in events:
                counts[i] += 1
                while len(counts) == present:
                    first, j = events[left]
                    share = present / len(q.words)
                    best = max(best, share * present / max(present, pos - first + 1))
                    counts[j] -= 1
                    if not counts[j]:
                        del counts[j]
                    left += 1
        return best

    def _source_trust(self, source, in_source):
        """이 주제를 '꾸준히' 다룬 출처인가. C-Rank의 공개된 취지를 단순화한 자체 공식이다.

        주제 집중도(출처의 글 중 이 주제의 비율) x 활동량(이 주제로 쓴 글의 수)
        """
        n = in_source[source]
        focus = n / (self.source_docs[source] + 5)
        return focus * min(1.0, math.log1p(n) / math.log1p(20))

    # ---------- 결과 조립 ----------
    def _correct(self, raw, missing):
        """(고친 질의, 자판 실수로 확신하는가, 자동으로 바꿔도 되는가). 못 고치면 질의는 None.

        색인에 전혀 없는 단어만 고친다.
        """
        fixed, certain, safe = normalize(raw), True, True
        for word in missing:
            better = self.spell.correct(word) or self.spell.correct(stem(word))
            if better:
                certain &= self.spell.same_keys(word, better)
                safe &= self.spell.safe_to_replace(word, better)
                fixed = re.sub(rf"(?<![가-힣a-z0-9]){re.escape(word)}(?![가-힣a-z0-9])",
                               lambda _: better, fixed)
        return (fixed if fixed != normalize(raw) else None), certain, safe

    def search(self, raw, limit=10, offset=0, exact=False, blocks=False):
        """exact=True면 오타 교정을 하지 않는다. blocks=True면 영역별로 묶은 통합검색을 한다."""
        used, suggestion = raw if exact else self.spell.fix_layout(raw), None
        q = parse(used)
        ranked, missing = self.rank(q)
        if missing and not exact:
            fixed, certain, safe = self._correct(used, missing)
            if fixed:
                fixed_q = parse(fixed)
                fixed_ranked, fixed_missing = self.rank(fixed_q)
                # 확신이 없거나 다른 단어로 찾은 결과가 이미 있으면 바꾸지 않고 제안만 한다.
                if fixed_ranked and (certain or safe and not ranked):
                    used, q, ranked, missing = fixed, fixed_q, fixed_ranked, fixed_missing
                elif fixed_ranked:
                    suggestion = fixed
        ordered, layout = self._diversify(ranked), []
        if blocks:
            clicks = self.feedback and self.feedback()
            layout = blend.arrange(ranked, lambda doc: self.index.docs[doc]["collection"], q.raw,
                                   clicks.collection_lift if clicks else lambda _: 0.0)
            ordered = [r for b in layout for r in self._diversify(b["items"])]
            offset, limit = 0, len(ordered)
        store = self.store_factory() if self.store_factory else None
        try:
            results = [self._result(q, r, store) for r in ordered[offset:offset + limit]]
        finally:
            if store:
                store.close()
        return {"query": raw, "corrected": used if used != raw else None,
                "suggestion": suggestion, "words": q.words, "missing": missing, "total": len(ranked),
                "wants_fresh": q.wants_fresh, "results": results,
                "blocks": [{"collection": b["collection"], "score": b["score"],
                            "shown": len(b["items"]), "total": b["total"]} for b in layout],
                "collections": dict(Counter(self.index.docs[r[0]]["collection"]
                                            for r in ranked).most_common())}

    def _diversify(self, ranked):
        """한 출처가 상위를 독점하지 않게, 초과분은 상위 묶음 뒤로 미룬다."""
        top, deferred, seen = [], [], Counter()
        for r in ranked[:RERANK]:
            source = self.index.docs[r[0]]["source"]
            seen[source] += 1
            (top if seen[source] <= MAX_PER_SOURCE else deferred).append(r)
        return top + deferred + ranked[RERANK:]

    def _result(self, q, ranked, store):
        doc, score, signals = ranked
        d = self.index.docs[doc]
        row = store and store.db.execute(
            "SELECT body FROM pages WHERE url=?", (d["url"],)).fetchone()
        return {"url": d["url"], "title": d["title"], "collection": d["collection"],
                "source": d["source"], "published": d["published"], "score": round(score, 3),
                "signals": {k: round(v, 3) for k, v in signals.items() if v},
                "snippet": snippet(row["body"], q.words) if row else []}

    def suggest(self, prefix, limit=8):
        """제목 자동완성: 접두어로 찾아 PageRank 순으로 보여 준다."""
        prefix = normalize(prefix).strip()
        if not prefix:
            return []
        found, i = [], bisect_left(self.titles, (prefix,))
        while i < len(self.titles) and self.titles[i][0].startswith(prefix):
            found.append(self.titles[i][1])
            i += 1
        found.sort(key=lambda doc: -self.authority[doc])
        return [self.index.docs[doc]["title"] for doc in found[:limit]]


def freshness(published, now=None):
    try:
        date = datetime.fromisoformat(published)
    except ValueError:
        return 0.0  # 날짜를 모르면 가점을 주지 않는다.
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    age = ((now or datetime.now(timezone.utc)) - date).total_seconds() / 86400
    return 0.5 ** (max(age, 0) / FRESH_HALF_LIFE)


def snippet(text, query_words, width=160):
    """질의 단어가 가장 다양하게 모인 구간을 [문자열, 강조 여부] 조각으로 반환한다."""
    text = " ".join(text.split())
    # NFKC는 글자 수를 바꿀 수 있어 원문 위치가 어긋난다. 길이가 같은 lower만 쓴다.
    lowered = "".join(c.lower() if len(c.lower()) == 1 else c for c in text)
    spans = []
    for word in query_words:
        needle = stem(word) if len(stem(word)) > 1 else word
        # '검색엔진'으로 찾아도 '검색 엔진'을 강조한다.
        pattern = " ?".join(map(re.escape, needle)) if is_hangul(needle) else re.escape(needle)
        for m in re.finditer(pattern, lowered):
            spans.append((*m.span(), word))
            if len(spans) >= 2000:
                break
    spans.sort()
    start, best = 0, 0
    for i, (begin, _, _) in enumerate(spans):
        kinds, count = set(), 0
        for s, e, word in spans[i:]:
            if e > begin + width:
                break
            kinds.add(word)
            count += 1
        value = len(kinds) * 10 + min(count, 5)
        if value > best:
            start, best = max(0, begin - 30), value
    end = min(len(text), start + width + 30)
    parts, cursor = [["… ", False]] if start else [], start
    for s, e, _ in spans:
        if s < cursor or e > end:
            continue
        parts += [[text[cursor:s], False], [text[s:e], True]]
        cursor = e
    parts.append([text[cursor:end] + (" …" if end < len(text) else ""), False])
    return [p for p in parts if p[0]]
