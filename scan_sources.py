"""Find reviewable headcount evidence on employer pages and in their PDF reports."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urldefrag, urljoin, urlsplit
from urllib.request import Request, urlopen

from pypdf import PdfReader

from parse_sources import VisibleText, extract_candidates


ROOT = Path(__file__).resolve().parent
LIMIT = 20 * 1024 * 1024
HINTS = re.compile(
    r"годов.{0,8}отч[её]т|среднеспис|численност|устойчив.{0,9}развит|"
    r"annual.report|sustainabil|персонал|годов|раскрыти|отч[её]т|disclos|report|"
    r"о компании|о нас|о предприятии|\/about|карьер|career|ваканс|презентац|история|новости|"
    r"\bсоут\b|\bsout\b|оценк.{0,8}услови|документаци|результат.{0,6}деятельности",
    re.I,
)
NUMBER = r"\d{1,3}(?: \d{3})+|\d+"
AVERAGE = re.compile(
    rf"(?:среднесписочн\w*|средняя|штатная|фактическая|общая)\s+численность"
    rf"(?:\s+(?:штатных|постоянных|наемных))?\s*(?:работников|сотрудников|персонала)?"
    rf"\s*(?:составля\w*|составил\w*)?\s*(?:\(?чел(?:овек)?\.?\)?\s*)?"
    rf"[:—–=\-]?\s*(?P<number>{NUMBER})(?![\d.,%])",
    re.I,
)
REVERSED = re.compile(
    rf"(?P<label>среднесписочн\w*)\s+(?:численность|количество)\s+"
    rf"(?:работников|сотрудников|персонала)\s*[,(:—–=\-]*\s*чел\.?\)?\s*"
    rf"(?P<number>{NUMBER})(?![\d.,%])",
    re.I,
)
BAD_CONTEXT = re.compile(
    r"рабочих мест|инвалидов|прошли обучение|будет (?:работать|трудиться)|"
    r"сокращени|вакантн|прием на работу|награ[дж]|(?:прошло|проходит) обучение", re.I
)
WORKPLACE_TOTAL = re.compile(
    r"\bработники,?\s+занятые на рабочих местах\s*\(чел\.?\)\s+(?P<number>\d{1,6})\b",
    re.I,
)


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.href = None
        self.label = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append((self.href, " ".join(self.label)))
            self.href = None


def host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def fetch(url, timeout):
    request = Request(url, headers={"User-Agent": "LaborMicrodataResearch/1.0"})
    with urlopen(request, timeout=timeout) as response:
        final = response.geturl()
        if urlsplit(final).scheme not in {"https", "http"} or host(final) != host(url):
            raise ValueError(f"перенаправление за пределы домена: {final}")
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("файл больше 20 МБ")
        return final, data, response.headers.get_content_charset(), response.headers.get_content_type()


def read_document(data, encoding=None, media_type=None):
    if data.lstrip().startswith(b"%PDF-"):
        reader = PdfReader(BytesIO(data), strict=False)
        pages = [(i, page.extract_text() or "") for i, page in enumerate(reader.pages, 1)]
        pages = [(i, text) for i, text in pages if text.strip()]
        if not pages:
            raise ValueError("PDF без текстового слоя")
        return pages, []
    if media_type and media_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
        raise ValueError(f"формат не поддержан: {media_type}")
    text = data.decode(encoding or "utf-8", errors="replace")
    if "<" not in text or media_type == "text/plain":
        return [(None, text)], []
    parser = VisibleText()
    parser.feed(text)
    links = Links()
    links.feed(text)
    return [(None, "".join(parser.chunks))], links.links


def evidence(text):
    seen = set()
    normalized = text.replace("\u00ad", "")
    lines = [" ".join(line.split()) for line in normalized.splitlines() if line.strip()]
    candidates = []
    for index, line in enumerate(lines):
        context = " ".join(lines[index:index + 3])
        workplace_total = WORKPLACE_TOTAL.match(context)
        if workplace_total:
            yield {
                "value": int(workplace_total["number"]),
                "qualifier": "работники, охваченные ведомостью СОУТ",
                "excerpt": context,
                "priority": "review",
            }
        for match in (AVERAGE.match(context), REVERSED.match(context)):
            if match:
                # Dates and percentages can follow a label in PDF table headings.
                value = int(match["number"].replace(" ", ""))
                if 1900 <= value <= 2099 and not re.search(r"\bсостав", match.group(), re.I):
                    continue
                candidates.append({
                    "value": value,
                    "qualifier": "среднесписочная" if "среднесписоч" in line.lower() else "",
                    "excerpt": context,
                })
    candidates.extend(item for item in extract_candidates(normalized) if item["kind"] == "headcount")
    for item in candidates:
        excerpt = item["excerpt"]
        strong = bool(re.search(r"среднесписоч|численност|\bштат\w*|\bработа(?:ет|ют)|"
                                r"\bтруд(?:ится|ятся)|\bнасчитыва", excerpt, re.I))
        relevant = bool(strong or re.search(r"сотрудник|работник|персонал", excerpt, re.I))
        if not relevant or not 1 <= item["value"] <= 1_000_000:
            continue
        key = item["value"], item["qualifier"], excerpt
        if key in seen:
            continue
        seen.add(key)
        yield {**item, "priority": "high" if strong and not BAD_CONTEXT.search(excerpt) else "review"}


def discover(url, links):
    for href, label in links:
        candidate = urldefrag(urljoin(url, href))[0]
        if urlsplit(candidate).scheme not in {"http", "https"} or host(candidate) != host(url):
            continue
        path = unquote(urlsplit(candidate).path)
        descriptor = f"{path} {label}"
        if HINTS.search(descriptor):
            score = 2 if path.lower().endswith(".pdf") else 1
            if re.search(r"годов|устойчив|about|о компании|о нас|карьер|career", descriptor, re.I):
                score += 1
            yield score, candidate


def scan(row, max_pages, timeout, extra_sources=()):
    seed = urldefrag(row["address_url"])[0]
    if not seed:
        return {"id": row["id"], "employer": row["employer"], "pages": [], "candidates": [],
                "errors": [{"url": "", "error": "нет ссылки"}]}
    parts = urlsplit(seed)
    pending = {seed: 5, f"{parts.scheme}://{parts.netloc}/": 4}
    pending.update(dict.fromkeys(extra_sources, 6))
    seen, pages, errors, candidates = set(), [], [], []
    while pending and len(seen) < max_pages:
        url = max(pending, key=pending.get)
        pending.pop(url)
        seen.add(url)
        try:
            final, data, encoding, media_type = fetch(url, timeout)
            documents, links = read_document(data, encoding, media_type)
        except Exception as error:
            errors.append({"url": url, "error": str(error)})
            continue
        if final not in pages:
            pages.append(final)
            for page, text in documents:
                for hit in evidence(text):
                    candidates.append({**hit, "url": f"{final}#page={page}" if page else final})
        for score, next_url in discover(final, links):
            if next_url not in seen:
                pending[next_url] = max(score, pending.get(next_url, 0))
    return {"id": row["id"], "employer": row["employer"], "pages": pages,
            "candidates": candidates, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", type=Path, default=ROOT / "fieldwork.tsv")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--local", type=Path, help="Проверить сохранённый PDF, HTML или TXT")
    parser.add_argument("--ids", nargs="+", type=int)
    parser.add_argument("--sources", type=Path, help="Дополнительные официальные URL в TSV с полями id и url")
    parser.add_argument("--pages", type=int, default=7)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--timeout", type=float, default=7)
    args = parser.parse_args()
    if args.local:
        documents, _ = read_document(args.local.read_bytes())
        hits = [{"page": page, **hit} for page, content in documents for hit in evidence(content)]
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return
    if not args.output or min(args.pages, args.workers, args.timeout) <= 0:
        parser.error("Укажите --output и положительные --pages, --workers и --timeout.")
    with args.table.open(encoding="utf-8", newline="") as stream:
        rows = [r for r in csv.DictReader(stream, delimiter="\t")
                if not r["headcount"] and (not args.ids or int(r["id"]) in args.ids)]
    extra_sources = {}
    if args.sources:
        with args.sources.open(encoding="utf-8", newline="") as stream:
            for entry in csv.DictReader(stream, delimiter="\t"):
                url = urldefrag(entry["url"])[0]
                if urlsplit(url).scheme != "https" or not host(url):
                    parser.error(f"Некорректная дополнительная ссылка: {url}")
                extra_sources.setdefault(int(entry["id"]), []).append(url)

    stats = Counter()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [
            executor.submit(scan, row, args.pages, args.timeout, extra_sources.get(int(row["id"]), ()))
            for row in rows
        ]
        with args.output.open("w", encoding="utf-8") as output:
            for future in as_completed(futures):
                record = future.result()
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
                output.flush()
                stats["rows"] += 1
                stats["rows_with_loaded_pages"] += bool(record["pages"])
                stats["pages"] += len(record["pages"])
                stats["rows_with_candidates"] += bool(record["candidates"])
                stats["errors"] += len(record["errors"])
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
