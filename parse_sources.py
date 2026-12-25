from decimal import Decimal
from html.parser import HTMLParser
import re
BLOCKS = {"address", "article", "br", "div", "h1", "h2", "h3", "li", "p", "section", "td", "tr"}
IGNORED = {"noscript", "script", "style", "template"}
COUNT = r"(?P<count>\d{1,3}(?: \d{3})+|\d+(?:[,.]\d+)?)"
QUALIFIER = r"(?P<qualifier>более|свыше|почти|около|порядка|примерно)"
THOUSANDS = r"(?P<thousands>тыс\.?|тысяч[аи]?)"
UNIT = r"(?:человек(?:а)?|сотрудник(?:а|ов)?|работник(?:а|ов)?)"
PEOPLE = re.compile(
    rf"(?<![\d,])(?:{QUALIFIER}\s+)?{COUNT}\s*(?:{THOUSANDS}\s+)?{UNIT}\b",
    re.IGNORECASE,
)
LABEL = re.compile(r"(?:численность|количество)\s+(?:сотрудников|персонала|работников)", re.I)
EMPLOYMENT = re.compile(r"сотрудник|работник|персонал|работа(?:ет|ют)|труд(?:ится|ятся)|штат", re.I)
ADDRESS = re.compile(
    r"(?:\b(?:адрес|улица|шоссе|промзона|проспект|территория|проезд)\b"
    r"|\b(?:ул|пр-т|пр|д|стр|зд)\.\s*\S)",
    re.I,
)


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chunks = []
        self.ignored = None

    def handle_starttag(self, tag, attrs):
        if self.ignored is None and tag in IGNORED:
            self.ignored = tag
        if self.ignored is None and tag in BLOCKS:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if self.ignored == tag:
            self.ignored = None
        if self.ignored is None and tag in BLOCKS:
            self.chunks.append("\n")

    def handle_data(self, data):
        if self.ignored is None:
            self.chunks.append(data)


def extract_candidates(text):
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if ADDRESS.search(line):
            yield {"kind": "address", "excerpt": line}
        # A site can put the label, value, and unit in three HTML elements.
        excerpt = " ".join(lines[index:index + 3]) if LABEL.search(line) else line
        if not EMPLOYMENT.search(excerpt):
            continue
        for match in PEOPLE.finditer(excerpt):
            value = Decimal(match["count"].replace(" ", "").replace(",", "."))
            if match["thousands"]:
                value *= 1000
            if value != value.to_integral_value():
                continue
            yield {
                "kind": "headcount",
                "value": int(value),
                "qualifier": (match["qualifier"] or "").lower(),
                "excerpt": excerpt,
            }

