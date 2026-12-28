"""Chooses up to three labels for each drug in data/drugs.txt and writes data/labels.csv.

1. A prescription label for the drug's most common form.
2. A prescription label for its next most common form, such as a liquid next to a tablet.
3. An over-the-counter label, if the FDA approved the product or has rules for the ingredient.

The original maker's label comes before a generic one, and newer labels before older ones.

The choice is a file in Git, so everyone loads the same labels and a person can review them.
"""

import csv
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from uuid import UUID

from app.ingest.dailymed import DailyMed, DailyMedError, SearchResult, save_label
from app.ingest.spl import LabelError, ParsedLabel, parse_label

DATA = Path(__file__).parent / "data"
DRUGS_FILE = DATA / "drugs.txt"
LABELS_FILE = DATA / "labels.csv"
COLUMNS = ["drug", "set_id", "title", "company", "type", "form", "route", "why"]

INDICATIONS = "34067-9"
RX, OTC = "34391-3", "34390-5"
NDA, BLA, ANDA = "C73594", "C73585", "C73584"  # New drug, biologic, generic
SEARCH_LIMIT = 300
TRIES = 12
TRIES_PER_FORM = 5

# Drugs from drugs.txt that may be sold over the counter under an FDA monograph.
# Sellers also use that label for products it doesn't cover, so the label alone isn't enough.
MONOGRAPH = {
    "acetaminophen",
    "aspirin",
    "benzoyl peroxide",
    "bisacodyl",
    "bismuth subsalicylate",
    "calcium carbonate",
    "chlorpheniramine",
    "clotrimazole",
    "dextromethorphan",
    "diphenhydramine",
    "docusate",
    "guaifenesin",
    "hydrocortisone",
    "lidocaine",
    "meclizine",
    "miconazole",
    "phenylephrine",
    "pseudoephedrine",
    "psyllium",
    "salicylic acid",
    "sennosides",
}
MONOGRAPH_CODE = "C200263"

# They relabel other companies' products, so their labels repeat the maker's.
REPACKAGERS = re.compile(
    r"bryant ranch|remedyrepack|preferred pharm|proficient rx|nucare|pd-rx|a-s medication|"
    r"quality care|direct.?rx|henry schein|medsource|northwind|asclemed|enovachem|rebel distrib|"
    r"physicians total|aphena|st\. mary|lake erie|unit dose|cardinal|mckesson|major pharm|"
    r"golden state|american health pack|avkare|avpak|aidarex|blenheim|stat ?rx|denton|"
    r"medvantx|advanced rx|marlex|coupler|quallent|chartwell rx|contract pharmacy|altura|"
    r"clinical solutions|tya pharm|keltman|liberty pharm|dispensing solutions|readymeds|"
    r"unichem pack|redpharm|sportpharm|hf acquisition|qpharma|harkins|carilion|safecor|"
    r"hawaii repack|rpk pharm|xlcare|avera mckennan|pharmpak|apace pack|medical purchasing|"
    r"propharma dist|precision dose|atlantic bio|state of florida|life line home",
    re.IGNORECASE,
)

# Labels a person or a review turned down. Add one here to have another chosen instead.
EXCLUDED = {
    UUID("629867ca-af60-5844-e063-6294a90acc70"): "ivermectin lotion from an unknown online seller",
    UUID("6294e816-311c-8eee-e063-6294a90ae286"): "sold for folliculitis, not acne",
    UUID("617ba75d-be9b-2cd3-e063-6294a90a15c3"): "sold for folliculitis, not acne",
    UUID("62986fc6-d5f7-dd81-e063-6394a90ad006"): "ivermectin lotion from an unknown online seller",
    UUID("5e195636-552d-7aae-e063-6294a90a3504"): "ivermectin lotion from an unknown online seller",
}


@dataclass(frozen=True)
class Pick:
    drug: str
    set_id: UUID
    title: str
    company: str
    type: str
    form: str
    route: str
    why: str


def read_drugs(path: Path = DRUGS_FILE) -> list[str]:
    lines = (line.strip() for line in path.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def read_picks(path: Path = LABELS_FILE) -> list[Pick]:
    with path.open(newline="") as file:
        return [
            Pick(
                drug=row["drug"],
                set_id=UUID(row["set_id"]),
                title=row["title"],
                company=row["company"],
                type=row["type"],
                form=row["form"],
                route=row["route"],
                why=row["why"],
            )
            for row in csv.DictReader(file)
        ]


def write_picks(picks: Iterable[Pick], path: Path = LABELS_FILE) -> None:
    with path.open("w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(COLUMNS)
        for pick in picks:
            writer.writerow([getattr(pick, column) for column in COLUMNS])


def parts_of(drug: str) -> list[str]:
    return [part.strip() for part in drug.split("+")]


def contains_exactly(label: ParsedLabel, drug: str) -> bool:
    """True when the label's active ingredients are the ones asked for, and no others."""
    parts = parts_of(drug)
    names = {
        item.moiety_unii: f"{item.name} {item.moiety_name}".casefold() for item in label.ingredients
    }
    return len(names) == len(parts) and all(
        any(part.casefold() in name for name in names.values()) for part in parts
    )


FORMS = re.compile(
    r"TABLET|CAPSULE|INJECTION|INJECTABLE|SOLUTION|SUSPENSION|SYRUP|ELIXIR|LIQUID|POWDER|GRANULE|"
    r"CREAM|OINTMENT|GEL|LOTION|SHAMPOO|PATCH|SPRAY|AEROSOL|INHALANT|SUPPOSITORY|LOZENGE|FILM|"
    r"INSERT|SWAB|FOAM|OIL|CLOTH|SOAP|STICK|ENEMA|EMULSION|GUM|RING|PELLET|KIT"
)
RELEASE = re.compile(r"(?:EXTENDED|DELAYED) RELEASE|DISINTEGRATING|CHEWABLE")


def says_what_it_is_for(label: ParsedLabel) -> bool:
    """Some companies file little more than a picture of the box."""
    uses: set[int] = set()
    for section in label.sections:
        if section.code == INDICATIONS or section.parent in uses:
            uses.add(section.position)
    return any(label.sections[position].text for position in uses)


def broad_form(text: str) -> str:
    """Tablet and film coated tablet count as one form; extended release does not."""
    form, release = FORMS.search(text.upper()), RELEASE.search(text.upper())
    words = [match.group(0) for match in (release, form) if match]
    return " ".join(words) or "OTHER"


def _title_form(result: SearchResult) -> str:
    # The form follows the drug name: "BRAND (GENERIC) TABLET, FILM COATED [COMPANY]".
    return broad_form(result.title.rsplit("[", 1)[0].rsplit(")", 1)[-1])


def _worth_a_look(result: SearchResult, drug: str) -> bool:
    title = result.title.rsplit("[", 1)[0].upper()
    parts = parts_of(drug)
    if re.search(r"\bKIT\b", title):
        return False
    if len(parts) == 1:
        return not re.search(r"\bAND\b|/|\bWITH\b", title)
    return all(part.upper() in title for part in parts)


class Picker:
    def __init__(self, client: DailyMed, folder: Path, log: Callable[[str], None] = print) -> None:
        self._client = client
        self._folder = folder
        self._log = log

    def pick(self, drug: str) -> list[Pick]:
        chosen: list[Pick] = []
        forms: set[str] = set()

        prescription, original = self._find(drug, RX, (NDA, BLA))
        for slot in ("main form", "other form"):
            label = self._first(drug, prescription, forms)
            if label:
                forms.add(_label_form(label))
                source = "original maker" if label.set_id in original else "generic"
                chosen.append(_to_pick(drug, label, f"{slot}, {source}"))

        otc, _ = self._find(drug, OTC, (NDA, ANDA))
        label = self._first(drug, otc, set())
        if label:
            chosen.append(_to_pick(drug, label, "over the counter"))
        return chosen

    def _find(
        self, drug: str, kind: str, preferred: tuple[str, ...]
    ) -> tuple[list[SearchResult], set[UUID]]:
        """All labels of a kind, best first, and the IDs of the preferred ones."""
        best = [
            result
            for code in preferred
            for result in self._search(drug, doctype=kind, marketing_category_code=code)
        ]
        ids = {result.set_id for result in best}
        results = {r.set_id: r for r in [*best, *self._search(drug, doctype=kind)]}
        return sorted(
            results.values(),
            key=lambda result: (
                bool(REPACKAGERS.search(result.title)),
                result.set_id not in ids,
                -result.published.toordinal(),
            ),
        ), ids

    def _first(self, drug: str, results: list[SearchResult], taken: set[str]) -> ParsedLabel | None:
        for label in islice(self._labels(results, taken), TRIES):
            if (
                contains_exactly(label, drug)
                and says_what_it_is_for(label)
                and _label_form(label) not in taken
                and (label.product_type == "rx" or _may_be_sold_otc(label, drug))
            ):
                return label
        return None

    def _search(self, drug: str, **filters: str) -> list[SearchResult]:
        name = parts_of(drug)[0]
        found = self._client.search(drug_name=name, name_type="generic", **filters)
        return [
            result
            for result in islice(found, SEARCH_LIMIT)
            if result.set_id not in EXCLUDED and _worth_a_look(result, drug)
        ]

    def _labels(self, results: list[SearchResult], taken: set[str]) -> Iterator[ParsedLabel]:
        """Reads labels in order, starting with the form that most products have."""
        common = [form for form, _ in Counter(map(_title_form, results)).most_common()]
        for form in common:
            if form in taken:
                continue
            for result in islice((r for r in results if _title_form(r) == form), TRIES_PER_FORM):
                try:
                    path = self._folder / f"{result.set_id}.xml"
                    if not path.exists():
                        save_label(self._client, result.set_id, self._folder)
                    yield parse_label(path.read_bytes())
                except (DailyMedError, LabelError) as error:
                    self._log(f"  skipped {result.set_id}: {error}")


def _may_be_sold_otc(label: ParsedLabel, drug: str) -> bool:
    if label.approvals <= {NDA, BLA, ANDA}:
        return True
    return label.approvals == {MONOGRAPH_CODE} and drug in MONOGRAPH


def _to_pick(drug: str, label: ParsedLabel, why: str) -> Pick:
    return Pick(
        drug=drug,
        set_id=label.set_id,
        title=label.title,
        company=label.company,
        type=label.product_type,
        form="; ".join(label.forms),
        route="; ".join(label.routes),
        why=why,
    )


def _label_form(label: ParsedLabel) -> str:
    return broad_form(label.forms[0]) if label.forms else "OTHER"


def pick_all(
    client: DailyMed, folder: Path, log: Callable[[str], None] = print
) -> tuple[list[Pick], list[str]]:
    """Returns the picks, and the drugs for which nothing fits."""
    picker = Picker(client, folder, log)
    picks: list[Pick] = []
    missing: list[str] = []
    used: set[UUID] = set()
    drugs = read_drugs()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for number, (drug, found) in enumerate(
            zip(drugs, pool.map(picker.pick, drugs), strict=True), start=1
        ):
            new = [pick for pick in found if pick.set_id not in used]
            used.update(pick.set_id for pick in new)
            picks.extend(new)
            if not new:
                missing.append(drug)
            log(f"{number}/{len(drugs)} {drug}: {len(new)}")
    return picks, missing
