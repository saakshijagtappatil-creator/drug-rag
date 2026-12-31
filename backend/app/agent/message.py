"""One question and its reply, as people see it and as a conversation saves it."""

from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.agent.understand import MAX_DRUGS, Plan, Tool
from app.answers.answer import Answer, Claim, Status
from app.search.hybrid import Passage

FOOTER = (
    "From FDA data. This is not medical advice: ask a doctor or pharmacist.\n"
    "In an emergency, call your local emergency number (911 in the US)."
)
MANUAL_NOTE = (
    "This part comes from a manual for pharmacy staff. Anyone can read that manual online: this "
    "demo treats it as staff-only."
)
MANUAL_SILENT = "I found no answer in the staff manual."


class Citation(BaseModel):
    number: int
    label: str
    company: str
    effective_date: date
    section: str
    text: str
    url: str


class Part(BaseModel):
    """What one place said."""

    place: Literal["labels", "recalls", "reports", "manual"]
    status: Status = Status.ANSWERED
    text: str
    claims: list[Claim] = []
    citations: list[Citation] = []
    notes: list[str] = []
    source: str = ""


class Message(BaseModel):
    question: str
    # Set when a follow-up question was completed.
    understood: str = ""
    tools: list[Tool]
    notes: list[str] = []
    parts: list[Part]
    footer: str = FOOTER


def notes(plan: Plan, meanings: list[str]) -> list[str]:
    found = [f"{meaning}." for meaning in meanings if meaning]
    if len(plan.drugs) > MAX_DRUGS:
        found.append(f"I can check {MAX_DRUGS} drugs at a time, so I left out the others.")
    return found


def text_part(
    place: Literal["labels", "manual"],
    result: Answer,
    passages: tuple[Passage, ...],
    extra: list[str],
) -> Part:
    cited = sorted({n for claim in result.claims for n in claim.passages})
    return Part(
        place=place,
        status=result.status,
        text=result.text,
        claims=list(result.claims),
        citations=[_citation(n, passages[n - 1], place) for n in cited],
        notes=extra,
    )


def _citation(number: int, passage: Passage, place: str) -> Citation:
    return Citation(
        number=number,
        label=passage.label,
        company=passage.company,
        effective_date=passage.effective_date,
        section=passage.section,
        text=passage.text,
        # The manual is one long page, and each section has its own link.
        url=passage.source_url + (f"#{passage.section_code}" if place == "manual" else ""),
    )


def show(message: Message) -> str:
    """For the terminal."""
    lines = [f"I understood: {message.understood}"] if message.understood else []
    lines.append(f"Looked in: {', '.join(message.tools)}")
    lines += message.notes
    for part in message.parts:
        if part.place == "manual":
            lines.append("From the staff manual:")
        lines += [part.text, *part.notes]
        if part.citations:
            lines.append("\n".join(_show(citation) for citation in part.citations))
        if part.source:
            lines.append(f"Source: {part.source}")
    return "\n\n".join([*lines, message.footer])


def _show(citation: Citation) -> str:
    return (
        f"[{citation.number}] {citation.label} ({citation.company}), {citation.effective_date}\n"
        f"    {citation.section}\n"
        f"    {citation.url}"
    )
