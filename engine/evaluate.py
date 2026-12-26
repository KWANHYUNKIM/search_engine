"""랭킹 평가: 사람이 단 정답 없이 '앵커 텍스트'를 질의로 쓴다.

A가 '초록창'이라는 글자로 B를 링크했다면, '초록창'을 검색했을 때 B가 나와야 한다.
앵커 필드는 정답이 새는 것을 막기 위해 끄고, 제목과 같은 앵커는 너무 쉬워서 뺀다.
한계: 링크를 많이 받은 문서가 정답이 되기 쉬워 PageRank에 유리하게 치우친다.
"""
import os
import random
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

from . import blend
from .feedback import Stats, query_key
from .index import Index
from .query import parse
from .search import DEFAULT_WEIGHTS, SearchEngine
from .spell import LETTERS, NEIGHBORS
from .text import is_hangul, normalize

JAMO = {k: c for c, k in reversed(LETTERS.items()) if len(k) == 1}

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


def evaluate_spelling(checker, sample=1000, seed=7):
    """오타를 만들어 되돌리는 비율과, 처음 보는 멀쩡한 단어를 잘못 바꾸는 비율.

    오타는 실제 사용자의 것이 아니라 키 하나를 무작위로 틀리게 만든 것이다.
    """
    rng = random.Random(seed)
    words = [(k, w) for k, (_, w) in sorted(checker.best.items())
             if k.isascii() and k.isalpha() and len(k) >= 5]
    words = rng.sample(words, min(sample, len(words)))
    fixed = auto_fixed = hidden = changed = auto_changed = 0
    for k, word in words:
        typo = make_typo(k, rng)
        if typo in checker.best:  # 우연히 다른 실제 단어가 된 오타는 알아챌 수 없다.
            hidden += 1
        elif checker.correct(restore(typo, word)) == word:
            fixed += 1
            auto_fixed += checker.safe_to_replace(typo, word)
        # 이 단어를 사전에서 지웠을 때 = 색인에 없는 정상 단어를 검색했을 때
        # '검색을 -> 검색'처럼 한쪽이 다른 쪽을 포함하면 뜻이 달라지지 않은 것으로 본다.
        other = checker.correct(word, exclude={k})
        if other and other not in word and word not in other:
            changed += 1
            auto_changed += checker.safe_to_replace(word, other)
    n = len(words) or 1
    return {"오타를 바르게 고침 (제안 포함)": fixed / n, "  그중 자동으로 고침": auto_fixed / n,
            "오타가 우연히 실제 단어가 됨": hidden / n,
            "멀쩡한 단어에 다른 단어를 권함 (제안 포함)": changed / n,
            "  그중 자동으로 바꿔 버림": auto_changed / n}


def restore(typo, word):
    """한글 단어의 오타를 한글로 표시한다. 낱자로 풀어 써도 입력열은 같다."""
    return "".join(JAMO[c] for c in typo) if is_hangul(word) else typo


def make_typo(k, rng):
    while True:
        i, kind = rng.randrange(len(k)), rng.choice(("neighbor", "drop", "double", "swap"))
        if kind == "neighbor":
            typo = k[:i] + rng.choice(sorted(NEIGHBORS[k[i]])) + k[i + 1:]
        elif kind == "drop":
            typo = k[:i] + k[i + 1:]
        elif kind == "double":
            typo = k[:i] + k[i] + k[i:]
        else:
            typo = k[:i] + k[i:i + 2][::-1] + k[i + 2:]
        if typo != k:
            return typo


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


CLICK_SETTINGS = (("클릭 미사용", None), ("클릭 수 그대로 (보정 없음)", 0.0),
                  ("보정, 편향을 절반으로 과소평가", 0.5), ("보정, 편향을 정확히 앎", 1.0),
                  ("보정, 편향을 1.5배로 과대평가", 1.5))


def simulate(index_root, items, rounds=5, sessions=10, seeds=3):
    """가상 사용자로 클릭 신호를 검증한다. [(설정, MRR@10)]

    사용자는 k위를 1/k 확률로 보고, 본 것이 정답이면 80%, 아니면 10% 확률로 누른다.
    매 회 클릭을 모아 순위를 다시 매긴다. 배운 질의로 그대로 평가하므로
    '자주 반복되는 질의'에서의 효과이고, 처음 보는 질의에는 해당하지 않는다.
    """
    tasks = [(index_root, items, eta, seed, rounds, sessions)
             for _, eta in CLICK_SETTINGS for seed in range(seeds if eta is not None else 1)]
    with ProcessPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) // 2)) as pool:
        scores = defaultdict(list)
        for task, score in zip(tasks, pool.map(_simulate_once, tasks)):
            scores[task[2]].append(score)
    return [(name, sum(scores[eta]) / len(scores[eta])) for name, eta in CLICK_SETTINGS]


def _simulate_once(task):
    index_root, items, eta, seed, rounds, sessions = task
    index, (title, _, body) = Index(index_root), DEFAULT_WEIGHTS["field"]
    rng, stats = random.Random(seed), Stats(eta or 0)
    engine = SearchEngine(index, weights={"field": (title, 0, body)}, feedback=lambda: stats)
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
    return total / (len(queries) or 1)


def evaluate_blocks(index, items, k=10):
    """통합검색 화면을 위에서부터 읽을 때의 품질을, 한 줄로 늘어놓은 결과와 비교한다."""
    title, _, body = DEFAULT_WEIGHTS["field"]
    engine = SearchEngine(index, weights={"field": (title, 0, body)})

    def collection(doc):
        return index.docs[doc]["collection"]

    flat = blocked = first = 0
    for query, doc in items:
        ranked = engine.rank(parse(query))[0]
        blocks = blend.arrange(ranked, collection, query)
        one_list = [r[0] for r in ranked[:k]]
        reading = [r[0] for b in blocks for r in b["items"]][:k]
        flat += 1 / (one_list.index(doc) + 1) if doc in one_list else 0
        blocked += 1 / (reading.index(doc) + 1) if doc in reading else 0
        first += bool(blocks) and blocks[0]["collection"] == collection(doc)
    n = len(items) or 1
    return {"한 줄로 나열 MRR@10": flat / n, "통합검색 MRR@10": blocked / n,
            "정답이 첫 영역에 있음": first / n}
