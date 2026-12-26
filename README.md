# search_engine

구글·네이버·메타가 공개한 검색 메커니즘을 직접 구현하며 배우는 검색엔진입니다.
Python 표준 라이브러리만 사용하며, 외부 검색 라이브러리에 기대는 부분이 없습니다.

## 실행

Python 3.11 이상이 필요합니다. 설치할 패키지는 없습니다.

```sh
# 1. 수집 (robots.txt와 요청 간격을 지킵니다)
python3 -m engine crawl 'https://ko.wikipedia.org/wiki/검색_엔진' \
    --limit 300 --depth 2 --exclude '/wiki/[^/]*:|/w/|\?'

# 블로그와 뉴스를 더하면 통합검색 화면을 볼 수 있습니다
python3 -m engine crawl https://toss.tech/ https://d2.naver.com/home --limit 60 --depth 2

# 2. 색인 (--reparse: 저장된 원본에서 본문을 다시 추출)
python3 -m engine index

# 3. 검색: 웹 화면은 http://127.0.0.1:8000
python3 -m engine serve
python3 -m engine search '검색엔진 순위'
```

| 명령 | 하는 일 |
|---|---|
| `crawl` | 페이지 수집. 중단해도 같은 `--host`로 이어서 실행할 수 있습니다 |
| `index` | 역색인, PageRank, 중복 제거 |
| `search`, `serve` | 터미널 검색, 웹 화면과 API |
| `eval` | 랭킹 신호를 하나씩 끄며 품질 비교 |
| `simulate` | 가상 사용자로 클릭 신호의 편향 보정 검증 |
| `graph '(apply friend: friend:1)'` | 예시 소셜 그래프에 메타 Unicorn 방식 질의 |

검색 문법: `"정확한 구절"`, `-제외`, `site:example.com`, `in:blog`

검색 결과마다 "점수"를 펼치면 어떤 신호가 몇 점을 줬는지 볼 수 있습니다.

웹 화면에서 검색하면 질의와 클릭이 이 컴퓨터의 `data/feedback.db`에 기록되어 순위에 반영됩니다. 원하지 않으면 `serve --no-log`로 실행하세요.

## 문서

- [docs/RESEARCH.md](docs/RESEARCH.md): 구글·네이버·메타 검색의 동작 방식과 출처
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): 이 엔진의 구조와 설계 이유, 측정 결과
- [docs/ROADMAP.md](docs/ROADMAP.md): 다음에 만들 것

## 테스트

```sh
python3 -m unittest
```
