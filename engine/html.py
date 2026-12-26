"""HTML에서 본문, 메타데이터, 링크(앵커 텍스트 포함)를 뽑는다."""
import re
from html.parser import HTMLParser

INVISIBLE = {"script", "style", "noscript", "template", "svg"}
# 메뉴, 언어 목록, 검색창처럼 모든 페이지에 반복되는 부분. 제목은 <title>에서 따로 얻는다.
BOILERPLATE = {"nav", "header", "footer", "aside", "form", "button"}
# 구조화 데이터(JSON-LD)에 적힌 발행일
JSON_LD_DATE = re.compile(r'"datePublished"\s*:\s*"([^"]{4,40})"')

BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
         "section", "article", "ul", "ol", "table", "blockquote", "pre", "dd", "dt"}


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.title = self.canonical = self.published = ""
        self.noindex = self.nofollow = False
        self.links = []  # (href, anchor text)
        self._text, self._all_text, self._title = [], [], []
        self._linked = 0
        self._skip, self._in_title, self._link = [], False, None
        self.feed(source)
        self.close()
        self._end_link()
        self.title = _squash("".join(self._title)) or self.title
        if not self.published and (m := JSON_LD_DATE.search(source)):
            self.published = m.group(1)
        # 본문 전체를 <header>나 <form>으로 감싼 사이트에서는 거르지 않은 글을 쓴다.
        self.text = _lines(self._text) or _lines(self._all_text)
        # 본문 글자 중 링크의 비율. 글 목록 페이지는 거의 전부가 링크다.
        self.link_density = min(1.0, self._linked / (len("".join(self.text.split())) or 1))

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            self._meta(a)
        elif tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical = a.get("href", "")
        elif tag == "title" and not self._skip and not self._title:
            self._in_title = True
        elif tag == "time" and not self.published:
            self.published = a.get("datetime", "")
        # 건너뛰는 요소 안에 같은 태그가 중첩되면 함께 세어야 끝나는 지점을 맞출 수 있다.
        if tag in INVISIBLE or tag in BOILERPLATE or a.get("role") == "navigation" or tag in self._skip:
            self._skip.append(tag)
        elif tag == "a" and a.get("href"):
            self._end_link()
            if "nofollow" not in a.get("rel", "").lower().split():
                self._link = (a["href"], [])
        if tag in BLOCK:
            self._text.append("\n")
            self._all_text.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "a":
            self._end_link()
        if tag in self._skip:
            while self._skip.pop() != tag:
                pass
        if tag in BLOCK:
            self._text.append("\n")
            self._all_text.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self._title.append(data)
            return
        if self._link:
            self._link[1].append(data)
        if not self._skip:
            self._text.append(data)
            if self._link:
                self._linked += len("".join(data.split()))
        if not INVISIBLE.intersection(self._skip):
            self._all_text.append(data)

    def _end_link(self):
        if self._link:
            self.links.append((self._link[0], _squash("".join(self._link[1]))))
        self._link = None

    def _meta(self, a):
        name = (a.get("name") or a.get("property", "")).lower()
        content = a.get("content", "")
        if name == "robots":
            rules = content.lower()
            self.noindex |= "noindex" in rules or "none" in rules
            self.nofollow |= "nofollow" in rules or "none" in rules
        elif name in ("article:published_time", "date", "pubdate"):
            self.published = content
        elif name == "og:title":
            self.title = _squash(content)


def _lines(parts):
    lines = (_squash(line) for line in "".join(parts).split("\n"))
    return "\n".join(line for line in lines if line)


def _squash(text):
    return re.sub(r"\s+", " ", text).strip()
