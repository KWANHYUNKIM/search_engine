"""역색인: term -> 그 term이 나온 문서와 위치.

디스크 구조 (data/index/<세대>/)
  postings.bin  term별 posting list. 문서 번호와 위치를 '이전 값과의 차이'로 바꿔
                varint로 저장하므로 대부분의 숫자가 1바이트가 된다.
  lexicon.json  term -> [시작 오프셋, 바이트 길이, 문서 수]
  vectors.bin   단어, 문서, 군집 중심의 의미 벡터(float32)
  docs.json     문서 메타데이터(정방향 색인)와 통계
CURRENT 파일이 사용 중인 세대를 가리킨다. 새 색인을 다 만든 뒤 이 파일만 바꾸므로
색인하는 도중에도 검색은 이전 세대로 계속 동작한다.
"""
import json
import mmap
import os
import re
import shutil
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from . import semantic
from .pagerank import pagerank
from .simhash import DuplicateFinder
from .text import index_terms, normalize, words

FIELDS = ("title", "anchor", "body")
MAX_ANCHORS = 20  # 앵커 텍스트를 도배해도 이 이상은 반영하지 않는다.
MAX_LINK_DENSITY = 0.75  # 글자의 대부분이 링크면 글이 아니라 목록이므로 색인하지 않는다.
FIELD_GAP = 100   # 서로 다른 앵커가 이어진 구절로 매칭되지 않게 띄우는 간격

TITLE_SUFFIX = re.compile(r"\s+[-|:·–—]\s+[^-|·–—]+$")

COLLECTIONS = (
    ("news", ("news.", "yna.co.kr", "zdnet.co.kr", "korea.kr/news/")),
    ("blog", ("blog", "tistory.com", "toss.tech", "tech.kakao", "d2.naver.com", "velog.io", "brunch.co.kr", "medium.com")),
    ("knowledge", ("wikipedia.org", "namu.wiki", "terms.naver.com")),
)


def collection_of(url):
    for name, needles in COLLECTIONS:
        if any(n in url for n in needles):
            return name
    return "web"


def source_of(url):
    """출처(Creator) 단위. 블로그 플랫폼은 호스트가 아니라 블로그 하나하나가 출처다."""
    p = urlsplit(url)
    first = p.path.strip("/").split("/")[0]
    if p.netloc in ("blog.naver.com", "m.blog.naver.com", "velog.io", "brunch.co.kr",
                    "medium.com") and first:
        return f"{p.netloc}/{first}"
    return p.netloc


def title_suffixes(pages):
    """사이트마다 제목 뒤에 반복해서 붙는 꼬리말(' - 위키백과, ...')을 통계로 찾는다."""
    titles = [(urlsplit(url).netloc, title) for url, title in pages]
    total, found = Counter(host for host, _ in titles), defaultdict(str)
    while True:  # ' - 정책뉴스 | 뉴스 | 정책브리핑'처럼 여러 겹이면 뒤에서부터 벗긴다.
        counts = Counter((host, m.group()) for host, title in titles
                         if (m := TITLE_SUFFIX.search(title.removesuffix(found[host]))))
        new = {host: suffix for (host, suffix), n in counts.items()
               if n >= 3 and n > total[host] / 2}
        if not new:
            return {host: suffix for host, suffix in found.items() if suffix}
        for host, suffix in new.items():
            found[host] = suffix + found[host]


def repeated_lines(pages):
    """{host: 여러 페이지에 똑같이 나오는 줄}. '많이 본 기사', 저작권 문구처럼 그 글의 내용이 아니다."""
    total, counts = Counter(), defaultdict(Counter)
    for url, text in pages:
        host = urlsplit(url).netloc
        total[host] += 1
        counts[host].update(set(text.split("\n")))
    return {host: {line for line, n in lines.items() if n >= max(5, total[host] * 0.2)}
            for host, lines in counts.items()}


def write_varint(out, n):
    while n >= 0x80:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)


def encode_postings(postings):
    """{doc: {field번호: [위치...]}} -> bytes"""
    out, prev_doc = bytearray(), -1
    for doc in sorted(postings):
        fields = postings[doc]
        write_varint(out, doc - prev_doc)
        prev_doc = doc
        write_varint(out, sum(1 << f for f in fields))
        for f in sorted(fields):
            write_varint(out, len(fields[f]))
            prev = -1
            for pos in fields[f]:
                write_varint(out, pos - prev)
                prev = pos
    return bytes(out)


def decode_postings(data):
    i, doc, result = 0, -1, {}

    def varint():
        nonlocal i
        shift = value = 0
        while True:
            byte = data[i]
            i += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    while i < len(data):
        doc += varint()
        mask, fields = varint(), {}
        for f in range(len(FIELDS)):
            if mask >> f & 1:
                pos, positions = -1, []
                for _ in range(varint()):
                    pos += varint()
                    positions.append(pos)
                fields[f] = positions
        result[doc] = fields
    return result


def build(store, root):
    """저장소 전체를 색인해 새 세대로 교체한다. 통계 dict를 반환한다."""
    started = time.time()
    docs, by_url, duplicate_of = [], {}, {}
    postings = defaultdict(dict)
    finder = DuplicateFinder()

    def add(doc, field, text, offset=0):
        count = 0
        for count, (word, _, _) in enumerate(words(normalize(text)), 1):
            for term in index_terms(word):
                postings[term].setdefault(doc, {}).setdefault(field, []).append(
                    offset + count - 1)
        return count

    suffixes = title_suffixes((p["url"], p["title"]) for p in store.pages())
    articles = [p for p in store.pages() if p["link_density"] <= MAX_LINK_DENSITY]
    repeated = repeated_lines((p["url"], p["text"]) for p in articles)
    bodies = []
    for page in articles:
        host = urlsplit(page["url"]).netloc
        title = page["title"].removesuffix(suffixes.get(host, ""))
        text = "\n".join(x for x in page["text"].split("\n") if x not in repeated[host])
        bodies.append((text, page["url"]))
        tokens = [w for w, _, _ in words(normalize(text))]
        doc = len(docs)
        original = finder.add(doc, tokens) if tokens else None
        if original is not None:
            duplicate_of[page["url"]] = original
            continue
        by_url[page["url"]] = doc
        docs.append({
            "url": page["url"], "title": title, "published": page["published"],
            "collection": collection_of(page["url"]), "source": source_of(page["url"]),
            "len": [add(doc, 0, title), 0, add(doc, 2, text)]})
    store.save_bodies(bodies)

    # 중복 문서로 향한 링크는 대표 문서의 것으로 합친다.
    target_of = by_url | duplicate_of
    out_links, anchors = [set() for _ in docs], defaultdict(Counter)
    for link in store.links():
        src, dst = by_url.get(link["src"]), target_of.get(link["dst"])
        if src is None or dst is None or src == dst:
            continue
        # 모든 페이지에 붙는 '많이 본 기사' 링크는 글쓴이의 추천이 아니므로 세지 않는다.
        if link["anchor"] in repeated[urlsplit(link["src"]).netloc]:
            continue
        out_links[src].add(dst)
        if link["anchor"]:
            anchors[dst][link["anchor"]] += 1
    for doc in sorted(anchors):
        offset = 0
        for anchor, _ in anchors[doc].most_common(MAX_ANCHORS):
            n = add(doc, 1, anchor, offset)
            docs[doc]["len"][1] += n
            offset += n + FIELD_GAP
    for doc, rank in zip(docs, pagerank(out_links)):
        doc["pagerank"] = rank

    terms, term_vectors, doc_vectors = semantic.train(postings, len(docs))
    centers, assigned = semantic.cluster(doc_vectors)
    for doc, c in enumerate(assigned):
        if c is not None:
            postings[f"nn:{c}"][doc] = {2: [0]}
    dims = len(centers[0]) if centers else 0

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    generation = f"gen-{time.time_ns()}"
    folder = root / generation
    folder.mkdir()
    lexicon, offset = {}, 0
    with open(folder / "postings.bin", "wb") as f:
        for term in sorted(postings):
            data = encode_postings(postings[term])
            f.write(data)
            lexicon[term] = [offset, len(data), len(postings[term])]
            offset += len(data)
    (folder / "vectors.bin").write_bytes(
        semantic.pack([*term_vectors, *doc_vectors, *centers], dims))
    n = len(docs)
    stats = {"docs": n, "duplicates": len(duplicate_of), "listings": store.page_count() - len(articles), "terms": len(lexicon),
             "links": sum(map(len, out_links)),
             "dims": dims, "clusters": len(centers), "postings_bytes": offset,
             "avg_len": [sum(d["len"][f] for d in docs) / n if n else 0 for f in range(3)],
             "seconds": round(time.time() - started, 2)}
    _write_json(folder / "lexicon.json", lexicon)
    _write_json(folder / "docs.json", {"docs": docs, "stats": stats,
                                      "vector_terms": terms if dims else []})
    pointer = root / "CURRENT.tmp"
    pointer.write_text(generation)
    os.replace(pointer, root / "CURRENT")
    for old in sorted(root.glob("gen-*"))[:-2]:  # 직전 세대는 읽는 중일 수 있어 남겨 둔다.
        shutil.rmtree(old)
    return stats


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), "utf-8")


class Index:
    def __init__(self, root):
        root = Path(root)
        folder = root / (root / "CURRENT").read_text().strip()
        self.lexicon = json.loads((folder / "lexicon.json").read_text("utf-8"))
        data = json.loads((folder / "docs.json").read_text("utf-8"))
        self.docs, self.stats = data["docs"], data["stats"]
        self.vector_ids = {t: i for i, t in enumerate(data["vector_terms"])}
        self.vectors = semantic.Vectors((folder / "vectors.bin").read_bytes(),
                                        self.stats["dims"])
        with open(folder / "postings.bin", "rb") as f:
            # 빈 파일은 mmap할 수 없다.
            self.data = (mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
                         if self.stats["postings_bytes"] else b"")

    def term_vector(self, term):
        i = self.vector_ids.get(term)
        return None if i is None else self.vectors[i]

    def doc_vector(self, doc):
        return self.vectors[len(self.vector_ids) + doc]

    def centers(self):
        start = len(self.vector_ids) + len(self.docs)
        return [self.vectors[start + i] for i in range(self.stats["clusters"])]

    def df(self, term):
        return self.lexicon.get(term, (0, 0, 0))[2]

    def postings(self, term):
        offset, length, _ = self.lexicon.get(term, (0, 0, 0))
        return decode_postings(self.data[offset:offset + length])
