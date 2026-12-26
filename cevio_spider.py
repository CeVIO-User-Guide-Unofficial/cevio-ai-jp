"""Mirror the Japanese CeVIO AI guide. Python 3.10+."""
import argparse
import hashlib
import json
import os
import re
import tempfile
import threading
from collections import Counter
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from markdownify import MarkdownConverter
from PIL import Image

ROOT = "https://cevio.jp/guide/cevio_ai/"
LOCAL = threading.local()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def dump(path, obj):
    write(path, (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode())


def fetch(url, headers):
    if not hasattr(LOCAL, "session"):
        LOCAL.session = requests.Session()
    current = url
    for _ in range(8):
        for attempt in range(4):
            time.sleep(0.25 if not attempt else 2 ** attempt)
            try:
                r = LOCAL.session.get(current, headers=headers, timeout=(8, 30),
                                      allow_redirects=False)
                r.raise_for_status()
                break
            except requests.RequestException as exc:
                code = exc.response.status_code if exc.response is not None else 0
                if attempt == 3 or (400 <= code < 500 and code not in (408, 429)):
                    raise
        if not r.is_redirect:
            return r
        current = urljoin(current, r.headers["Location"])
        if not current.startswith(("https://cevio.jp/guide/cevio_ai/", "https://cevio.jp/storage/cevio_ai/")):
            raise ValueError(f"out-of-scope redirect: {current}")
    raise ValueError("too many redirects")


def check_image(data):
    with Image.open(BytesIO(data)) as img:
        img.verify()
    with Image.open(BytesIO(data)) as img:
        img.load()


LEGACY = json.loads(Path(__file__).with_name("legacy_paths.json").read_text("utf8"))
# These hrefs on the historical news page were copied from the homepage.
MISPLACED = {"archive", "home/rikka_update", "songtrack/song_symbol", "home/tsudumi"}
IMAGE_DIRS = (ROOT + "image/", "https://cevio.jp/storage/cevio_ai/")


def resolve(base, href):
    href = href.strip()
    if base == ROOT + "home/archive/" and href in MISPLACED:
        base = ROOT
    if href == "../song_05/'":
        href = "../song_05/"
    link, fragment = urldefrag(urljoin(base, href))
    if link.startswith("http://cevio.jp/"):
        link = "https:" + link[5:]
    if link.startswith(ROOT) and not Path(urlsplit(link).path).suffix:
        parts = urlsplit(link)
        link = parts._replace(path=parts.path.rstrip("/") + "/").geturl()
    return link, fragment


def kind(url):
    path = urlsplit(url).path
    if url.startswith(IMAGE_DIRS) and path.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
        return "image"
    if url.startswith(ROOT) and (path.endswith("/") or path.endswith((".html", ".htm"))):
        return "page"
    return None


def paths(url):
    # Preserve the 39 published paths. New names depend on URL, never on <title>.
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", unquote(urlsplit(url).path).rstrip("/").split("/")[-1])[:55]
    key = slug + "-" + digest(url.encode())[:16]
    if kind(url) == "image":
        return "images/" + key + Path(urlsplit(url).path).suffix.lower(), None
    return "raw/" + key + ".html", LEGACY.get(url[len(ROOT):], "pages/" + key + ".md")


def relative(src, dest):
    return quote(Path(os.path.relpath(dest, Path(src).parent)).as_posix(), safe="/-._~")


def references(soup):
    for tag in soup.select("a[href], img[src]"):
        yield tag, "src" if tag.name == "img" else "href"


def render(soup, url, records):
    content = soup.select_one(".window")
    src = records[url]["markdown"]
    for tag, attr in references(content):
        target, fragment = resolve(records[url]["final"], tag[attr])
        if target in records:
            item = records[target]
            value = relative(src, item.get("markdown", item["path"]))
        else:
            value = quote(target, safe=":/?&=%+@,;$!~*-._")
        tag[attr] = value + ("#" + quote(fragment, safe="%") if fragment else "")
    converter = MarkdownConverter(heading_style="ATX", bullets="-", autolinks=False,
                                  keep_inline_images_in=[t.name for t in content.find_all(True)])
    text = converter.convert_soup(content).strip()
    text = re.sub(r"(?m)^[ \t]+$", "", text)
    return (re.sub(r"\n{3,}", "\n\n", text) + "\n").encode()


def index(pages, records):
    rows = ["# CeVIO AI ユーザーズガイド", ""]
    labels = {}
    for a in pages[ROOT].select("nav a[href]"):
        url, _ = resolve(ROOT, a["href"])
        if url in pages:
            labels[url] = a.get_text(strip=True)
    for title, urls in [("目次", labels), ("関連資料・更新情報", sorted(pages.keys() - labels.keys()))]:
        rows.extend(["## " + title, ""])
        for url in urls:
            heading = pages[url].select_one("h1") or pages[url].title
            label = labels.get(url) or (heading.get_text(strip=True) if heading else url)
            if url.endswith("/archive2/"):
                label += " (2)"
            rows.append(f"- [{label}]({relative('index.md', records[url]['markdown'])})")
        rows.append("")
    return "\n".join(rows).encode()


class Mirror:
    def __init__(self, directory, refresh_images=False, offline=False):
        self.base = Path(directory)
        self.manifest = self.base / "manifest.json"
        self.previous = json.loads(self.manifest.read_text("utf8")) if self.manifest.exists() else {}
        self.records = {}
        self.refresh_images = refresh_images
        self.offline = offline
        self.errors = {}
        self.stats = {"downloaded": 0, "cached": 0, "unchanged": 0, "written": 0}

    def load(self, url):
        path, md = paths(url)
        old = self.previous.get(url, {})
        file = self.base / path
        cache = file.read_bytes() if file.is_file() else None
        if cache is not None and digest(cache) != old.get("sha256"):
            cache = None
        if self.offline or (not md and not self.refresh_images and cache is not None):
            if cache is None:
                raise ValueError("missing or corrupt offline file")
            return old.copy(), cache, "cached"
        headers = {}
        if cache is not None:
            for key, header in [("etag", "If-None-Match"), ("modified", "If-Modified-Since")]:
                if old.get(key):
                    headers[header] = old[key]
        response = fetch(url, headers)
        if response.status_code == 304 and cache is not None:
            return old.copy(), cache, "cached"
        data = response.content
        if not md:
            check_image(data)
        item = dict(path=path, sha256=digest(data), final=response.url,
                    etag=response.headers.get("ETag"), modified=response.headers.get("Last-Modified"))
        if md:
            item["markdown"] = md
        return item, data, "unchanged" if data == cache else "downloaded"

    def run(self, workers=4):
        with tempfile.TemporaryDirectory() as folder:
            self.build(Path(folder), workers)

    def build(self, stage, workers):
        pages = {}
        todo = {ROOT}
        seen = set()
        with ThreadPoolExecutor(workers) as pool:
            while todo:
                jobs = {url: pool.submit(self.load, url) for url in sorted(todo)}
                seen.update(todo)
                todo.clear()
                for url, job in jobs.items():
                    try:
                        item, data, status = job.result()
                        if "markdown" in item:
                            soup = BeautifulSoup(data, "lxml", from_encoding="utf-8")
                            if not soup.select_one(".window"):
                                raise ValueError("no guide content")
                            pages[url] = soup
                            for tag, attr in references(soup):
                                target, _ = resolve(item["final"], tag[attr])
                                if kind(target) and target not in seen:
                                    todo.add(target)
                                elif attr == "src" and not kind(target):
                                    self.errors[target] = "unsupported image URL"
                        self.records[url] = item
                        self.stats[status] += 1
                        write(stage / item["path"], data)
                    except Exception as exc:
                        self.errors[url] = str(exc)
                print(f"{len(self.records)} resources, {len(todo)} queued", flush=True)

        if self.errors:
            self.fail()
        write(stage / "index.md", index(pages, self.records))
        for url, soup in pages.items():
            item = self.records[url]
            data = render(soup, url, self.records)
            item["markdown_sha256"] = digest(data)
            write(stage / item["markdown"], data)
        self.errors.update(verify(stage, self.records))
        if self.errors:
            self.fail()
        for path in stage.rglob("*"):
            if path.is_file():
                changed = write(self.base / path.relative_to(stage), path.read_bytes())
                if path.suffix == ".md" and path.name != "index.md":
                    self.stats["written"] += changed
        dump(self.base / "errors.json", self.errors)
        dump(self.manifest, self.records)
        print(len(pages), "pages,", len(self.records)-len(pages), "images,", self.stats)

    def fail(self):
        dump(self.base / "errors.json", self.errors)
        raise SystemExit(f"{len(self.errors)} errors, see {self.base / 'errors.json'}")


def verify(base, records):
    errors = {}
    parser = MarkdownIt("commonmark").enable("table")
    for url, item in records.items():
        try:
            data = (base / item["path"]).read_bytes()
            if digest(data) != item["sha256"]:
                raise ValueError("hash mismatch")
            if "markdown" not in item:
                check_image(data)
                continue
            path = base / item["markdown"]
            md = path.read_bytes()
            if digest(md) != item["markdown_sha256"]:
                raise ValueError("Markdown hash mismatch")
            source = BeautifulSoup(data, "lxml", from_encoding="utf-8").select_one(".window")
            expected = Counter()
            for tag, attr in references(source):
                dest, frag = resolve(item["final"], tag[attr])
                if dest in records:
                    resource = records[dest]
                    dest = relative(item["markdown"], resource.get("markdown", resource["path"]))
                expected[attr, unquote(dest + ("#" + frag if frag else ""))] += 1
            actual = Counter()
            for block in parser.parse(md.decode()):
                for token in block.children or []:
                    if token.type not in ("link_open", "image"):
                        continue
                    href = token.attrGet("src" if token.type == "image" else "href")
                    actual["src" if token.type == "image" else "href", unquote(href)] += 1
                    target = urlsplit(href)
                    if target.scheme or target.netloc:
                        if token.type == "image" or kind(href):
                            errors[href] = f"not localized in {path}"
                    elif target.path and not (path.parent / unquote(target.path)).is_file():
                        errors[href] = f"broken link in {path}"
            if expected != actual:
                errors[url] = f"missing {expected - actual}, unexpected {actual - expected}"
        except Exception as exc:
            errors[url] = str(exc)
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="docs")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--refresh-images", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    Mirror(args.output, args.refresh_images, args.offline).run(args.workers)
