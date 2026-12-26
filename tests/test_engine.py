import json
import random
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from engine.crawler import Crawler, check_public, normalize_url
from engine.feedback import FeedbackLog, Stats, query_key
from engine.graph import GraphIndex, demo_graph
from engine.html import Page
from engine.index import Index, build, decode_postings, encode_postings, repeated_lines, title_suffixes
from engine.pagerank import pagerank
from engine.query import parse
from engine.search import SearchEngine, freshness, snippet
from engine.server import App, make_server
from engine import blend, semantic
from engine.simhash import DuplicateFinder
from engine.spell import SpellChecker, keys
from engine.store import Store
from engine.text import normalize, stem, words


class TextTest(unittest.TestCase):
    def test_josa_and_english_stem(self):
        self.assertEqual(stem("검색엔진을"), "검색엔진")
        self.assertEqual(stem("서울에서는"), "서울")
        self.assertEqual(stem("engines"), "engine")
        self.assertEqual(stem("class"), "class")

    def test_josa_after_latin_is_dropped(self):
        self.assertEqual([w for w, _, _ in words(normalize("GPU를 쓰는 C++"))],
                         ["gpu", "쓰는", "c++"])


class HtmlTest(unittest.TestCase):
    def test_extracts_content_and_metadata(self):
        page = Page("""<html><head><title>제목 &amp; 부제</title>
          <link rel=canonical href="/a"><meta name=robots content="noindex">
          </head><body><nav><a href="/menu">메뉴</a></nav><p>본문<script>var x</script></p>
          <a href="/b">링크 <b>글자</b></a><a rel=nofollow href="/c">광고</a></body></html>""")
        self.assertEqual((page.title, page.canonical), ("제목 & 부제", "/a"))
        self.assertTrue(page.noindex)
        self.assertEqual(page.links, [("/menu", "메뉴"), ("/b", "링크 글자")])
        self.assertNotIn("var x", page.text)
        self.assertNotIn("메뉴", page.text)

    def test_skips_nested_navigation_role(self):
        page = Page('<div role=navigation>a<div>b</div>c</div><div>본문</div>')
        self.assertEqual(page.text, "본문")

    def test_boilerplate_is_dropped_unless_it_is_everything(self):
        self.assertEqual(Page("<header>메뉴 검색</header><p>본문</p>").text, "본문")
        self.assertEqual(Page("<form>본문<script>x</script></form>").text, "본문")


class CrawlerTest(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(normalize_url("HTTP://Ex.com:80/가?utm_source=x&b=1#top"),
                         "http://ex.com/%EA%B0%80?b=1")
        self.assertEqual(normalize_url("../b", "https://ex.com/a/c"), "https://ex.com/b")
        self.assertIsNone(normalize_url("javascript:alert(1)"))
        self.assertIsNone(normalize_url("http://ex.com:bad/"))

    def test_private_addresses_are_refused(self):
        for url in ("http://127.0.0.1/", "http://10.0.0.1/", "http://169.254.169.254/",
                    "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                check_public(url)

    def crawl(self, site, **options):
        def fetch(url):
            if url not in site:
                raise urllib.error.HTTPError(url, 404, "", {}, None)
            if isinstance(site[url], int):
                raise urllib.error.HTTPError(url, site[url], "", {}, None)
            fetched.append(url)
            return url, "text/html", site[url]

        fetched, store = [], Store(":memory:")
        self.addCleanup(store.close)
        Crawler(store, fetch=fetch, sleep=lambda s: None, log=lambda m: None,
                **options).run(["https://a.com/"], 10)
        return fetched, {p["url"] for p in store.pages()}, store

    def test_respects_robots_hosts_and_noindex(self):
        _, saved, _ = self.crawl({
            "https://a.com/robots.txt": "User-agent: *\nDisallow: /private",
            "https://a.com/": '<a href="/ok">1</a><a href="/private/x">2</a>'
                              '<a href="https://b.com/">3</a><a href="/hidden">4</a>',
            "https://a.com/ok": "ok", "https://a.com/private/x": "no",
            "https://b.com/": "no", "https://a.com/hidden": "<meta name=robots content=noindex>",
        }, hosts=["a.com"])
        self.assertEqual(saved, {"https://a.com/", "https://a.com/ok"})

    def test_other_hosts_stay_queued_and_hosts_alternate(self):
        site = {f"https://{h}.com/{p}": '<a href="/1">1</a><a href="/2">2</a>'
                for h in "ab" for p in ("", "1", "2")}
        store, order, clock = Store(":memory:"), [], iter(range(1000))
        self.addCleanup(store.close)
        store.enqueue("https://later.com/", 0)

        def fetch(url):
            if url.endswith("robots.txt"):
                raise urllib.error.HTTPError(url, 404, "", {}, None)
            order.append(url[8])
            return url, "text/html", site[url]

        with unittest.mock.patch("engine.crawler.time.monotonic", lambda: next(clock)):
            Crawler(store, delay=0, hosts=["a.com", "b.com"], fetch=fetch, sleep=lambda s: None,
                    log=lambda m: None).run(["https://a.com/", "https://b.com/"], 6)
        self.assertEqual("".join(order), "ababab")
        self.assertEqual([r["url"] for r in store.queued()], ["https://later.com/"])

    def test_canonical_is_stored_once(self):
        _, saved, store = self.crawl({
            "https://a.com/": '<a href="/x?v=1">1</a><a href="/x">2</a>',
            "https://a.com/x?v=1": '<link rel=canonical href="/x">문서',
            "https://a.com/x": "문서"})
        self.assertEqual(saved, {"https://a.com/", "https://a.com/x"})
        self.assertEqual({l["dst"] for l in store.links()}, {"https://a.com/x"})

    def test_unavailable_robots_blocks_and_429_keeps_queue(self):
        self.assertEqual(self.crawl({"https://a.com/robots.txt": 503,
                                     "https://a.com/": "x"})[1], set())
        _, saved, store = self.crawl({"https://a.com/": 429})
        self.assertEqual(saved, set())
        self.assertEqual([r["url"] for r in store.queued()], ["https://a.com/"])


class IndexPartsTest(unittest.TestCase):
    def test_title_suffix_needs_repetition(self):
        pages = [(f"https://a.com/{i}", f"문서{i} - 사이트") for i in range(3)]
        self.assertEqual(title_suffixes(pages), {"a.com": " - 사이트"})
        self.assertEqual(title_suffixes(pages[:2]), {})
        nested = [(f"https://b.com/{i}", f"글{i} - 소식 | 기관") for i in range(3)]
        self.assertEqual(title_suffixes(nested), {"b.com": " - 소식 | 기관"})

    def test_lines_repeated_across_a_site_are_removed(self):
        pages = [(f"https://a.com/{i}", f"본문{i}\n많이 본 기사") for i in range(6)]
        self.assertEqual(repeated_lines(pages), {"a.com": {"많이 본 기사"}})
        self.assertEqual(repeated_lines(pages[:4]), {"a.com": set()})

    def test_listing_pages_are_not_indexed(self):
        self.assertGreater(Page("<a href=/1>첫 글 제목</a><a href=/2>둘째 글</a>").link_density, 0.9)
        self.assertLess(Page("<p>긴 본문 글입니다 <a href=/1>링크</a>").link_density, 0.5)
        with tempfile.TemporaryDirectory() as root:
            store = Store(":memory:")
            self.addCleanup(store.close)
            store.save_page("https://a.com/", "목록", "글 글", link_density=0.95)
            store.save_page("https://a.com/1", "글", "본문", link_density=0.1)
            stats = build(store, root)
            self.assertEqual((stats["docs"], stats["listings"]), (1, 1))

    def test_reparse_uses_saved_html(self):
        store = Store(":memory:")
        self.addCleanup(store.close)
        store.save_page("https://a.com/", "옛 제목", "옛 본문", html="<title>새</title><p>본문")
        store.reparse()
        self.assertEqual([p["title"] + p["text"] for p in store.pages()], ["새본문"])

    def test_postings_roundtrip(self):
        postings = {0: {0: [0], 2: [1, 5, 300]}, 7: {1: [2]}, 1000: {2: [70000]}}
        self.assertEqual(decode_postings(encode_postings(postings)), postings)

    def test_pagerank(self):
        ranks = pagerank([{2}, {2}, {0}, set()])
        self.assertAlmostEqual(sum(ranks), 1)
        self.assertEqual(max(range(4), key=ranks.__getitem__), 2)

    def test_near_duplicate(self):
        finder = DuplicateFinder()
        text = [f"단어{i}" for i in range(400)]
        self.assertIsNone(finder.add(1, text))
        self.assertEqual(finder.add(2, text[:-1]), 1)
        self.assertIsNone(finder.add(3, [f"다른{i}" for i in range(400)]))


PAGES = [
    ("https://blog.example.com/engine", "검색엔진의 구조", "검색엔진은 크롤러와 색인기로 나뉜다. 역색인이 핵심이다.", ""),
    ("https://blog.example.com/rank", "랭킹 알고리즘", "검색 결과를 정렬한다. 자동차 엔진과는 관계가 없다.", ""),
    ("https://car.example.com/engine", "자동차 엔진", "엔진은 연료를 태워 자동차를 움직인다.", ""),
    ("https://food.example.com/kimchi", "김치찌개", "김치를 볶고 물을 넣어 끓인다.", "2020-01-01"),
    ("https://food.example.com/new", "새 김치", "김치를 새로 담갔다.", "2999-01-01"),
    ("https://copy.example.com/engine", "퍼온 글", "검색엔진은 크롤러와 색인기로 나뉜다. 역색인이 핵심이다.", ""),
]


class SearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.factory = staticmethod(lambda: Store(cls.root / "store.db"))
        store = cls.factory()
        for url, title, text, published in PAGES:
            links = [("https://food.example.com/kimchi", "얼큰한 국물")] if "car" in url else []
            store.save_page(url, title, text, published, links=links)
        cls.stats = build(store, cls.root / "index")
        store.close()
        cls.engine = SearchEngine(Index(cls.root / "index"), cls.factory)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def urls(self, q):
        return [r["url"].split("//")[1] for r in self.engine.search(q)["results"]]

    def test_josa_variation_matches(self):
        self.assertEqual(self.urls("역색인을"), ["blog.example.com/engine"])

    def test_compound_part_matches_below_exact(self):
        urls = self.urls("엔진")
        self.assertEqual(urls[0], "car.example.com/engine")
        self.assertIn("blog.example.com/engine", urls)

    def test_joined_query_matches_spaced_text(self):
        self.assertEqual(self.urls("검색결과"), ["blog.example.com/rank"])
        top = self.engine.search("자동차엔진")["results"][0]
        self.assertEqual(top["signals"]["title_exact"], 3.0)

    def test_phrase_exclusion_and_site(self):
        self.assertEqual(set(self.urls('"자동차 엔진"')),
                         {"car.example.com/engine", "blog.example.com/rank"})
        self.assertEqual(self.urls('"연료를 자동차를"'), [])  # 둘 다 있지만 떨어져 있다
        self.assertNotIn("car.example.com/engine", self.urls("엔진 -연료"))
        self.assertEqual(self.urls("엔진 site:car.example.com"), ["car.example.com/engine"])

    def test_excluded_only_matches_nothing(self):
        self.assertEqual(self.urls("-엔진"), [])

    def test_anchor_text_finds_target(self):
        self.assertEqual(self.urls("얼큰한 국물"), ["food.example.com/kimchi"])

    def test_duplicates_are_collapsed(self):
        self.assertEqual(self.stats["duplicates"], 1)

    def test_freshness_only_when_wanted(self):
        self.assertEqual(self.urls("최신 김치")[0], "food.example.com/new")
        self.assertFalse(self.engine.search("김치")["wants_fresh"])
        self.assertFalse(parse("in:news 김치").wants_fresh)

    def test_missing_words_reported_and_suggest(self):
        self.assertEqual(self.engine.search("김치 우주선")["missing"], ["우주선"])
        self.assertEqual(self.engine.suggest("검색"), ["검색엔진의 구조"])

    def test_spelling_is_applied_only_when_safe(self):
        found = self.engine.search("rlacl")  # 김치
        self.assertEqual((found["corrected"], found["total"]), ("김치", 2))
        self.assertEqual(self.engine.search("rlacl", exact=True)["total"], 0)
        # 짧은 단어의 오타는 다른 정상 단어일 수 있어 결과가 없어도 제안만 한다.
        found = self.engine.search("김처")
        self.assertEqual((found["total"], found["suggestion"]), (0, "김치"))
        # 다른 단어로 결과가 있으면 바꾸지 않고 제안한다.
        found = self.engine.search("김치 자동처")
        self.assertIsNone(found["corrected"])
        self.assertEqual(found["suggestion"], "김치 자동차")

    def test_clicks_change_ranking_through_the_server(self):
        log = FeedbackLog(":memory:")
        self.addCleanup(log.close)
        app = App(self.root / "index", self.factory, log)
        server = make_server(app, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def call(path, body=None, headers={"X-Search-UI": "1"}):
            data = json.dumps(body).encode() if body is not None else None
            with urllib.request.urlopen(urllib.request.Request(base + path, data, headers)) as r:
                return json.load(r)

        path = f"/api/search?q={quote('김치')}"
        try:
            self.assertNotIn("search_id", call(path, headers={}))
            second = call(path)["results"][1]["url"]
            for _ in range(20):
                sid = call(path)["search_id"]
                self.assertTrue(call("/api/click", {"search_id": sid, "url": second})["saved"])
            log.stats(0)
            self.assertEqual(call(path)["results"][0]["url"], second)
            for body, headers in (({"url": second}, {"X-Search-UI": "1"}), ([], {"X-Search-UI": "1"}),
                                  ({"search_id": "x", "url": "y"}, {})):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    call("/api/click", body, headers)
                self.assertEqual(caught.exception.code, 400)
                caught.exception.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_server(self):
        server = make_server(App(self.root / "index", self.factory), port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urllib.request.urlopen(f"{base}/api/search?q={quote('김치')}") as r:
                self.assertEqual(json.load(r)["total"], 2)
            with urllib.request.urlopen(base + "/") as r:
                self.assertIn(b"<form", r.read())
            for path, code in (("/api/search?q=a&limit=x", 400), ("/api/graph?q=(", 400),
                               ("/../README.md", 404)):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(base + path)
                self.assertEqual(caught.exception.code, code)
                caught.exception.close()
        finally:
            server.shutdown()
            server.server_close()


class SemanticTest(unittest.TestCase):
    @staticmethod
    def postings(texts, field=2):
        result = {}
        for doc, text in enumerate(texts):
            for pos, word in enumerate(text.split()):
                result.setdefault(word, {}).setdefault(doc, {}).setdefault(field, []).append(pos)
        return result

    def test_words_in_the_same_context_become_close(self):
        terms, vectors, _ = semantic.train(self.postings([
            "자동차 바퀴 도로", "승용차 바퀴 도로", "자동차 도로 운전", "승용차 운전 바퀴",
            "김치 배추 양념", "김치 배추 소금", "배추 양념 소금", "김치 양념 소금"]), 8, dims=2)
        v = {t: semantic.unit(x) for t, x in zip(terms, vectors)}
        self.assertGreater(semantic.dot(v["자동차"], v["승용차"]), 0.9)
        self.assertLess(semantic.dot(v["자동차"], v["김치"]), 0.3)

    def test_anchor_text_is_not_used_for_training(self):
        self.assertEqual(semantic.train(self.postings(["가 나", "가 다", "나 다", "라"], 1), 4)[0], [])

    def test_semantic_candidates_obey_filters(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(":memory:")
            self.addCleanup(store.close)
            # 문서 12개는 4차원이 되므로 주제도 4개로 맞춘다.
            topics = [("자동차", "승용차", "바퀴 운전 주행 연료"), ("김치", "깍두기", "배추 양념 소금 발효"),
                      ("축구", "풋살", "선수 경기 심판 득점"), ("바둑", "장기", "대국 기사 승부 수읽기")]
            texts = [f"{names} {context}" for a, b, context in topics
                     for names in (a, f"{a} {b}", b)]
            for i, text in enumerate(texts):
                store.save_page(f"https://s{i}.com/", f"문서{i}", text)
            build(store, root)
            engine = SearchEngine(Index(root), weights={"nprobe": 99})

            def found(q):
                return {r["source"] for r in engine.search(q)["results"]}

            # s2에는 '자동차'가 없지만 문맥이 같아서 찾는다.
            self.assertEqual(found("자동차"), {"s0.com", "s1.com", "s2.com"})
            self.assertEqual(found("자동차 -승용차"), {"s0.com"})
            self.assertEqual(found("자동차 site:s2.com"), {"s2.com"})


class SpellTest(unittest.TestCase):
    checker = SpellChecker({"검색": 50, "검색엔진": 20, "google": 30, "데이터": 40, "데이트": 3,
                            "희귀어": 1})

    def test_keys(self):
        self.assertEqual(keys("검색"), "rjator")
        self.assertEqual(keys("값의"), "rkqtdml")
        self.assertEqual(keys("ㅎㅐㅐ힏"), "google")

    def test_layout_and_typos(self):
        for typed, wanted in (("rjator", "검색"), ("검섹", "검색"), ("검색앤진", "검색엔진"),
                              ("goggle", "google"), ("googel", "google"), ("우주선", None),
                              ("희귀아", None), ("ㄱ", None)):
            self.assertEqual(self.checker.correct(typed), wanted, typed)
        self.assertEqual(self.checker.fix_layout("해ㅐ힏 검색ㅋㅋ"), "google 검색ㅋㅋ")

    def test_pruned_search_equals_brute_force(self):
        def distance(a, b):
            rows = [list(range(len(b) + 1))]
            for depth in range(len(a)):
                rows.append(SpellChecker._row(rows, a, depth, b))
            return rows[-1][-1]
        rng = random.Random(3)
        words = {"".join(rng.choices("asdf", k=rng.randint(2, 7))): 2 for _ in range(300)}
        checker = SpellChecker(words)
        for _ in range(30):
            typed = "".join(rng.choices("asdf", k=5))
            self.assertEqual(dict(checker._within(typed, 1)),
                             {w: d for w in checker.sorted if (d := distance(w, typed)) <= 1})


class BlendTest(unittest.TestCase):
    ranked = [("k1", 10), ("k2", 9), ("b1", 8), ("n1", 7), ("b2", 6), ("w1", 1)]
    names = {"k": "knowledge", "b": "blog", "n": "news", "w": "web"}

    def order(self, query, **options):
        blocks = blend.arrange(self.ranked, lambda d: self.names[d[0]], query, **options)
        return [b["collection"] for b in blocks]

    def test_relevance_intent_and_clicks_decide_the_order(self):
        self.assertEqual(self.order("검색"), ["knowledge", "blog"])  # 약한 영역은 뺀다
        self.assertEqual(self.order("검색 뉴스")[0], "news")
        self.assertEqual(self.order("검색 도입 후기")[0], "blog")
        self.assertEqual(self.order("검색", lift=lambda c: c == "blog")[0], "blog")
        self.assertEqual(blend.arrange([], None, "x"), [])


class FeedbackTest(unittest.TestCase):
    def test_position_bias_is_removed(self):
        stats = Stats(eta=1.0)
        stats.add("q", "top", "s", 1, views=100, clicks=30)
        stats.add("q", "low", "s", 5, views=100, clicks=20)  # 덜 눌렸지만 훨씬 덜 보였다
        self.assertGreater(stats.query_lift("q", "low"), stats.query_lift("q", "top"))
        self.assertEqual(stats.source_lift("s"), 0)  # 출처가 하나면 비교할 대상이 없다
        self.assertEqual(Stats().query_lift("q", "x"), 0)

    def test_only_shown_results_are_counted_once(self):
        log = FeedbackLog(":memory:")
        self.addCleanup(log.close)
        sid = log.shown("검색엔진을", [{"url": "u1", "source": "s"}, {"url": "u2", "source": "s"}])
        self.assertFalse(log.clicked(sid, "https://attacker.example/"))
        self.assertFalse(log.clicked("없는 id", "u2"))
        self.assertTrue(log.clicked(sid, "u2"))
        self.assertFalse(log.clicked(sid, "u2"))
        self.assertGreater(log.stats(0).query_lift(query_key("검색 엔진"), "u2"), 0)


class HelpersTest(unittest.TestCase):
    def test_empty_index(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(":memory:")
            self.addCleanup(store.close)
            build(store, root)
            self.assertEqual(SearchEngine(Index(root)).search("아무거나")["results"], [])

    def test_snippet_keeps_text_intact(self):
        parts = snippet("가나다 " * 100 + "검색엔진을 만든다", ["검색엔진"])
        self.assertIn(["검색엔진", True], parts)

    def test_freshness_and_parse(self):
        self.assertEqual(freshness("날짜 아님"), 0)
        self.assertGreater(freshness("2999-01-01T00:00:00Z"), 0.99)
        self.assertEqual(parse('-"가 나" 다').excluded, [["가", "나"]])


class GraphTest(unittest.TestCase):
    def test_weak_and_matches_figure_4_of_the_paper(self):
        """friend:3이 아닌 결과를 2건까지만 허용하면 62는 빠진다."""
        g = GraphIndex()
        for key, id in ((100, 20), (90, 7), (80, 88), (70, 62), (60, 64)):
            g.add_entity(id, key)
            g.add("melanie", id)
            g.add("marshall", id)
        for id in (7, 64):
            g.add("friend:3", id)
        self.assertEqual(g.search(
            "(weak-and (term friend:3 :optional-hits 2) (term melanie) (term mars*))"),
            [20, 7, 88, 64])

    def test_strong_or_reserves_a_share(self):
        g = GraphIndex()
        for id in range(1, 21):
            g.add_entity(id, 100 - id)
            g.add("all", id)
        g.add("rare", 19)
        g.add("rare", 20)
        self.assertEqual(g.search("(strong-or all (term rare :optional-weight 0.4))", 5),
                         [1, 2, 3, 19, 20])

    def test_set_operators_and_apply(self):
        g = demo_graph()
        self.assertEqual(g.search("(and friend:1 friend:3)"), [2])
        friends_of_friends = g.search("(difference (apply friend: friend:1) friend:1 name:하늘)")
        self.assertEqual(set(friends_of_friends), {4, 5, 6})

    def test_bad_queries(self):
        for q in ("", "(", ")", "(and a", "(nope a)", "(and)", "()", "a b",
                  "(or (term a :optional-weight 9))", "(apply x)", "(" * 5000):
            with self.assertRaises(ValueError, msg=q[:20]):
                demo_graph().search(q)


if __name__ == "__main__":
    unittest.main()
