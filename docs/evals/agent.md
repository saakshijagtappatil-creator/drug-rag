# Tool choice: agent

gemma4:12b, instructions 1, questions 2649159590d8.

| What | Right |
| --- | --- |
| Looked in the right places | 49 of 50 |
| Picked out the right medicines | 48 of 50 |
| Completed the follow-up question | 9 of 10 |

## What went wrong

- Question 7: can kids take zyrtec
  - Expected labels; zyrtec
  - Got labels; zyrtc
- Question 45: And Tylenol instead?
  - Expected interactions; Tylenol, warfarin
  - Got interactions; Tylenol, ibuprofen, warfarin
  - Completed as: Can I take Tylenol instead of ibuprofen with warfarin?
- Question 50: and Crestor?
  - Expected recalls; Crestor
  - Got labels; Crestor
  - Completed as: What is the usual adult dose of Crestor?

# Scores: agent

2026-12-29, commit 0291ec9ec8, prompt version 2, 80 questions (68 the labels can answer). One question more or less may be noise.

## Search

| Measure | Score |
| --- | --- |
| Right section among the passages | 99% |
| Right section in first place | 75% |

Missed:

- 75. highest trulicity dose for a teenager with diabetes Expected: Trulicity, 2 DOSAGE AND ADMINISTRATION > 2.2 Pediatric Dosage

## Answers

| Measure | gemma4:12b |
| --- | --- |
| Right facts | 99% |
| Cites the right section | 99% |
| Supported by the cited text | not judged |
| Says "I don't know" when it should | 100% |
| Says "I don't know" when it should not | 0% |
| Time to answer, middle and slowest | 16 s, 24 s |

## By type of question

| Type | Right section found | Right facts, gemma4:12b |
| --- | --- | --- |
| fact (25) | 100% | 100% |
| warning (10) | 100% | 100% |
| look-alike (10) | 100% | 100% |
| everyday (5) | 100% | 100% |
| reworded (18) | 94% | 94% |

## Check these answers: gemma4:12b

### Wrong or incomplete, look at these first

- 73. (reworded) how much iv tylenol can an adult get in 24 hours Expected: It depends on weight. At 50 kg or more: 4,000 mg in 24 hours. Under 50 kg: 75 mg/kg in 24 hours, up to 3,750 mg. Both limits count acetaminophen from every route and every product. It said: For adults and adolescents weighing 50 kg and over, the maximum daily dose of acetaminophen of 4,000 mg per day (includes all routes of administration and all acetaminophen-containing products including combination products). For adults and adolescents (13 years and older) weighing greater than or equal to 50 kg, the maximum total daily dose of acetaminophen (by all routes) is 4,000 mg in 24 hours. (not found: 75 mg/kg)

### Answered, but the labels don't say

None.

### Said "I don't know", but the labels do say

None.

## Settings

- Golden set: 9a0faa2d1c9b
- Search: {'by_meaning': 30, 'by_words': 30, 'keep': 6, 'rank_constant': 60, 'match_drug': False}
- Lowest score that counts: 0.02
- Models: BAAI/bge-m3@5617a9f, BAAI/bge-reranker-v2-m3@953dc6f
