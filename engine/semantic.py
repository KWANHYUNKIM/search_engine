"""의미 검색: 단어가 달라도 비슷한 문맥에서 쓰였으면 가깝게 놓는다.

LSA(잠재 의미 분석)로 단어와 문서를 같은 벡터 공간에 놓는다. 외부 모델 없이 색인한
문서만으로 학습하므로, 문서가 적으면 배울 수 있는 관계도 적다.

검색은 메타 EBR의 (nn :radius :nprobe) 방식이다. 문서 벡터를 군집으로 나누고 군집 번호를
'nn:3' 같은 term으로 역색인에 넣는다. 질의 때는 가까운 군집 몇 개의 posting만 읽은 뒤
실제 거리가 반경 안인지 확인한다.
"""
import math
import random
from array import array
from operator import itemgetter, mul

DIMS = 64
ITERATIONS = 6


def dot(a, b):
    return sum(map(mul, a, b))


def unit(v):
    norm = math.sqrt(dot(v, v))
    return [x / norm for x in v] if norm > 1e-12 else None


def _times(rows, column):
    """희소 행렬 x 벡터. rows는 (열 번호 추출기, 가중치) 목록."""
    return [dot(weights, pick(column)) if weights else 0.0 for pick, weights in rows]


def _sparse(rows):
    # itemgetter는 인자가 하나면 튜플이 아닌 값을 주므로 가중치 0인 항을 덧붙인다.
    return [(itemgetter(*[i for i, _ in r], r[0][0]), [w for _, w in r] + [0.0]) if r
            else (None, None) for r in rows]


def _orthonormalize(columns):
    result = []
    for c in columns:
        for _ in range(2):  # 한 번만 빼면 반올림 오차가 남는다.
            for q in result:
                p = dot(c, q)
                c = [x - p * y for x, y in zip(c, q)]
        c = unit(c)
        if c:
            result.append(c)
    return result


def train(postings, n, dims=DIMS, seed=1):
    """postings: {term: {doc: {field: [위치]}}} -> (terms, 단어 벡터, 문서 벡터)"""
    # 앵커 텍스트(1번 필드)는 평가 질의로도 쓰이므로 학습에 넣으면 정답이 샌다.
    counts = {}
    for term, docs in postings.items():
        if term[0] != "~":
            tf = {d: c for d, fields in docs.items()
                  if (c := sum(len(p) for f, p in fields.items() if f != 1))}
            if 2 <= len(tf) <= n / 2:
                counts[term] = tf
    terms = sorted(counts)
    if not terms:
        return [], [], [None] * n
    by_doc = [[] for _ in range(n)]
    for t, term in enumerate(terms):
        idf = math.log(n / len(counts[term]))
        for doc, tf in counts[term].items():
            by_doc[doc].append((t, (1 + math.log(tf)) * idf))
    columns = [[] for _ in terms]
    for doc, row in enumerate(by_doc):
        norm = math.sqrt(sum(w * w for _, w in row)) or 1
        by_doc[doc] = [(t, w / norm) for t, w in row]
        for t, w in by_doc[doc]:
            columns[t].append((doc, w))
    by_doc, by_term = _sparse(by_doc), _sparse(columns)

    # 직교 반복법: 무작위 방향에 (A x A전치)를 거듭 곱하면 가장 중요한 방향들로 수렴한다.
    # 차원이 문서 수에 가까우면 압축이 없어 단어 일치와 다를 게 없으므로 1/4로 제한한다.
    rng = random.Random(seed)
    basis = _orthonormalize([[rng.gauss(0, 1) for _ in range(n)]
                             for _ in range(min(dims, n // 4 + 1))])
    for _ in range(ITERATIONS):
        basis = _orthonormalize([_times(by_doc, _times(by_term, q)) for q in basis])
    axes = [u for u in (unit(_times(by_term, q)) for q in basis) if u]
    term_vectors = list(zip(*axes))
    doc_vectors = [unit(v) for v in zip(*(_times(by_doc, a) for a in axes))]
    return terms, term_vectors, doc_vectors


def cluster(vectors, seed=1, iterations=10):
    """구면 k-means. (중심 목록, 벡터별 군집 번호)를 반환한다."""
    known = [v for v in vectors if v]
    if not known:
        return [], [None] * len(vectors)
    centers = random.Random(seed).sample(known, max(1, round(math.sqrt(len(known)))))
    for _ in range(iterations):
        groups = [[] for _ in centers]
        for v in known:
            groups[nearest(centers, v)[0]].append(v)
        centers = [(unit([sum(x) for x in zip(*g)]) if g else None) or c
                   for g, c in zip(groups, centers)]
    return centers, [nearest(centers, v)[0] if v else None for v in vectors]


def nearest(centers, v, count=1):
    return sorted(range(len(centers)), key=lambda i: -dot(centers[i], v))[:count]


def pack(vectors, dims):
    out = array("f")
    for v in vectors:
        out.extend(v or [0.0] * dims)
    return out.tobytes()


class Vectors:
    """디스크에 저장한 벡터를 필요한 것만 꺼내 쓴다."""

    def __init__(self, data, dims):
        self.values, self.dims = array("f"), dims
        self.values.frombytes(data)

    def __getitem__(self, i):
        return self.values[i * self.dims:(i + 1) * self.dims]
