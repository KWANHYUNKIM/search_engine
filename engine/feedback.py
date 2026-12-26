"""사용자 반응: 클릭을 위치 편향을 걷어 낸 인기도로 바꾼다.

1위 결과는 좋아서가 아니라 맨 위에 있어서도 눌린다. 그래서 클릭 수를 그대로 쓰지 않고
'그 위치에서 기대되는 클릭보다 얼마나 더 눌렸나'(COEC, clicks over expected clicks)를 본다.

기록하는 것: 질의, 보여 준 URL과 순위, 클릭 여부, 시각. 사용자를 구분하는 정보는 없다.
"""
import math
import sqlite3
import threading
import time
import uuid
from collections import defaultdict

from .index import collection_of
from .query import parse
from .text import stem

ETA = 1.0            # k위를 볼 확률 = (1/k)^ETA. 실제 로그로 추정하기 전의 가정값이다.
SMOOTHING = 2.0      # 클릭 몇 번은 우연일 수 있으므로 평균 쪽으로 당긴다.
KEEP_DAYS = 90
REFRESH_SECONDS = 30


def query_key(raw):
    """조사와 띄어쓰기만 다른 질의의 반응을 한데 모은다."""
    return "".join(stem(w) for w in parse(raw).words)


class Stats:
    """(질의, URL)과 출처별로 본 횟수(확률의 합)와 클릭 수를 모은다."""

    def __init__(self, eta=ETA):
        self.eta = eta
        self.pairs = defaultdict(lambda: [0.0, 0])
        self.sources = defaultdict(lambda: [0.0, 0])
        self.collections = defaultdict(lambda: [0.0, 0])
        self.total = [0.0, 0]

    def add(self, key, url, source, position, views=1, clicks=0):
        seen = views * position ** -self.eta
        for bucket in (self.pairs[key, url], self.sources[source],
                       self.collections[collection_of(url)], self.total):
            bucket[0] += seen
            bucket[1] += clicks

    def _lift(self, bucket):
        """평균만큼 눌리면 0, 4배 이상이면 1, 1/4 이하이면 -1."""
        if not bucket or not self.total[1]:
            return 0.0
        expected = bucket[0] * self.total[1] / self.total[0]
        ratio = (bucket[1] + SMOOTHING) / (expected + SMOOTHING)
        return max(-1.0, min(1.0, math.log2(ratio) / 2))

    def query_lift(self, key, url):
        return self._lift(self.pairs.get((key, url)))

    def collection_lift(self, collection):
        return self._lift(self.collections.get(collection))

    def source_lift(self, source):
        return self._lift(self.sources.get(source))


class FeedbackLog:
    """SQLite 기록. 클릭은 실제로 보여 준 검색 결과에 대해서만 한 번 받는다."""

    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS impressions(
            search_id TEXT, key TEXT, url TEXT, source TEXT, position INTEGER,
            clicked INTEGER DEFAULT 0, time REAL, PRIMARY KEY(search_id, url)) WITHOUT ROWID""")
        with self.db:
            self.db.execute("DELETE FROM impressions WHERE time < ?",
                            (time.time() - KEEP_DAYS * 86400,))
        self._stats, self._loaded = None, 0.0

    def shown(self, raw, results, offset=0):
        """보여 준 결과를 기록하고, 클릭을 이어 붙일 search_id를 반환한다."""
        search_id, key = uuid.uuid4().hex, query_key(raw)
        with self.lock, self.db:
            self.db.executemany(
                "INSERT INTO impressions VALUES(?,?,?,?,?,0,?)",
                [(search_id, key, r["url"], r["source"], offset + i, time.time())
                 for i, r in enumerate(results, 1)])
        return search_id

    def clicked(self, search_id, url):
        with self.lock, self.db:
            return self.db.execute(
                "UPDATE impressions SET clicked=1 WHERE search_id=? AND url=? AND clicked=0",
                (search_id, url)).rowcount == 1

    def stats(self, max_age=REFRESH_SECONDS):
        with self.lock:
            if self._stats is None or time.monotonic() - self._loaded >= max_age:
                stats = Stats()
                for row in self.db.execute(
                        "SELECT key, url, source, position, COUNT(*), SUM(clicked) "
                        "FROM impressions GROUP BY key, url, source, position"):
                    stats.add(*row)
                self._stats, self._loaded = stats, time.monotonic()
            return self._stats

    def close(self):
        self.db.close()
