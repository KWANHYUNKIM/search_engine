"""SimHash: 비슷한 문서는 비슷한 64비트 지문을 갖는다 (중복 문서 묶기)."""
from collections import defaultdict
from hashlib import blake2b

MIN_WORDS = 50  # 짧은 문서는 지문이 불안정하므로 완전 일치만 중복으로 본다.


def _hash(value):
    return int.from_bytes(blake2b(value.encode(), digest_size=8).digest(), "big")


def simhash(tokens):
    counts = [0] * 64
    for shingle in {" ".join(tokens[i:i + 3]) for i in range(max(1, len(tokens) - 2))}:
        h = _hash(shingle)
        for bit in range(64):
            counts[bit] += 1 if h >> bit & 1 else -1
    return sum(1 << bit for bit in range(64) if counts[bit] > 0)


class DuplicateFinder:
    """해밍 거리 3 이하를 찾는다.

    64비트를 16비트 띠 4개로 나누면, 3비트만 다를 때 최소 한 띠는 완전히 같다(비둘기집).
    그래서 같은 띠를 가진 문서하고만 비교하면 된다.
    """

    def __init__(self):
        self.exact, self.bands = {}, defaultdict(list)

    def add(self, doc_id, tokens):
        """이미 본 문서와 중복이면 그 문서 id를, 아니면 등록하고 None을 반환한다."""
        exact = _hash(" ".join(tokens))
        if exact in self.exact:
            return self.exact[exact]
        if len(tokens) >= MIN_WORDS:
            h = simhash(tokens)
            keys = [(band, h >> band * 16 & 0xFFFF) for band in range(4)]
            for key in keys:
                for other_hash, other_id in self.bands[key]:
                    if (h ^ other_hash).bit_count() <= 3:
                        return other_id
            for key in keys:
                self.bands[key].append((h, doc_id))
        self.exact[exact] = doc_id
        return None
