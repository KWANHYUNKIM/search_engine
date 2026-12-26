"""HTML에서 본문, 메타데이터, 링크(앵커 텍스트 포함)를 뽑는다."""
import re
from html.parser import HTMLParser

SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer", "aside"}
BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
         "section", "article", "ul", "ol", "table", "blockquote", "pre", "dd", "dt"}


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.title = self.canonical = self.published = ""
        self.noindex = self.nofollow = False
        self.links = []  # (href, anchor text)
        self._text, self._title = [], []
        self._skip, self._in_title, self._link = [], False, None
        self.feed(source)
        self.close()
        self._end_link()
        self.title = _squash("".join(self._title)) or self.title
        lines = (_squash(line) for line in "".join(self._text).split("\n"))
        self.text = "\n".join(line for line in lines if line)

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
        if tag in SKIP or a.get("role") == "navigation" or tag in self._skip:
            self._skip.append(tag)
        elif tag == "a" and a.get("href"):
            self._end_link()
            if "nofollow" not in a.get("rel", "").lower().split():
                self._link = (a["href"], [])
        if tag in BLOCK:
            self._text.append("\n")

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

    def handle_data(self, data):
        if self._in_title:
            self._title.append(data)
            return
        if self._link:
            self._link[1].append(data)
        if not self._skip:
            self._text.append(data)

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


def _squash(text):
    return re.sub(r"\s+", " ", text).strip()
