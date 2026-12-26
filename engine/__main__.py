"""명령줄 도구: python3 -m engine <crawl|index|search|serve|eval|simulate|graph>"""
import argparse
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .crawler import Crawler, normalize_url
from .evaluate import ABLATIONS, evaluate, evaluate_blocks, evaluate_spelling, known_items, simulate
from .feedback import FeedbackLog
from .graph import demo_graph
from .index import Index, build
from .search import SearchEngine
from .server import App, make_server
from .store import Store


def main():
    parser = argparse.ArgumentParser(prog="engine", description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"), help="데이터 폴더")
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("crawl", help="웹 페이지 수집")
    c.add_argument("seeds", nargs="*", help="시작 URL (이어서 수집할 때는 생략)")
    c.add_argument("--limit", type=int, default=50)
    c.add_argument("--depth", type=int, default=3)
    c.add_argument("--delay", type=float, default=1.0, help="같은 호스트 요청 간격(초)")
    c.add_argument("--host", action="append", default=[],
                   help="수집을 허용할 호스트 (기본: 시작 URL의 호스트)")
    c.add_argument("--exclude", help="제외할 URL 정규식")
    i = commands.add_parser("index", help="수집한 페이지로 색인 생성")
    i.add_argument("--reparse", action="store_true", help="저장된 원본 HTML에서 본문을 다시 추출")
    s = commands.add_parser("search", help="검색")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--exact", action="store_true", help="오타를 교정하지 않음")
    v = commands.add_parser("serve", help="웹 서버 실행")
    v.add_argument("--port", type=int, default=8000)
    v.add_argument("--no-log", action="store_true", help="검색과 클릭을 기록하지 않음")
    commands.add_parser("simulate", help="가상 사용자로 클릭 신호의 위치 편향 보정을 검증")
    e = commands.add_parser("eval", help="신호별 랭킹 평가")
    e.add_argument("--sample", type=int, default=200)
    g = commands.add_parser("graph", help="예시 소셜 그래프에 Unicorn 질의")
    g.add_argument("query")
    args = parser.parse_args()

    if args.command == "graph":
        graph = demo_graph()
        try:
            ids = graph.search(args.query)
        except ValueError as error:
            parser.error(str(error))
        for i in ids:
            print(i, graph.entities[i]["name"])
        return

    args.data.mkdir(parents=True, exist_ok=True)
    db, index_root = args.data / "store.db", args.data / "index"
    if args.command == "crawl":
        store = Store(db)
        hosts = args.host or [urlsplit(u).netloc for u in map(normalize_url, args.seeds) if u]
        if not hosts:
            parser.error("시작 URL이나 --host가 필요합니다")
        try:
            n = Crawler(store, args.delay, args.depth, hosts, args.exclude).run(
                args.seeds, args.limit)
            print(f"{n}개 저장, 전체 {store.page_count()}개")
        except KeyboardInterrupt:
            print("\n중단했습니다. 같은 --host로 다시 실행하면 이어서 수집합니다.")
        finally:
            store.close()
        return
    if args.command == "index":
        store = Store(db)
        if args.reparse:
            store.reparse()
        for key, value in build(store, index_root).items():
            print(f"{key:>15}: {value}")
        store.close()
        return

    if not (index_root / "CURRENT").exists():
        parser.error("색인이 없습니다. 먼저 'crawl'과 'index'를 실행하세요.")
    if args.command == "search":
        engine = SearchEngine(Index(index_root), lambda: Store(db))
        found = engine.search(args.query, args.limit, exact=args.exact)
        if found["corrected"]:
            print(f"'{found['corrected']}'(으)로 검색했습니다. 원래대로: --exact")
        if found["suggestion"]:
            print(f"혹시 이것을 찾으셨나요? {found['suggestion']}")
        print(f"{found['total']}건")
        for rank, r in enumerate(found["results"], 1):
            print(f"\n{rank}. {r['title']}  [{r['score']}]\n   {unquote(r['url'])}")
            print("   " + "".join(f"\033[1m{t}\033[0m" if hit else t for t, hit in r["snippet"]))
            print("   " + "  ".join(f"{k}={v}" for k, v in r["signals"].items()))
    elif args.command == "serve":
        log = None if args.no_log else FeedbackLog(args.data / "feedback.db")
        server = make_server(App(index_root, lambda: Store(db), log), args.port)
        print(f"http://127.0.0.1:{args.port}  (종료: Ctrl+C)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    elif args.command == "simulate":
        store, index = Store(db), Index(index_root)
        items = known_items(index, store, 150)
        store.close()
        print("실제 사용자가 아닌 가상 클릭 결과입니다.\n  MRR@10  설정")
        for name, mrr in simulate(index_root, items):
            print(f"{mrr:8.4f}  {name}")
    elif args.command == "eval":
        store, index = Store(db), Index(index_root)
        items = known_items(index, store, args.sample)
        store.close()
        print(f"질의 {len(items)}개\n{'MRR@10':>8} {'Recall@10':>10}  설정")
        for name, weights in ABLATIONS.items():
            m = evaluate(index, items, weights)
            print(f"{m['MRR@10']:8.4f} {m['Recall@10']:10.4f}  {name}")
        print("\n통합검색")
        for name, value in evaluate_blocks(index, items).items():
            print(f"{value:8.4f}  {name}")
        print("\n오타 교정 (만들어 낸 오타)")
        for name, value in evaluate_spelling(SearchEngine(index).spell, 500).items():
            print(f"{value:8.1%}  {name}")


if __name__ == "__main__":
    main()
