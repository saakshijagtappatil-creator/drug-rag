"""One question and its reply, as people see it and as a conversation saves it."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.agent import replies
from app.agent.understand import MAX_DRUGS, Kind, Plan, Tool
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
    effective_date: date | None
    section: str
    text: str
    url: str


class Part(BaseModel):
    """What one place said."""

    # "guidance" is for a question that no source can answer, such as an emergency.
    place: Literal["labels", "recalls", "reports", "manual", "guidance"]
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
    # Written for a visitor: everyday words, and the details only after a click.
    plain: bool = False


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


def plain_part(part: Part, result: Answer | None, used: int) -> Part:
    """Rewrites a part for a visitor. `used` is how many citation numbers are already taken."""
    text = part.text
    if result and result.status is Status.NOT_FOUND:
        text = replies.PLAIN_NOT_FOUND
    elif result and result.status is Status.REJECTED:
        text = replies.PLAIN_REJECTED
    new = {citation.number: used + n for n, citation in enumerate(part.citations, start=1)}
    return part.model_copy(
        update={
            # A number in brackets that is no citation stays as it is.
            "text": re.sub(r"\[(\d+)\]", lambda m: f"[{new.get(int(m[1]), m[1])}]", text),
            "claims": [
                Claim(text=claim.text, passages=[new[n] for n in claim.passages])
                for claim in part.claims
            ],
            "citations": [
                citation.model_copy(update={"number": new[citation.number]})
                for citation in part.citations
            ],
        }
    )


def guidance(question: str, kind: Kind) -> Message:
    part = Part(place="guidance", text=replies.GUIDANCE[kind])
    return Message(question=question, tools=[], parts=[part], plain=True)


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
    if message.plain:
        return _show_plain(message)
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


def _show_plain(message: Message) -> str:
    lines = [f"I understood: {message.understood}"] if message.understood else []
    lines += message.notes
    sources = []
    for part in message.parts:
        lines += [part.text, *part.notes]
        for citation in part.citations:
            # The address of an FDA record is a long search. The website links it.
            link = f"\n    {citation.url}" if part.place == "labels" else ""
            sources.append(f"[{citation.number}] {citation.label}{link}")
    if sources:
        lines.append("Where this comes from:\n" + "\n".join(sources))
    return "\n\n".join([*lines, message.footer])


def _show(citation: Citation) -> str:
    return (
        f"[{citation.number}] {citation.label} ({citation.company}), {citation.effective_date}\n"
        f"    {citation.section}\n"
        f"    {citation.url}"
    )
