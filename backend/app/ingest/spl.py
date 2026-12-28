"""Reads a DailyMed drug label (SPL XML) into sections of plain text.

Label text is data. Nothing in it is ever run or followed.
"""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

# Raise this when the parser's output changes, so stored labels are read again.
PARSER_VERSION = 3

NS = "{urn:hl7-org:v3}"
BOXED_WARNING = "34066-1"
UNCLASSIFIED = "42229-5"
PACKAGE = "51945-4"  # The text printed on the box
PRODUCT_DATA = "48780-1"  # Holds only coded product data, no text.
PRODUCT_TYPES = {"34391-3": "rx", "34390-5": "otc"}


class LabelError(Exception):
    """The label can't be used. The message is safe to store and show."""


@dataclass(frozen=True)
class Ingredient:
    unii: str
    name: str
    moiety_unii: str
    moiety_name: str


@dataclass(frozen=True)
class ParsedSection:
    position: int
    parent: int | None
    code: str
    title: str
    text: str
    is_boxed_warning: bool


@dataclass(frozen=True)
class ParsedLabel:
    set_id: UUID
    version_number: int
    effective_date: date
    title: str
    company: str
    product_type: str
    ingredients: tuple[Ingredient, ...]
    forms: tuple[str, ...]
    routes: tuple[str, ...]
    sections: tuple[ParsedSection, ...]
    checksum: str
    approvals: frozenset[str]  # FDA marketing category codes, such as C73594 for an NDA

    @property
    def source_url(self) -> str:
        return f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={self.set_id}"

    @property
    def group_key(self) -> str:
        """The salt counts: metoprolol tartrate and succinate are dosed differently."""
        uniis = sorted({item.unii for item in self.ingredients})
        return " | ".join(["+".join(uniis), "+".join(self.forms), "+".join(self.routes)])


def parse_label(xml: bytes) -> ParsedLabel:
    try:
        root = fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException) as error:
        raise LabelError(f"The file is not safe, valid XML ({type(error).__name__}).") from error
    if root.tag != f"{NS}document":
        raise LabelError("The file is not a drug label.")

    document_type = _attribute(root, "code", "code")
    if document_type not in PRODUCT_TYPES:
        raise LabelError(f"Unsupported document type {document_type}.")

    names, forms, routes, ingredients = _products(root)
    if not ingredients:
        raise LabelError("The label lists no active ingredient.")

    sections = tuple(_sections(root))
    if not any(section.text and section.code != PACKAGE for section in sections):
        raise LabelError("The label has no text beyond its package.")

    return ParsedLabel(
        set_id=_uuid(_attribute(root, "setId", "root")),
        version_number=_number(_attribute(root, "versionNumber", "value")),
        effective_date=_date(_attribute(root, "effectiveTime", "value")),
        title=" / ".join(names),
        company=_plain(root.find(f"{NS}author//{NS}representedOrganization/{NS}name")),
        product_type=PRODUCT_TYPES[document_type],
        ingredients=ingredients,
        forms=forms,
        routes=routes,
        sections=sections,
        checksum=hashlib.sha256(xml).hexdigest(),
        approvals=frozenset(
            code.get("code", "") for code in root.iterfind(f".//{NS}approval/{NS}code")
        ),
    )


def _attribute(root: Element, tag: str, name: str) -> str:
    element = root.find(f"{NS}{tag}")
    value = element.get(name) if element is not None else None
    if not value:
        raise LabelError(f"The label has no {tag}.")
    return value


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as error:
        raise LabelError("The label's ID is not valid.") from error


def _number(value: str) -> int:
    if not value.isdecimal():
        raise LabelError("The label's version is not valid.")
    return int(value)


def _date(value: str) -> date:
    try:
        return datetime.strptime(value[:8], "%Y%m%d").date()
    except ValueError as error:
        raise LabelError("The label's date is not valid.") from error


def _plain(element: Element | None) -> str:
    return " ".join("".join(element.itertext()).split()) if element is not None else ""


def _products(
    root: Element,
) -> tuple[list[str], tuple[str, ...], tuple[str, ...], tuple[Ingredient, ...]]:
    names: list[str] = []
    forms: set[str] = set()
    ingredients: dict[str, Ingredient] = {}
    for product in root.iter(f"{NS}manufacturedProduct"):
        name = _plain(product.find(f"{NS}name"))
        if name and name.casefold() not in {known.casefold() for known in names}:
            names.append(name)
    for tag in ("manufacturedProduct", "part", "partProduct"):
        for product in root.iter(f"{NS}{tag}"):
            form = product.find(f"{NS}formCode")
            if form is not None and form.get("displayName"):
                forms.add(form.get("displayName", ""))
    for item in root.iter(f"{NS}ingredient"):
        if not item.get("classCode", "").startswith("ACT"):
            continue
        substance = item.find(f"{NS}ingredientSubstance")
        code = substance.find(f"{NS}code") if substance is not None else None
        if substance is None or code is None or not code.get("code"):
            raise LabelError("An active ingredient has no code.")
        unii, name = code.get("code", ""), _plain(substance.find(f"{NS}name"))
        moiety = substance.find(f"{NS}activeMoiety/{NS}activeMoiety")
        moiety_code = moiety.find(f"{NS}code") if moiety is not None else None
        moiety_unii = moiety_code.get("code") if moiety_code is not None else None
        moiety_name = _plain(moiety.find(f"{NS}name")) if moiety is not None else ""
        if not moiety_unii or not moiety_name or re.search(r"\b(CAT|AN)?ION\b", moiety_name, re.I):
            # A plain salt, such as calcium carbonate, is known by its own name.
            moiety_unii, moiety_name = unii, name
        ingredients[unii] = Ingredient(unii, name, moiety_unii, moiety_name)
    routes = {
        code.get("displayName", "")
        for code in root.iter(f"{NS}routeCode")
        if code.get("displayName")
    }
    return names, tuple(sorted(forms)), tuple(sorted(routes)), tuple(ingredients.values())


# --- Sections ---


@dataclass
class _Draft:
    parent: int | None
    code: str
    title: str
    texts: list[str]


def _sections(root: Element) -> Iterator[ParsedSection]:
    drafts: list[_Draft] = []
    body = f"{NS}component/{NS}structuredBody/{NS}component/{NS}section"
    for section in root.findall(body):
        _collect(section, None, drafts)

    for position, draft in enumerate(drafts):
        text = "\n\n".join(draft.texts)
        boxed = draft.code == BOXED_WARNING
        if boxed and not text and not any(child.parent == position for child in drafts):
            raise LabelError("The label has a boxed warning that could not be read.")
        yield ParsedSection(position, draft.parent, draft.code, draft.title, text, boxed)


def _collect(section: Element, parent: int | None, drafts: list[_Draft]) -> None:
    code_element = section.find(f"{NS}code")
    code = (code_element.get("code") if code_element is not None else None) or UNCLASSIFIED
    if code == PRODUCT_DATA:
        return
    title = _plain(section.find(f"{NS}title"))
    text_element = section.find(f"{NS}text")
    text = render(text_element) if text_element is not None else ""
    children = section.findall(f"{NS}component/{NS}section")

    if parent is not None and code == UNCLASSIFIED and not title:
        # A nameless part of its parent, such as "Risk Summary" under Pregnancy.
        if text:
            drafts[parent].texts.append(text)
        index = parent
    elif text or title or children or code == BOXED_WARNING:
        name = title or _official_name(code, code_element)
        drafts.append(_Draft(parent, code, name, [text] if text else []))
        index = len(drafts) - 1
    else:
        return
    for child in children:
        _collect(child, index, drafts)


def _official_name(code: str, element: Element | None) -> str:
    """For example "Inactive ingredient" from "OTC - INACTIVE INGREDIENT SECTION"."""
    name = element.get("displayName", "") if element is not None else ""
    name = re.sub(r"^(SPL|OTC -)\s+|\s+(SUB)?SECTION$", "", name, flags=re.IGNORECASE)
    return name.capitalize() if name and code != UNCLASSIFIED else "Untitled section"


# --- Text ---

BLOCKS = {"paragraph", "list", "table"}


def render(element: Element) -> str:
    """Turns label markup into text: one block per paragraph, list or table."""
    blocks: list[str] = []
    inline: list[str] = []

    def flush() -> None:
        text = _tidy("".join(inline))
        inline.clear()
        if text:
            blocks.append(text)

    def walk(node: Element) -> None:
        inline.append(_flat(node.text))
        for child in node:
            tag = _tag(child)
            if child.get("revised") == "delete":
                pass
            elif tag == "table":
                flush()
                blocks.append(_table(child))
            elif tag == "list":
                flush()
                blocks.append(_list(child))
            elif tag == "paragraph":
                flush()
                walk(child)
                flush()
            elif tag == "content" and any(_tag(inner) in BLOCKS for inner in child.iter()):
                walk(child)
            else:
                inline.append(_inline(child))
            inline.append(_flat(child.tail))

    walk(element)
    flush()
    return "\n\n".join(block for block in blocks if block)


def _tag(element: Element) -> str:
    return element.tag.removeprefix(NS) if isinstance(element.tag, str) else ""


def _inline(element: Element) -> str:
    tag = _tag(element)
    if element.get("revised") == "delete" or tag in ("", "col", "colgroup"):
        return ""
    if tag == "br":
        return "\n"
    text = _flat(element.text) + "".join(_inline(child) + _flat(child.tail) for child in element)
    if tag == "sup" and text.strip() in ("o", "O", "º", "°"):
        return "°"
    if tag == "sup" and re.fullmatch(r"\s*[-−–+]?\d+\s*", text):
        return f"^{text.strip()}"  # 10^9, not 109
    if tag == "footnote":
        return f" [Note: {' '.join(text.split())}]"
    if tag in BLOCKS | {"item", "caption", "tr", "td", "th"}:
        return f"{text}\n"
    return text


def _flat(text: str | None) -> str:
    """Line breaks in the file mean nothing; only <br/> starts a new line."""
    return re.sub(r"\s+", " ", text or "")


def _tidy(text: str) -> str:
    # Some labels write the degree sign as a raised zero: 102.5^0F, 20^0 to 25^0C.
    text = re.sub(r"(?<=\d)\s*\^0(?=\s*[CF]\b)", "°", text)
    text = re.sub(r"(?<=\d)\s*\^0(?=\s*(?:to|-|–)\s*\d+(?:\.\d+)?\s*°)", "°", text)
    lines = (" ".join(line.split()).replace(" ]", "]") for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def _list(element: Element) -> str:
    ordered = element.get("listType") == "ordered"
    lines: list[str] = []
    caption = element.find(f"{NS}caption")
    if caption is not None and (text := _tidy(_inline(caption))):
        lines.append(text)
    for number, item in enumerate(element.findall(f"{NS}item"), start=1):
        marker = f"{number}." if ordered else "-"
        # A caption is the label's own marker, such as "(a)" or a bullet.
        own = item.find(f"{NS}caption")
        own_marker = _tidy(_inline(own)) if own is not None else ""
        if own is not None:
            tail, own.tail = own.tail or "", ""
            item.remove(own)
            item.text = (item.text or "") + tail
        if re.search(r"\w", own_marker):
            marker = own_marker
        body = render(item).replace("\n\n", "\n")
        if body:
            lines.append(f"{marker} " + body.replace("\n", "\n  "))
    return "\n".join(lines)


def _table(element: Element) -> str:
    """Rows of cells split by |. A cell that spans rows or columns repeats in each of them."""
    caption = element.find(f"{NS}caption")
    lines = [_tidy(_inline(caption))] if caption is not None else []
    rows = [row for row in element.iter(f"{NS}tr")]
    if all(len(row) <= 1 for row in rows):
        # A frame around ordinary text, such as a medication guide.
        cells = [render(cell) for row in rows for cell in row]
        return "\n\n".join(text for text in [*lines, *cells] if text)
    head = _grid(element.findall(f"{NS}thead/{NS}tr"))
    body = _grid(element.findall(f"{NS}tr") + element.findall(f"{NS}tbody/{NS}tr"))
    foot = _grid(element.findall(f"{NS}tfoot/{NS}tr"))
    if not head and len(body) > 1 and _is_header(element):
        head, body = body[:1], body[1:]
    for row in head:
        lines.append(_row(row))
    if head:
        lines.append("| " + " | ".join("---" for _ in head[-1]) + " |")
    lines.extend(_row(row) for row in body)
    for row in foot:
        lines.append(" ".join(dict.fromkeys(cell for cell in row if cell)))
    return "\n".join(line for line in lines if line)


def _is_header(table: Element) -> bool:
    """Many labels don't mark the header row, but set only that row in bold."""
    first, second = list(table.iter(f"{NS}tr"))[:2]
    if len(first) > 0 and all(_tag(cell) == "th" for cell in first):
        return True
    return len(first) > 1 and _is_bold(first) and not _is_bold(second)


def _is_bold(row: Element) -> bool:
    bold = "".join(
        "".join(content.itertext())
        for content in row.iter(f"{NS}content")
        if "bold" in content.get("styleCode", "").lower()
    )
    text = "".join("".join(row.itertext()).split())
    return bool(text) and "".join(bold.split()) == text


def _row(cells: list[str]) -> str:
    if not any(cells):
        return ""
    return "| " + " | ".join(cells) + " |"


def _span(cell: Element, name: str) -> int:
    value = cell.get(name) or "1"
    return min(max(int(value), 1), 100) if value.isdecimal() else 1


def _cell(cell: Element) -> str:
    """One line of text. Values on separate lines stay apart: 250 mg; 500 mg."""
    text = render(cell).replace("|", "/")
    # A new paragraph, or a new line that goes from one number to the next.
    text = re.sub(r"(?<![.?!;:,(])\n\n(?!\()", "; ", text)
    text = re.sub(r"(?<=\d)([^\n;:,]*)\n(?=[<>≤≥]?\s*\d)", r"\1; ", text)
    return " ".join(text.split())


def _grid(rows: list[Element]) -> list[list[str]]:
    grid: list[list[str]] = []
    pending: dict[int, tuple[int, str]] = {}  # column: (rows left, text) from cells above
    for row in rows:
        cells: list[str] = []
        if len(row) == 1 and not pending:
            # One cell across the whole table, such as a group name.
            grid.append([_cell(row[0])])
            continue

        def fill(cells: list[str] = cells) -> None:
            while len(cells) in pending:
                column = len(cells)
                left, text = pending.pop(column)
                if left > 1:
                    pending[column] = (left - 1, text)
                cells.append(text)

        for cell in row:
            if _tag(cell) not in ("td", "th"):
                continue
            fill()
            text = _cell(cell)
            for _ in range(_span(cell, "colspan")):
                if (rowspan := _span(cell, "rowspan")) > 1:
                    pending[len(cells)] = (rowspan - 1, text)
                cells.append(text)
        fill()
        grid.append(cells)
    return grid
