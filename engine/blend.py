"""통합검색: 어떤 영역(백과, 블로그, 뉴스, 웹문서)을 어떤 순서로 보여 줄지 정한다.

영역 점수 = 관련성 + 질의 의도 + 클릭 반응
  관련성    그 영역의 상위 결과들이 전체 1위에 비해 얼마나 좋은가 (0~1)
  질의 의도  '뉴스', '후기', '뜻'처럼 원하는 영역이 드러나는 단어
  클릭 반응  그 영역이 기대보다 많이 눌렸는가
네이버의 실제 배치 기준은 비공개이므로 이 공식은 직접 정한 것이다.
"""
import re

INTENT = {
    "news": re.compile(r"뉴스|속보|기사|보도|발표|오늘|최근|최신|\bnews\b"),
    "blog": re.compile(r"블로그|후기|리뷰|사용기|경험|회고|도입기|개발기|사례|\bblog\b"),
    "knowledge": re.compile(r"뜻|의미|정의|개념|역사|유래|이란$|란$|누구|무엇|\bwiki"),
}
INTENT_BONUS = 0.6
CLICK_WEIGHT = 0.3
MIN_SCORE = 0.45          # 이보다 약한 영역은 보여 주지 않는다.
RANK_WEIGHTS = (0.6, 0.25, 0.15)
FIRST_BLOCK, OTHER_BLOCK = 5, 3


def arrange(ranked, collection_of, query, lift=lambda collection: 0.0):
    """ranked: [(doc, 점수, ...)] 순위순. [{collection, score, items, total}]을 배치 순서로 반환한다."""
    groups = {}
    for r in ranked:
        groups.setdefault(collection_of(r[0]), []).append(r)
    if not groups:
        return []
    best = max(r[1] for r in ranked) or 1
    blocks = []
    for collection, items in groups.items():
        relevance = sum(w * max(0, r[1]) / best for w, r in zip(RANK_WEIGHTS, items))
        intent = INTENT_BONUS if collection in INTENT and INTENT[collection].search(query) else 0
        score = relevance + intent + CLICK_WEIGHT * lift(collection)
        blocks.append({"collection": collection, "score": round(score, 3),
                       "items": items, "total": len(items)})
    blocks.sort(key=lambda b: -b["score"])
    blocks = [b for i, b in enumerate(blocks) if i == 0 or b["score"] >= MIN_SCORE]
    for i, b in enumerate(blocks):
        b["items"] = b["items"][:FIRST_BLOCK if i == 0 else OTHER_BLOCK]
    return blocks
