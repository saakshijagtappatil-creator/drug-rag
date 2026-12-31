# 9. Simple answers for visitors

Date: 2026-12-31. Status: accepted, not scored yet.

## Problem

Visitors got text for experts: "Class II", "contraindicated", long addresses. They need a short answer in everyday words, and the facts must stay exact.

## Choice

- **One question, two wordings.** Staff keep the detailed answer. For everyone else the model gets extra writing rules on top of the same instructions. The checks on numbers and citations are the same for both.
- **"Contraindicated" becomes "must not".** A softer word, such as "should not", would weaken the rule.
- **Recalls and reports stay without a model.** Plain code writes the short text, so no model can change a fact. The full FDA text is behind the citation.
- **Emergencies come first.** Clear cases, such as "I took too many pills", are caught by fixed patterns before any model runs, so the answer is instant and works when Ollama doesn't. The model looks for the others.
- **Personal decisions go to a doctor.** The model that picks the tools also says whether a question asks for facts, personal advice or emergency help. When unsure, it picks facts.

## Instead of

- A second model call that rewrites the detailed answer: twice the time, and one more chance to change a fact.
- Fixed patterns for everything: people describe trouble in too many ways.

## Consequences

- The golden questions now score the visitor's wording, because they are asked without staff rights. The detailed wording still uses the old instructions.
- Four golden questions expected the word "contraindicated". They now also accept "must not". The project owner approved this on 2026-12-31, and nothing else in the set changed.
- The model can miss an emergency or see one that isn't there. `make eval-agent` checks 22 examples, and every answer ends with the emergency number.
- Ollama gets a second try after a server error, because one error 500 stopped a scoring run.
