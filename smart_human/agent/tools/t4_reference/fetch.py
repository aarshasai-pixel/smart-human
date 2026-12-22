"""Page fetching for T4 (decided 20 Dec: Gemini's search grounding gives source links but no quoted text, so T4 follows
each link, keeps the page text and checks numbers against it). Pages are cached in the shared store, keyed by URL.

HttpFetcher follows redirects (Vertex grounding links are redirects to the real page), reads HTML to text with the standard
library, and PDFs with pdftotext (as N6 does). Tests pass their own fetcher.
"""
import hashlib
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

MAX_BYTES = 8 * 1024 * 1024


def domain_of(url):
    d = urlsplit(url or "").netloc.lower().split("@")[-1].split(":")[0]
    return d[4:] if d.startswith("www.") else d


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("p", "br", "li", "tr", "h1", "h2", "h3", "h4", "div", "td"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html):
    p = _Text()
    p.feed(html)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", "".join(p.parts))).strip()


class HttpFetcher:
    def __init__(self, timeout=20):
        self.timeout = timeout

    def fetch(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; reference-check/1.0)"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                final, ctype = r.geturl(), r.headers.get("content-type", "")
                body = r.read(MAX_BYTES)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            return dict(ok=False, url=url, final_url=None, error=str(e)[:200])
        if "pdf" in ctype or final.lower().endswith(".pdf") or body[:4] == b"%PDF":
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as fh:
                fh.write(body)
            try:
                text = subprocess.run(["pdftotext", "-layout", fh.name, "-"], capture_output=True, text=True, timeout=60).stdout
            except (OSError, subprocess.TimeoutExpired) as e:
                return dict(ok=False, url=url, final_url=final, error=f"pdftotext: {e}")
            finally:
                os.unlink(fh.name)
        else:
            text = html_to_text(body.decode("utf-8", errors="replace"))
        return dict(ok=bool(text.strip()), url=url, final_url=final, content_type=ctype, text=text)


def fetch_page(ctx, url, fetcher):
    key = f"page_cache/{hashlib.sha1(url.encode()).hexdigest()}.json"
    hit = ctx.shared.get_json(key)
    if hit:
        return hit
    page = fetcher.fetch(url)
    page["domain"] = domain_of(page.get("final_url") or url)
    page["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if page.get("ok"):
        ctx.shared.put_json(key, page)
    return page
