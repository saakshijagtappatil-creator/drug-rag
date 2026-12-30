# 6. How the agent works

Date: 2026-12-29

## Steps

- LangGraph runs fixed steps: understand the question, find the drugs, look in the chosen places, reply. The model picks the places once. It can't choose a next step, so a question can't send the agent in circles, and each tool runs once at most.
- One model call does three jobs: it completes a follow-up question, lists the drugs and picks the tools. If its reply makes no sense, the question goes to the labels, as before.
- The first question of a conversation keeps its own words. A completed question that contains a number nobody wrote is dropped.
- LangGraph keeps the last 5 questions of a conversation in memory, never the answers. They are gone when the program stops. Phase 4 saves conversations in Postgres.
- LangSmith tracing is switched off in the code, because it would send questions to an outside service.

A free agent, where the model decides after every step what to do next, was the other option. It handles unusual questions better, but it is slower, harder to test, and a small local model gets lost more easily.

## Tools

| Tool | Source | Who writes the answer |
| --- | --- | --- |
| labels | Our database | The model, with the checks from decision 5 |
| interactions | Our database, each named drug's own labels | The model, with the same checks |
| recalls | openFDA enforcement reports | Code |
| reports | openFDA adverse events | Code |

- Code writes the recall and report answers, so a model can't change a number or soften a warning.
- An interaction question reads the labels of every named drug, because often only one of the two labels has the warning. It reads whole labels, since a contraindication counts too.
- Some limits are always stated. A report doesn't prove a cause or show how common a problem is. Finding no recall doesn't prove that there is none. Not finding an interaction doesn't make it safe.
- When the FDA's service fails, the reply says that it couldn't check. The label answer still appears.

## Drug names

- Names come from our labels first. If they don't know one, openFDA's product list gives the ingredients: Eliquis is apixaban. The search and the model then see both names, which phase 2 lacked.
- The FDA only gets a drug name, never the question. The name must appear in what the person wrote and have at most four words. This can't fully rule out that the model takes another word from the question for a drug.
- Recalls are searched under both the product names and the ingredients, because many FDA records don't have the ingredient filled in. The total counts matching records, and one recall can have many.

## A dose rule that went missing

In the [first scoring](../evals/agent.md), the agent gave the daily limit of IV Tylenol for people of 50 kg and over, and left out the lower limit under 50 kg. The label text was there, but the model skipped half of it. Phase 2 had fixed this with an instruction, and a few extra words in the question were enough to undo that.

So code now looks for it. When an answer covers only one side of a body weight, and the cited text has a rule for the other side, the model gets one more try. If the rule is still missing, the reply says that it isn't complete and where to read the rest. This only covers body weight. Kidney function and age are written in too many ways for a simple check.

## Scoring

50 questions check the first step alone: the tools, the drugs and the completed follow-ups. The 80 golden questions then run through the whole agent and must still reach the marks from phase 2. The tool choice must be right for 46 of 50. The project owner set that mark on 2026-12-30. Both need the local model, so they run on the Mac.

The [second scoring](../evals/agent-2.md) had the right tools for 49 of 50 questions, the right facts for 68 of 68 and "I don't know" for 12 of 12. The check on body weight was written after one of these questions failed, so 68 of 68 looks a little better than it would on new questions. The slowest answer took 123 seconds, against 24 before. The cause is not known yet. CI tests the code with saved FDA replies and a stand-in model.
