# 5. How questions are searched, answered and scored

Date: 2026-12-28

## Search

- Postgres searches twice in one query: 30 chunks by meaning (BGE-M3 vectors) and 30 by words. Reciprocal rank fusion merges them. It uses only the place in each list, because the two kinds of score can't be compared.
- The word search joins the question's words with "or". Few chunks hold every word of a question.
- Near-identical chunks are dropped, but never when their numbers differ. One digit can be the whole difference between two doses.
- bge-reranker-v2-m3 reads the question beside each candidate and keeps the best 6.
- The access level is checked inside both searches, so restricted text is never even a candidate. Until phase 4 the only level in use is "public".

30, 30 and 6 are starting points. Limiting the search to the drug that the question names is built, but off, so that it can be compared with the baseline.

## Answers

- A local model in Ollama gets the 6 chunks at temperature 0, and must return a list of claims with the chunks that support each one.
- Code then checks that every cited chunk was provided, and that every number in a claim is in the text it cites. An answer that fails is not shown.
- The app says "I don't know" when the best chunk scores under 0.02, without calling the model. That number is a first guess, to be set from the baseline.
- Label text sits between markers that it can't close, and the instructions say to treat it as quoted text.

These checks can't prove an answer right. "10 mg" passes when the text says "10 mL", and a claim without numbers is not checked at all. The scores are there to show how often that happens.

## Model

`gemma4:12b` writes the answers. The plan named two larger models, but the Mac had 17 GB of free disk and each needs 16 GB or more. In the [first run](../evals/baseline.md) it got the facts right for 66 of 68 questions and said "I don't know" to all 12 that the labels can't answer.

One of the two failures was serious: asked for an adult's daily limit of IV acetaminophen, it gave only the limit for 50 kg and over. Version 2 of the instructions asks for every group that fits the question. That [fixed it](../evals/prompt-2.md) and nothing got worse: 67 of 68.

## Scoring

- The golden set has 80 questions. Fifty have an answer and a quote from the label, 10 can't be answered from the labels, and 20 reword some of these the way people really type, with typos and brand names. The project owner approved them on 2026-12-28, after each answer was compared with its label text. No one with medical training has reviewed them, so the scores show agreement with the labels, not medical correctness.
- A search counts as right when a chunk of the same drug holds the quote. Section numbers would break when a label changes.
- No second model fits beside it yet, so nothing has judged whether each claim is supported by its text.
- Facts such as "4,000 mg" are checked by code. Whether claims are supported is judged with Ragas, by the model that did not write the answer. A small judge makes mistakes, so the report shows its reasons.
- A change must reach the pass marks in `backend/app/evals/marks.py`: the right section and the right facts for 64 of 68 questions, and "I don't know" to all 12 that the labels can't answer. The project owner approved them on 2026-12-28.
- One large model is loaded at a time. Every step is saved, so a stopped run carries on.

## Consequences

- Full scoring runs on the Mac, because it needs the models. CI also runs the golden questions through the search query, on a small saved sample of chunks and vectors. That catches a broken query, but not a worse model.
- Ragas brings many packages, so it is only installed for scoring and in CI.
- The code calls Ollama directly, behind a small interface. Phase 4 puts LiteLLM there.
