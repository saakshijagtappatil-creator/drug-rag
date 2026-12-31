"""Writes the recall and report answers. Plain code does this, so no model can change a fact."""

from collections.abc import Sequence

from app.agent.drugs import Drug
from app.agent.openfda import NEWEST_RECALLS, Recalls, Reports
from app.agent.understand import Kind

CLASSES = {
    "Class I": "could cause serious harm or death",
    "Class II": "could cause temporary harm, or a small chance of serious harm",
    "Class III": "not likely to cause harm",
}
RECALLS_PAGE = "https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts"
# For visitors. Nothing here comes from a source, so nothing is cited.
GUIDANCE = {
    Kind.EMERGENCY: (
        "Call 911 now, or your local emergency number.\n"
        "In the US, Poison Help is 1-800-222-1222. If you are thinking about hurting yourself, "
        "you can call or text 988 at any time."
    ),
    Kind.ADVICE: (
        "I can't decide that for you. Your doctor or pharmacist can.\n"
        "I can tell you what the FDA says about a medicine, such as its dose, side effects or "
        "warnings."
    ),
}
PLAIN_NOT_FOUND = (
    "I couldn't find this in the FDA information I have. "
    "Try asking about a medicine's dose, side effects or warnings."
)
PLAIN_REJECTED = (
    "I found something about this, but I couldn't confirm the answer, so I won't guess. "
    "A pharmacist can help you."
)
TOGETHER = "Talk to your doctor or pharmacist before you take these together."
# These describe how a medicine was used, not a problem that someone had.
NOT_A_PROBLEM = {
    "off label use",
    "product use in unapproved indication",
    "product use issue",
    "product dose omission issue",
}
PLAIN_REACTIONS = 5
NO_DRUG = "Which medicine do you mean? I need its name to check the FDA's records."


def recalls_text(drug: Drug, found: Recalls) -> str:
    if not found.total:
        return (
            f"I found no recall of {_name(drug)} in the FDA's records. That doesn't prove there is "
            f"none: the name may be written differently, or a recall may be too new. "
            f"Check {RECALLS_PAGE} or ask a pharmacist."
        )
    classes = [
        f"- {found.classes[name]:,} {name}" + (f": {CLASSES[name]}" if name in CLASSES else "")
        for name in sorted(found.classes)
    ]
    newest = [
        f"- {recall.published}, {recall.danger}, {recall.company} ({recall.number})\n"
        f"  Product: {recall.product}\n"
        f"  Reason: {recall.reason}"
        for recall in found.newest
    ]
    shown = f"The newest {NEWEST_RECALLS}:" if found.total > len(newest) else "Details:"
    return "\n".join(
        [
            f"FDA recall records that match {_name(drug)}: {found.total:,}",
            *classes,
            shown,
            *newest,
            "A recall usually covers certain batches, not every pack, and may be over by now. "
            "Ask a pharmacist whether yours is affected.",
        ]
    )


def reports_text(drug: Drug, found: Reports) -> str:
    if not found.total:
        return (
            f"I found no side effect reports for {_name(drug)}. "
            "That doesn't mean it has no side effects."
        )
    return "\n".join(
        [
            f"The FDA has {found.total:,} reports that mention {_name(drug)}.",
            "A report doesn't prove that the drug caused the problem, and these numbers don't show "
            "how common it is. Anyone can send a report, one report can name several problems and "
            "drugs, and some terms only describe how a drug was used.",
            "Named most often, in the FDA's own terms:",
            *(f"- {term}: {count:,}" for term, count in found.reactions),
        ]
    )


def plain_recalls_text(drug: Drug, found: Recalls) -> str:
    """For visitors. [1] is the FDA's records, as in recalls_text."""
    if not found.total:
        return (
            f"I found no recall of {_name(drug)} in the FDA's records. I could have missed one, "
            "so ask your pharmacist if you're worried about your pack."
        )
    lines = [
        f"Some batches of medicines with {_name(drug)} have been recalled. "
        f"The newest FDA record is from {found.newest[0].published:%B %Y}. [1]"
    ]
    if found.classes.get("Class I"):
        lines.append(f"At least one of these recalls was serious: it {CLASSES['Class I']}. [1]")
    lines.append(
        "Not every pack is affected, and a recall may be over by now. Ask your pharmacist to check "
        "yours, and don't stop taking it before you've talked to them."
    )
    return "\n".join(lines)


def plain_reports_text(drug: Drug, found: Reports) -> str:
    """For visitors. [1] is the FDA's records, as in reports_text."""
    if not found.total:
        return reports_text(drug, found)
    named = [term for term, _ in found.reactions if term not in NOT_A_PROBLEM][:PLAIN_REACTIONS]
    return (
        f"Reports to the FDA about {_name(drug)} most often mention: {', '.join(named)}. [1]\n"
        "This doesn't prove that the medicine caused them, and it doesn't show how common they "
        "are. If you notice a problem, tell your doctor or pharmacist."
    )


def failed_text(what: str, drug: Drug) -> str:
    return (
        f"I couldn't check {what} for {_name(drug)}, because the FDA's service didn't answer. "
        "Please try again later."
    )


def interaction_notes(drugs: Sequence[Drug], answered: bool, *, plain: bool = False) -> list[str]:
    """What a person must not conclude from an answer about taking things together."""
    missing = "I have no FDA information about" if plain else "I have no label for"
    notes = [f"{missing} {_name(drug)}." for drug in drugs if not drug.labels]
    if not answered:
        notes.append(
            "That doesn't mean it is safe to take these together. Ask a pharmacist or doctor."
        )
    elif plain:
        notes.append(TOGETHER)
    return notes


def source(kind: str, updated: str, url: str) -> str:
    return f"{kind}, openFDA" + (f", updated {updated}" if updated else "") + f"\n    {url}"


def _name(drug: Drug) -> str:
    return f"{drug.asked} ({' and '.join(drug.ingredients)})" if drug.looked_up else drug.asked
