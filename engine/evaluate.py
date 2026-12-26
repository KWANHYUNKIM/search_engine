"""랭킹 평가: 사람이 단 정답 없이 '앵커 텍스트'를 질의로 쓴다.

A가 '초록창'이라는 글자로 B를 링크했다면, '초록창'을 검색했을 때 B가 나와야 한다.
앵커 필드는 정답이 새는 것을 막기 위해 끄고, 제목과 같은 앵커는 너무 쉬워서 뺀다.
한계: 링크를 많이 받은 문서가 정답이 되기 쉬워 PageRank에 유리하게 치우친다.
"""
import random
from collections import Counter, defaultdict

from .feedback import Stats, query_key
from .query import parse
from .search import DEFAULT_WEIGHTS, SearchEngine
from .text import normalize

ABLATIONS = {
    "전체": {},
    "BM25F만": {"title_exact": 0, "proximity": 0, "pagerank": 0, "source": 0,
              "semantic": 0},
    "의미 검색 제외": {"semantic": 0},
    "PageRank 제외": {"pagerank": 0},
    "제목 일치 제외": {"title_exact": 0},
    "근접도 제외": {"proximity": 0},
    "복합어 매칭 제외": {"compound": 0},
    "띄어쓰기 보정 제외": {"spaced": 0},
}


def known_items(index, store, sample=200, seed=7):
    """[(질의, 정답 doc)]. 여러 문서를 가리키는 모호한 앵커는 뺀다."""
    by_url = {d["url"]: i for i, d in enumerate(index.docs)}
    targets = defaultdict(Counter)
    for link in store.links():
        if link["dst"] in by_url and link["src"] != link["dst"]:
            targets[normalize(link["anchor"]).strip()][by_url[link["dst"]]] += 1
    by_doc = defaultdict(list)
    for anchor, docs in targets.items():
        if len(anchor) < 2 or len(docs) != 1 or not parse(anchor).words:
            continue
        doc = next(iter(docs))
        if anchor not in normalize(index.docs[doc]["title"]):
            by_doc[doc].append(anchor)
    rng = random.Random(seed)
    items = [(rng.choice(sorted(anchors)), doc) for doc, anchors in sorted(by_doc.items())]
    return rng.sample(items, min(sample, len(items)))


def evaluate(index, items, weights=None, k=10):
    title, _, body = DEFAULT_WEIGHTS["field"]
    engine = SearchEngine(index, weights={"field": (title, 0, body)} | (weights or {}))
    reciprocal = found = 0
    for query, doc in items:
        top = [r[0] for r in engine.rank(parse(query))[0][:k]]
        if doc in top:
            found += 1
            reciprocal += 1 / (top.index(doc) + 1)
    n = len(items) or 1
    return {"MRR@10": reciprocal / n, "Recall@10": found / n}


def simulate(index, items, rounds=5, sessions=10, seeds=3):
    """가상 사용자로 클릭 신호를 검증한다. [(설정, MRR@10)]

    사용자는 k위를 1/k 확률로 보고, 본 것이 정답이면 80%, 아니면 10% 확률로 누른다.
    매 회 클릭을 모아 순위를 다시 매긴다. 배운 질의로 그대로 평가하므로
    '자주 반복되는 질의'에서의 효과이고, 처음 보는 질의에는 해당하지 않는다.
    """
    title, _, body = DEFAULT_WEIGHTS["field"]
    results = []
    for name, eta in (("클릭 미사용", None), ("클릭 수 그대로 (보정 없음)", 0.0),
                      ("보정, 편향을 절반으로 과소평가", 0.5), ("보정, 편향을 정확히 앎", 1.0),
                      ("보정, 편향을 1.5배로 과대평가", 1.5)):
        scores = []
        for seed in range(seeds if eta is not None else 1):
            rng, stats = random.Random(seed), Stats(eta or 0)
            engine = SearchEngine(index, weights={"field": (title, 0, body)},
                                  feedback=lambda: stats)
            queries = [(parse(q), query_key(q), doc) for q, doc in items]
            for _ in range(rounds if eta is not None else 0):
                shown = [[r[0] for r in engine.rank(q)[0][:10]] for q, _, _ in queries]
                for (_, key, answer), docs in zip(queries, shown):
                    for position, doc in enumerate(docs, 1):
                        p = (0.8 if doc == answer else 0.1) / position
                        clicks = sum(rng.random() < p for _ in range(sessions))
                        d = index.docs[doc]
                        stats.add(key, d["url"], d["source"], position, sessions, clicks)
            total = 0
            for q, _, answer in queries:
                top = [r[0] for r in engine.rank(q)[0][:10]]
                total += 1 / (top.index(answer) + 1) if answer in top else 0
            scores.append(total / (len(queries) or 1))
        results.append((name, sum(scores) / len(scores)))
    return results
