"""Writes the recall and report answers. Plain code does this, so no model can change a fact."""

from collections.abc import Sequence

from app.agent.drugs import Drug
from app.agent.openfda import NEWEST_RECALLS, Recalls, Reports

CLASSES = {
    "Class I": "could cause serious harm or death",
    "Class II": "could cause temporary harm, or a small chance of serious harm",
    "Class III": "not likely to cause harm",
}
RECALLS_PAGE = "https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts"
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


def failed_text(what: str, drug: Drug) -> str:
    return (
        f"I couldn't check {what} for {_name(drug)}, because the FDA's service didn't answer. "
        "Please try again later."
    )


def interaction_notes(drugs: Sequence[Drug], answered: bool) -> list[str]:
    """What a person must not conclude from an answer about taking things together."""
    notes = [f"I have no label for {_name(drug)}." for drug in drugs if not drug.labels]
    if not answered:
        notes.append(
            "That doesn't mean it is safe to take these together. Ask a pharmacist or doctor."
        )
    return notes


def source(kind: str, updated: str, url: str) -> str:
    return f"{kind}, openFDA" + (f", updated {updated}" if updated else "") + f"\n    {url}"


def _name(drug: Drug) -> str:
    return f"{drug.asked} ({' and '.join(drug.ingredients)})" if drug.looked_up else drug.asked
