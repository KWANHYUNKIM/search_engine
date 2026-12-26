"""검색 API와 웹 화면."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .graph import demo_graph
from .index import Index
from .search import SearchEngine

WEB = Path(__file__).resolve().parent.parent / "web"
STATIC = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}
MAX_QUERY = 200


class App:
    def __init__(self, index_root, store_factory, feedback=None):
        self.root, self.store_factory = Path(index_root), store_factory
        self.feedback = feedback  # FeedbackLog. None이면 기록도 반영도 하지 않는다.
        self.graph, self.lock = demo_graph(), threading.Lock()
        self.generation = self.engine = None

    def current(self):
        """새 색인이 만들어졌으면 서버를 끄지 않고 갈아탄다."""
        with self.lock:
            generation = (self.root / "CURRENT").read_text().strip()
            if generation != self.generation:
                self.engine = SearchEngine(
                    Index(self.root), self.store_factory,
                    feedback=self.feedback and self.feedback.stats)
                self.generation = generation
            return self.engine

    def api(self, path, params, log=False):
        def get(name, default=""):
            return params.get(name, [default])[0]

        q = get("q")[:MAX_QUERY]
        if path == "/api/search":
            limit = max(1, min(int(get("limit", "10")), 50))
            offset = max(0, min(int(get("offset", "0")), 1000))
            found = self.current().search(q, limit, offset, exact=get("exact") == "1",
                                          blocks=get("blocks") == "1")
            if log and self.feedback and found["results"]:
                found["search_id"] = self.feedback.shown(
                    found["corrected"] or q, found["results"], offset)
            return found
        if path == "/api/suggest":
            return self.current().suggest(q)
        if path == "/api/stats":
            return self.current().index.stats
        if path == "/api/graph":
            with self.lock:
                ids = self.graph.search(q)
            return [{"id": i, **self.graph.entities[i]} for i in ids]
        return None


def make_server(app, port=8000, host="127.0.0.1"):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path in STATIC:
                name, mime = STATIC[url.path]
                return self._send(200, mime, (WEB / name).read_bytes())
            try:
                # 다른 사이트는 사용자 정의 헤더를 붙일 수 없으므로 우리 화면의 검색만 기록된다.
                result = app.api(url.path, parse_qs(url.query),
                                 log=self.headers.get("X-Search-UI") == "1")
                status = 200 if result is not None else 404
            except ValueError as e:
                status, result = 400, {"error": str(e)}
            except Exception as e:
                self.log_error("%r", e)
                status, result = 500, {"error": "서버 오류"}
            self._send(status, "application/json",
                       json.dumps(result, ensure_ascii=False).encode())

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", 0))
                if (self.path != "/api/click" or self.headers.get("X-Search-UI") != "1"
                        or not 0 < length <= 10_000):
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                search_id, target = body["search_id"], body["url"]
                if not (isinstance(search_id, str) and isinstance(target, str)):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                self.close_connection = True
                return self._send(400, "application/json", b'{"error": "bad request"}')
            saved = bool(app.feedback and app.feedback.clicked(search_id, target))
            self._send(200, "application/json", json.dumps({"saved": saved}).encode())

        def _send(self, status, mime, body):
            self.send_response(status)
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'")
            self.end_headers()
            self.wfile.write(body)

        def log_request(self, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)
