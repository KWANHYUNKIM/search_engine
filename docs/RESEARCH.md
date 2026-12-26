# 구글·네이버·메타 검색은 어떻게 움직이나

공개된 자료로 확인한 내용만 적고, 확인하지 못한 것은 따로 표시합니다. (조사일: 2026-12-26)

## 한눈에 비교

| | 구글 | 네이버 | 메타 |
|---|---|---|---|
| 찾는 대상 | 열린 웹 | 웹문서와 블로그·카페·지식iN 등 UGC | 사람, 페이지, 게시물과 그 관계 |
| 대표 신호 | 링크(PageRank)와 의미 이해 | 출처의 신뢰도와 인기도(C-Rank) | 소셜 그래프상의 관계 |
| 후보 추출 | 색인에서 질의와 맞는 페이지 | 공개된 상세 자료를 찾지 못함 | Unicorn 연산자, 임베딩과 결합 |
| 결과 화면 | 질의에 따라 달라지는 검색 기능 | 여러 영역을 묶은 통합검색 | 엔티티 종류별 결과를 섞음 |

## 구글

**세 단계** [G1]
1. **크롤링**: 링크와 사이트맵으로 URL을 발견합니다. 서버가 500 오류를 내면 속도를 줄이고, 최신 Chrome으로 렌더링해 JavaScript까지 실행합니다.
2. **색인**: 비슷한 페이지를 묶고(clustering) 대표 하나를 canonical로 고릅니다. 색인은 보장되지 않습니다.
3. **제공**: 위치, 언어, 기기를 포함한 수백 가지 요소로 관련성을 정합니다.

**공식 문서에 이름이 나온 랭킹 시스템** [G2]

| 시스템 | 역할 |
|---|---|
| PageRank 등 링크 분석 | 페이지끼리의 링크로 주제와 유용성을 판단. 지금도 핵심 시스템의 일부 |
| BERT | 단어의 조합이 만드는 의미와 의도 이해 |
| RankBrain | 단어와 개념의 관계를 파악해, 질의 단어가 다 없어도 관련 문서를 반환 |
| Neural matching | 질의와 페이지의 개념 표현을 서로 매칭 |
| Passage ranking | 페이지 안의 개별 구절 단위로 관련성 판단 |
| Freshness | 최신성이 필요한 질의에만 새 문서를 우대 |
| Deduplication, Site diversity | 중복 제거, 한 사이트는 보통 상위에 2개까지 |
| SpamBrain 등 | 스팸 탐지 |

Panda, Penguin, Hummingbird, Helpful content는 별도 시스템으로는 은퇴했고 후속 시스템이나 핵심 시스템에 흡수되었습니다. MUM은 일반 랭킹에는 쓰이지 않는다고 명시되어 있습니다.

**초기 구조(1998년 논문)** [G3]: 색인기가 단어의 등장 기록(hit)을 barrel에 나눠 담고, sorter가 이를 역색인으로 바꿉니다. 앵커 텍스트는 링크를 건 페이지가 아니라 **가리키는 대상** 문서의 내용으로 취급합니다. 이 항목은 논문 원문이 아니라 요약 자료로 확인했습니다.

## 네이버

**C-Rank** [N1][N2] (공식 보도자료)
- 블로그·카페·지식iN 같은 UGC의 랭킹 알고리듬으로, 문서의 출처(Creator)에 대한 **신뢰도와 인기도**에 기반합니다.
- 오랜 기간 믿을 만한 문서를 꾸준히 만들어 왔는지가 중요합니다.
- 2018년에는 맛집, 여행처럼 주제별로 다른 이용 패턴을 반영했습니다.
- 2016년과 2018년 자료이므로 지금의 세부 동작은 다를 수 있습니다.

**통합검색** [N3]: 뉴스, 지도, 카페, 블로그, 이미지, 동영상, 사전 등 여러 영역의 결과를 검색어에 맞춰 제공합니다.

**AI 브리핑과 AI탭**
- AI 브리핑은 핵심 정보를 요약하고 창작자와 원문 출처를 연결합니다. [N3]
- AI탭은 하이퍼클로바X 기반 경량 모델과 MoE 구조를 쓰고, 질문이 모호하면 되묻도록 학습했다고 보도되었습니다. [N4] (언론 보도)

**확인하지 못한 것**: D.I.A./D.I.A.+(문서 자체의 품질 평가로 알려짐)와 스마트블록은 공식 원문을 읽지 못했습니다. 블로그 마케팅 글에 나오는 세부 기준은 추정이 섞여 있어 근거로 쓰지 않았습니다.

## 메타

**Unicorn** [M1]: 소셜 그래프를 위한 메모리 기반 역색인입니다.
- **간선이 곧 단어입니다.** `friend:5`라는 term의 posting list가 5번의 친구 목록입니다.
- posting은 `(sort-key 내림차순, id 오름차순)`으로 정렬되어, 앞에서부터 읽으면 중요한 결과부터 나옵니다.
- **weak-and**: 일부 조건은 정해진 횟수나 비율만큼 빠져도 됩니다. "친구를 우선하되 유명인도 놓치지 않기"를 표현합니다.
- **strong-or**: 특정 조건의 결과가 최소 비율을 차지하도록 보장해 다양성을 만듭니다.
- **apply**: 안쪽 질의의 결과로 새 질의를 만들어 실행합니다. 친구의 친구를 미리 저장하지 않고 두 번에 걸쳐 찾습니다.
- 질의는 top-aggregator, rack-aggregator, 색인 서버 순으로 퍼졌다가 다시 모입니다.

**임베딩 기반 검색(EBR)** [M2]
- 단어 일치만으로는 `john smithe`로 `john smith`를 찾지 못합니다. 질의와 문서를 벡터로 바꿔 가까운 것을 함께 찾습니다.
- 별도 시스템을 만들지 않고 Unicorn에 `(nn <key> :radius <r>)` 연산자를 더했습니다. 벡터를 군집으로 나눠 군집 번호를 term으로 색인하고, 질의 때 가까운 군집들의 `or`로 바꿉니다.
- 상위 K개 방식보다 **반경(radius) 방식**이 성능과 품질의 균형이 나았습니다.
- 학습할 때 "노출됐지만 클릭되지 않은 결과"를 오답으로 쓰면 무작위 오답보다 recall이 크게 나빴습니다(사람 검색 모델에서 절대값 55% 하락). 쉬운 오답과 어려운 오답을 섞는 것이 좋았고, 쉬운 쪽을 늘린 효과는 100:1에서 포화되었습니다.

## 여러 영역을 한 화면에: 통합검색

연구에서는 aggregated search라고 부르며 두 문제로 나눕니다. [V1]
1. **영역 선택**: 이 질의에 어떤 영역을 보여 줄까. 질의에 든 단어, 영역별 질의 기록, 클릭, 영역의 내용 표본 등을 근거로 씁니다.
2. **영역 배치**: 고른 영역을 어디에 어떻게 놓을까.

네이버는 영역 순서의 기준을 공개하지 않습니다. 2025년 말부터 문서 유형과 관계없이 신뢰도 중심으로 한 영역에 섞어 보여 주는 방식을 적용했다는 마케팅 업계의 글이 있으나, 공식 자료로는 확인하지 못했습니다. [V2]

V1, V2는 검색 결과의 요약으로 확인했으며 원문 전체를 읽지는 않았습니다.

## 클릭을 순위에 쓰는 법

클릭은 만족도만이 아니라 **위치**의 영향도 받습니다. 위에 있는 결과가 더 많이 보이기 때문입니다.

- 위치 k를 볼 확률을 `(1/k)^η`로 두고, 클릭을 그 확률로 보정해 학습하는 방법이 알려져 있습니다. [C1]
- 확률을 재려고 결과를 섞어 보여 주면 사용자 경험이 나빠집니다. 구글 연구진은 평소의 클릭 로그만으로 편향을 추정하는 방법을 제안했습니다. [C2]
- COEC는 실제 클릭을 그 위치에서 기대되는 클릭으로 나눈 값입니다. 여러 공식을 비교한 2024년 논문은 **어떤 공식을 쓰는지보다 편향을 정확히 추정하는 것이 더 중요하다**고 결론 냅니다. [C3]

C1~C3은 초록과 요약으로 확인했으며 논문 전문을 읽지는 않았습니다.

## 오타 교정

- 구글은 하루 질의 10개 중 1개꼴로 철자가 틀린다고 밝혔습니다. 예전에는 자판에서 가까운 키를 보고 추정했고, 이후 심층 신경망을 도입했습니다. [S1]
- 네이버는 한/영 키를 잘못 두고 친 `spdlqj`(네이버) 같은 입력을 바꿔 주는 API를 제공합니다. [S2]
- 네이버는 2018년 AI 기반 교정 시스템 AIQSpell을 발표하며 교정량이 43% 늘었다고 밝혔습니다. 그 전에는 자음과 모음을 분해해 비슷한 단어를 찾는 방식이었다고 합니다. [S3][S4]

S1~S4는 검색 결과의 요약으로 확인했으며 원문 전체를 읽지는 않았습니다.

## 공통점: 다단계 깔때기

이 엔진은 세 회사 자료를 바탕으로 다음 구조를 택했습니다.

```
질의 이해 -> 후보 추출(싸고 넓게) -> 1차 랭킹 -> 2차 랭킹(비싸고 좁게) -> 다양성·혼합 -> 화면
```

## 출처

- [G1] [Google: How Search works](https://developers.google.com/search/docs/fundamentals/how-search-works)
- [G2] [Google: A guide to Google Search ranking systems](https://developers.google.com/search/docs/appearance/ranking-systems-guide)
- [G3] [Brin & Page, The Anatomy of a Large-Scale Hypertextual Web Search Engine](https://research.google/pubs/the-anatomy-of-a-large-scale-hypertextual-web-search-engine/)
- [N1] [네이버 보도자료(2018): C-Rank 고도화](https://navercorp.com/media/pressReleasesDetail?seq=29672)
- [N2] [네이버 보도자료(2016): C-Rank를 활용한 LIVE 베타](https://navercorp.com/media/pressReleasesDetail?seq=29273)
- [N3] [네이버 서비스 소개: 검색](https://navercorp.com/service/search)
- [N4] [지디넷코리아(2026-07-05): 네이버 AI탭 핵심 기술](https://v.daum.net/v/20260705082600312)
- [M1] [Curtiss 외, Unicorn: A System for Searching the Social Graph (VLDB 2013)](http://www.vldb.org/pvldb/vol6/p1150-curtiss.pdf)
- [M2] [Huang 외, Embedding-based Retrieval in Facebook Search (KDD 2020)](https://arxiv.org/abs/2006.11632)
- [C1] [Joachims 외, Unbiased Learning-to-Rank with Biased Feedback (WSDM 2017)](https://arxiv.org/abs/1608.04468)
- [C2] [Wang 외, Position Bias Estimation for Unbiased Learning to Rank in Personal Search (WSDM 2018)](https://research.google/pubs/position-bias-estimation-for-unbiased-learning-to-rank-in-personal-search/)
- [C3] [Position bias in features (2024)](https://arxiv.org/abs/2402.02626)
- [V1] [Arguello, Aggregated Search (Foundations and Trends in IR, 2017)](https://nowpublishers.com/article/Details/INR-052)
- [V2] [아이보스: 신뢰도 중심 통합 랭킹 관련 글](https://www.i-boss.co.kr/ab-6141-68843)
- [S1] [Google: The ABCs of spelling in Google Search](https://blog.google/products/search/abcs-spelling-google-search/)
- [S2] [네이버 API Hub: 오타 변환](https://api.ncloud-docs.com/docs/naver-api-hub-search-errata.md)
- [S3] [네이버 보도자료: 검색어 교정 시스템](https://navercorp.com/media/pressReleasesDetail?seq=29859)
- [S4] [더팩트: 검색창은 내 오타를 어떻게 알아들을까?](https://news.tf.co.kr/read/economy/2294497.htm)
- [R1] [Cormack 외, Reciprocal Rank Fusion (SIGIR 2009)](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf)
