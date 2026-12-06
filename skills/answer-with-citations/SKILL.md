---
name: answer-with-citations
description: Answer questions about Ravi Distribution's supplier invoices, purchase orders and goods received notes from the paper-trail warehouse, with every number cited to its PDF page and box and checked before it is shown. Use for supplier totals, sales tax, three-way match problems, quantities received, or any number from these documents.
---

# Answer with citations

The paper-trail server's instructions hold the rules (cite every number, do sums in SQL,
name documents by their printed numbers, ask back when the question is unclear). Follow
them, and work in this order:

1. **Find the numbers.** Use the warehouse tools: `list_tables`, `describe_table`, then
   `run_query`. Join `trail.field_provenance` to get the `field_id` of every value you use.
   Do all arithmetic in SQL.
2. **Write the answer** as an Answer: `answer` (plain words), `numbers` (each number in the
   text with its `field_ids` and `kind`: value, sum, count or other) and `question_back`.
3. **Check it.** Call `check_answer(question, answer)`. If `problems` is not empty, fix each
   one (a wrong field_id, a number left uncited, a value that does not add up) and check
   again. Never show an answer that still has problems; say what you could not fix instead.
4. **Admit doubt.** If `check_answer` returns `doubt`, put that line first, word for word.
   It names the documents still in review and the range the number could really be.
5. **Reply, then show the trail.** Give the answer in plain words, then call
   `open_paper_trail(question, answer)` and give the person the file path, so they can
   click any number and see where it was read.

If the question is unclear, ask back first (the `question_back`) and run no checks.
