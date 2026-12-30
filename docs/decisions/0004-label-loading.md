# 4. How drug labels are chosen, split and stored

Date: 2026-12-28

## Choosing labels

DailyMed has over a thousand labels for ibuprofen alone. We load up to three per drug: the most common prescription form, another form, and an over-the-counter label. Original makers come before generics, and companies that only repackage come last. Homeopathic and unapproved over-the-counter products are left out, and so are labels that don't say what the drug is for.

The result is a file in Git, `labels.csv`, so everyone loads the same labels and a person can review them.

The 299 drug names in `drugs.txt` were picked by hand as common drugs. They don't come from a published ranking, so some common drugs may be missing. The names only decide which labels are loaded: every fact comes from the labels. Phase 7 takes the names from DailyMed instead.

## Splitting

- A chunk is about 500 tokens and never crosses a section, so a citation always points to one section.
- Each chunk carries its drug and section titles. "The maximum dose is 10 mg" is useless without them.
- A long table repeats its headers in every chunk, and a row is never cut. A dose without its header is dangerous.
- A nameless part joins the section above it, because a citation needs a name.
- Package pictures and "recent major changes" are stored but not searched.

## Storing

- IDs come from the label's own ID, so loading twice changes nothing.
- Old versions keep their sections. Only the current version has chunks, so search can't find outdated text.
- A label with an unreadable boxed warning is refused and listed in `load_errors`.
- `PARSER_VERSION` goes up when the parser's output changes. The next load then reads every label again, and keeps the vectors of chunks that didn't change.

## Embedding

BGE-M3 at a fixed version, through sentence-transformers, on the Mac's GPU. Only its dense vectors are used, because Postgres does the keywords. The model name is stored with each vector, so a different model replaces them all.

## Consequences

- Labels don't update by themselves. `DailyMed` is asked again only with the pipeline's `refresh` setting.
- "Drug" means the ingredient without its salt. Labels are grouped by the exact salt, form and route, because salts can be dosed differently.
- Pictures, such as chemical structures and charts, are lost. Their captions stay.
