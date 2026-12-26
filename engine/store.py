"""수집한 원본 저장소(SQLite). 색인은 언제든 여기서 다시 만들 수 있다."""
import sqlite3
import zlib

from .html import Page

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages(
  url TEXT PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL,
  published TEXT NOT NULL DEFAULT '', fetched REAL NOT NULL,
  html BLOB NOT NULL DEFAULT x'');  -- zlib 압축 원본. 추출 규칙이 바뀌면 다시 뽑는다.
CREATE TABLE IF NOT EXISTS links(
  src TEXT NOT NULL, dst TEXT NOT NULL, anchor TEXT NOT NULL,
  PRIMARY KEY(src, dst, anchor)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS aliases(url TEXT PRIMARY KEY, target TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS frontier(
  url TEXT PRIMARY KEY, depth INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
  seq INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS frontier_next ON frontier(status, depth, seq);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        columns = {row["name"] for row in self.db.execute("PRAGMA table_info(pages)")}
        if "body" not in columns:  # 색인할 때 반복되는 줄을 걸러 낸 본문. 스니펫에 쓴다.
            self.db.execute("ALTER TABLE pages ADD COLUMN body TEXT NOT NULL DEFAULT ''")
        if "link_density" not in columns:
            self.db.execute("ALTER TABLE pages ADD COLUMN link_density REAL NOT NULL DEFAULT 0")

    def enqueue(self, url, depth):
        self.db.execute(
            "INSERT OR IGNORE INTO frontier(url, depth, seq) "
            "VALUES(?, ?, (SELECT COALESCE(MAX(rowid), 0) + 1 FROM frontier))", (url, depth))

    def queued(self):
        return self.db.execute(
            "SELECT url, depth FROM frontier WHERE status='queued' ORDER BY depth, seq")

    def mark(self, url, status):
        self.db.execute("UPDATE frontier SET status=? WHERE url=?", (status, url))

    def save_page(self, url, title, text, published="", fetched=0.0, links=(), html="",
                  link_density=0.0):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO pages(url, title, text, published, fetched, "
                            "html, link_density) VALUES(?,?,?,?,?,?,?)",
                            (url, title, text, published, fetched,
                             zlib.compress(html.encode()) if html else b"",
                             link_density))
            self.db.execute("DELETE FROM links WHERE src=?", (url,))
            self.db.executemany("INSERT OR IGNORE INTO links VALUES(?,?,?)",
                                [(url, dst, anchor) for dst, anchor in links])

    def reparse(self):
        """저장된 원본 HTML에서 제목과 본문을 현재 규칙으로 다시 뽑는다."""
        with self.db:
            for url, html in self.db.execute(
                    "SELECT url, html FROM pages WHERE html != x''").fetchall():
                page = Page(zlib.decompress(html).decode())
                self.db.execute("UPDATE pages SET title=?, text=?, published=?, link_density=? "
                                "WHERE url=?", (page.title or url, page.text, page.published,
                                                page.link_density, url))

    def save_bodies(self, rows):
        with self.db:
            self.db.executemany("UPDATE pages SET body=? WHERE url=?", rows)

    def alias(self, url, target):
        if url != target:
            self.db.execute("INSERT OR REPLACE INTO aliases VALUES(?,?)", (url, target))

    def pages(self):
        return self.db.execute("SELECT url, title, text, published, link_density FROM pages ORDER BY url")

    def links(self):
        """리다이렉트와 canonical을 따라간 최종 주소 기준의 링크."""
        return self.db.execute(
            "SELECT src, COALESCE(a.target, dst) AS dst, anchor "
            "FROM links LEFT JOIN aliases a ON a.url = links.dst")

    def page_count(self):
        return self.db.execute("SELECT COUNT(*) FROM pages").fetchone()[0]

    def close(self):
        self.db.commit()
        self.db.close()
