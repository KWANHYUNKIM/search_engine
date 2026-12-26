"""PageRank: 중요한 문서가 많이 가리키는 문서가 중요하다."""


def pagerank(links, damping=0.85, tolerance=1e-8, max_iter=100):
    """links[i] = i번 문서가 가리키는 문서 번호 집합. 합이 1인 점수 목록을 반환한다."""
    n = len(links)
    if not n:
        return []
    rank = [1 / n] * n
    for _ in range(max_iter):
        # 나가는 링크가 없는 문서의 점수는 모든 문서에 고르게 나눠 준다.
        dangling = sum(r for r, out in zip(rank, links) if not out)
        new = [(1 - damping + damping * dangling) / n] * n
        for r, out in zip(rank, links):
            for target in out:
                new[target] += damping * r / len(out)
        delta = sum(abs(a - b) for a, b in zip(new, rank))
        rank = new
        if delta < tolerance:
            break
    return rank
