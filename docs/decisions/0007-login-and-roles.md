# 7. Login, roles and saved conversations

Date: 2026-12-30

## Who may read what

| Role | FDA labels, recalls and reports | Staff manual |
| --- | --- | --- |
| public | Yes | No |
| pharmacist | Yes | Yes |

- The filter is inside the search query, so Postgres never returns staff text to a public user. The model can't leak what it never saw. Filtering the results afterwards was the other option, but one forgotten place would leak.
- The access level is set from the document type when it is loaded. Nobody has to remember to mark a staff document.
- The manual is searched on its own, after the FDA sources. The label answers are therefore the same for both roles, and the scores from phase 2 and 3 still count. It costs a pharmacist one more search, and one more model call when the manual fits the question.
- The manual has its own cut-off, 0.005, where labels have 0.02. It states general rules without drug names, so right sections score lower: the recall section got 0.015 on the Mac. The model still decides whether the text answers the question.
- Names of staff documents are left out of the drug name lookup, because everyone sees its results.

## The staff manual

The first plan had made-up documents. The project owner asked for real ones. We use the pharmacy chapter of the [Indian Health Service manual](https://www.ihs.gov/ihm/pc/part-3/p3c7/), written for pharmacy staff in US government clinics. Works of the US government [have no US copyright](https://uscode.house.gov/us/usc/t17/s105/).

Anyone can read it online, and the app says so. It stands in for a private document, to show that the login keeps documents apart. The text is [in this repo](../../backend/app/ingest/data/staff_manual.md), copied on 2026-12-30 and compared word by word with the page. A secret document must never be stored that way.

## Login

- A pharmacist needs a name, a password and an employee ID. Postgres itself refuses a pharmacist without an ID, and a public user with one. An employee ID is not a secret, so the password still does the protecting.
- Passwords are stored as scrypt hashes, which are slow on purpose. A wrong login never says which part was wrong. After 5 failures for one name, that name waits 15 minutes. Someone could use that to lock a user out for a while, which is fine for a demo.
- A login is a random token that ends after 12 hours. Postgres keeps only its hash. A JWT was the other option, but it keeps working until it expires, even after a logout or a lost role.
- The role is read from the database for every request. A request that names a role is refused.
- The token travels in a header and not in a cookie, so another website can't use it. Phase 6 decides how the browser keeps it.

## Saved conversations

- LangGraph saves them in Postgres, encrypted with a key from `.env`. Whoever copies the database can't read them. Whoever also has the key can.
- LangGraph's Postgres saver encrypts lists and objects, but writes plain text and numbers as they are. The question would have been readable, so only two lists are saved: the last questions and the messages. A test reads every table and looks for the question.
- Every conversation has one owner. Someone else's looks the same as one that doesn't exist. It also belongs to the role its owner had, so a pharmacist who loses the role loses the old answers too.
- With another key, older conversations can't be opened or listed. New ones work.
- After 30 days without use it can't be opened, and it is deleted the next time the app starts.

## Logs and traces

- The activity log has the user, time, action, tools, result and duration. It never has the question, the answer or a name that failed to log in, since people type passwords in the wrong box. Removing health words from the text was the other option, but that always misses some.
- Phoenix (LangSmith since [decision 8](0008-langsmith.md)) gets step names, times and token counts. The code has a short list of what may be sent and refuses the rest. Error messages are left out, because they can quote a question.

## Models

- All model calls go through LiteLLM. Ollama gets the same request as before, which a test checks.
- LiteLLM is fixed at one version, 1.113.7, with checksums. [Two hacked versions](https://docs.litellm.ai/blog/security-update-march-2026) were published in March 2026, so we don't take one that is only days old.
- A paid model needs three things: a switch, a key and a model name. The highest possible cost of a call is written down before the call, and a call that could pass $3 in total is not made. A failed call keeps its highest cost. A model without a known price is refused. Nothing switches to a paid model by itself.
- The record of paid calls can't be removed by undoing the migration. Someone who can change the database could still remove it, so the key itself needs a $3 limit at OpenRouter too.

## Limits

- Questions wait their turn, because the models share one GPU. Each user can have one question waiting, and five in total. More are refused, so the rest of the API keeps working.
- There are two fixed roles and no page to manage users.
- This is not ready for patient data. That needs a security and compliance review.
