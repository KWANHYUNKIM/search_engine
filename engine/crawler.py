"""크롤러: robots.txt와 요청 간격을 지키며 너비 우선으로 페이지를 모은다."""
import ipaddress
import re
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from .html import Page

USER_AGENT = "LearningSearchBot/0.1"
MAX_BYTES = 3_000_000
TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid)$")


def normalize_url(url, base=""):
    """같은 페이지를 가리키는 여러 표기를 하나로 합친다. 수집 대상이 아니면 None."""
    try:
        p = urlsplit(urljoin(base, url.strip()))
        port = p.port
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    host = p.hostname.lower()
    if port and port != {"http": 80, "https": 443}[p.scheme]:
        host += f":{port}"
    path = quote(p.path or "/", safe="/%:@!$&'()*+,;=~-._")
    path = re.sub(r"%[0-9a-fA-F]{2}", lambda m: m.group().upper(), path)
    query = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                       if not TRACKING.match(k)])
    return urlunsplit((p.scheme, host, path, query, ""))


def check_public(url):
    """외부 페이지의 링크가 내부망을 찌르지 못하게 공인 IP만 허용한다(SSRF 방지).

    확인과 접속 사이에 DNS 응답이 바뀌는 공격(DNS rebinding)까지는 막지 못한다.
    """
    p = urlsplit(url)
    if p.scheme not in ("http", "https"):
        raise ValueError(f"허용하지 않는 주소: {url}")
    for info in socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError(f"내부 주소는 수집하지 않음: {url}")


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect)


def fetch(url):
    """(최종 URL, content-type, 본문 문자열)"""
    check_public(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with _opener.open(request, timeout=15) as response:
        body = response.read(MAX_BYTES)
        charset = response.headers.get_content_charset()
        if not charset:
            m = re.search(rb"charset=[\"']?([\w-]+)", body[:2048])
            charset = m.group(1).decode() if m else "utf-8"
        try:
            text = body.decode(charset, "replace")
        except LookupError:
            text = body.decode("utf-8", "replace")
        return response.geturl(), response.headers.get_content_type(), text


class Crawler:
    def __init__(self, store, delay=1.0, max_depth=3, hosts=(), exclude=None,
                 fetch=fetch, sleep=time.sleep, log=print):
        self.store, self.delay, self.max_depth = store, delay, max_depth
        self.hosts = set(hosts)
        self.exclude = re.compile(exclude) if exclude else None
        self.fetch, self.sleep, self.log = fetch, sleep, log
        self.robots, self.last_hit, self.blocked = {}, {}, set()

    def allowed(self, url):
        if self.hosts and urlsplit(url).netloc not in self.hosts:
            return False
        return not (self.exclude and self.exclude.search(unquote(url)))

    def _robots(self, url):
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self.robots:
            parser = RobotFileParser()
            try:
                self._wait(p.netloc, self.delay)
                parser.parse(self.fetch(origin + "/robots.txt")[2].splitlines())
            except urllib.error.HTTPError as e:
                e.close()
                # 404 등은 '제한 없음', 인증 요구·과부하·서버 오류는 '전부 금지'로 본다.
                closed = e.code in (401, 403, 429) or e.code >= 500
                parser.parse(["User-agent: *", "Disallow: /" if closed else "Allow: /"])
            except (OSError, ValueError):
                parser.parse(["User-agent: *", "Disallow: /"])
            self.robots[origin] = parser
        return self.robots[origin]

    def _wait(self, host, delay):
        remaining = self.last_hit.get(host, 0) + delay - time.monotonic()
        if remaining > 0:
            self.sleep(remaining)
        self.last_hit[host] = time.monotonic()

    def run(self, seeds, limit):
        """새 페이지를 최대 limit개 저장한다. 중단해도 frontier가 남아 이어서 할 수 있다."""
        for seed in seeds:
            if url := normalize_url(seed):
                self.store.enqueue(url, 0)
        saved = 0
        while saved < limit:
            row = self._next()
            if row is None:
                break
            status = self._visit(row["url"], row["depth"])
            self.store.mark(row["url"], status)
            self.store.db.commit()
            if status == "done":
                saved += 1
                self.log(f"[{saved}/{limit}] {unquote(row['url'])}")
        return saved

    def _next(self):
        """가장 오래 쉬게 한 호스트의 다음 URL. 여러 사이트를 번갈아 방문하면 기다림이 준다.

        이번에 허용하지 않은 호스트의 URL은 다음 실행을 위해 대기 상태로 남겨 둔다.
        """
        first = {}
        for row in self.store.queued():
            host = urlsplit(row["url"]).netloc
            if host not in self.blocked and (not self.hosts or host in self.hosts):
                first.setdefault(host, row)
        return first[min(first, key=lambda h: self.last_hit.get(h, 0))] if first else None

    def _visit(self, url, depth):
        host = urlsplit(url).netloc
        if not self.allowed(url):
            return "skipped"
        robots = self._robots(url)
        if not robots.can_fetch(USER_AGENT, url):
            return "robots"
        self._wait(host, max(self.delay, float(robots.crawl_delay(USER_AGENT) or 0)))
        try:
            final, content_type, body = self.fetch(url)
        except urllib.error.HTTPError as e:
            e.close()
            if e.code in (429, 503):  # 서버가 쉬라고 하면 이번 실행에서는 더 요청하지 않는다.
                self.blocked.add(host)
                self.log(f"{host}: HTTP {e.code}, 이번 실행에서 제외")
                return "queued"
            return f"http-{e.code}"
        except (OSError, ValueError) as e:
            self.log(f"실패 {url}: {e}")
            return "error"
        if content_type not in ("text/html", "application/xhtml+xml"):
            return "not-html"

        final = normalize_url(final) or url
        page = Page(body)
        target = final
        if page.canonical:
            canonical = normalize_url(page.canonical, final)
            # 다른 사이트를 canonical로 지목하는 것은 믿지 않는다.
            if canonical and urlsplit(canonical).netloc == urlsplit(final).netloc:
                target = canonical
        if not self.allowed(target):
            return "skipped"
        if target != url and not self._robots(target).can_fetch(USER_AGENT, target):
            return "robots"
        self.store.alias(url, target)
        self.store.alias(final, target)

        links = []
        if not page.nofollow:
            for href, anchor in page.links:
                link = normalize_url(href, final)
                if link and link != target and self.allowed(link):
                    links.append((link, anchor))
                    if depth < self.max_depth:
                        self.store.enqueue(link, depth + 1)
        if page.noindex:
            return "noindex"
        self.store.save_page(target, page.title or target, page.text, page.published,
                             time.time(), links, body, page.link_density)
        if target != url:
            self.store.enqueue(target, depth)
            self.store.mark(target, "canonical")
        return "done"
