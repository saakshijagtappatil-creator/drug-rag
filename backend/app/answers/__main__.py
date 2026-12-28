"""Ask questions in the terminal: `make ask`."""

from app.answers.answer import Status, answer
from app.answers.ollama import ModelError, Ollama
from app.config import get_settings
from app.db.session import get_engine
from app.ingest.embedding import BgeM3
from app.search.hybrid import Passage, Search
from app.search.rerank import BgeReranker

FOOTER = (
    "From FDA drug labels. This is not medical advice: ask a doctor or pharmacist.\n"
    "In an emergency, call your local emergency number (911 in the US)."
)


def describe(number: int, passage: Passage) -> str:
    return (
        f"[{number}] {passage.label} ({passage.company}), {passage.effective_date}\n"
        f"    {passage.section}\n"
        f"    {passage.source_url}"
    )


def main() -> None:
    settings = get_settings()
    print("Loading the search models...")
    search = Search(get_engine(), BgeM3(), BgeReranker())
    model = Ollama(settings.answer_model, settings.ollama_url)
    print(f"Answers come from {model.name}. Press Enter on an empty line to stop.")
    while question := _read():
        try:
            passages = search.find(question)
            result = answer(question, passages, model)
        except ModelError as error:
            print(error)
            continue
        print(f"\n{result.text}\n")
        if result.status is Status.ANSWERED:
            cited = sorted({number for claim in result.claims for number in claim.passages})
            print("\n".join(describe(number, passages[number - 1]) for number in cited))
        elif result.status is Status.REJECTED:
            print(f"Why: {result.reason}")
        print(f"\n{FOOTER}")


def _read() -> str:
    try:
        return input("\nQuestion: ").strip()
    except EOFError:
        return ""


if __name__ == "__main__":
    main()
