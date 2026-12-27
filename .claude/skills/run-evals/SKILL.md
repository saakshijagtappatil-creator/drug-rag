---
name: run-evals
description: How to score answer quality against the golden questions and report it. Use after a change to retrieval, prompts, models or the agent, and before a merge.
---

# Running evals

The eval command arrives in phase 2. Until then, use this to design it, and don't report scores.

## Rules

- A person verifies every golden question and answer. Never edit them, or a threshold, to get a pass.
- Compare with the recorded baseline on the same questions, model and settings.
- Turn the answer cache off, or you score old answers.
- Use the local model. A paid run needs a person's approval first.

## What to measure

| Measure | Question it answers |
| --- | --- |
| Retrieval recall | Was the right label section among the results? |
| Faithfulness | Is every claim supported by the cited section? |
| Citation accuracy | Does each citation point to the section it claims? |
| Correct refusals | Did unanswerable questions get "I don't know"? |
| Time to answer | Is it still usable? |

## Report

1. One line: better, worse or the same, and whether it meets the thresholds.
2. A table with the baseline, the new score and the difference.
3. Every question that passed before and fails now, with its answer and the expected section.
4. The commit, model, prompt version and date.

Call out any wrong dose, missed contraindication or missed boxed warning by itself, even when the
average went up. If a difference is only one or two questions, say it may be noise.
