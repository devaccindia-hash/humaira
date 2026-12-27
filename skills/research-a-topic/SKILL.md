---
name: research-a-topic
description: Look something up properly on the internet and give a short, spoken summary (news, people, products, how-to, prices).
---

1. Call `search_web` with a precise query. If the question is about something recent, put the current month and year in the query.
2. Pick the one or two most trustworthy results and call `read_webpage` on each. Do not answer from the search snippets alone.
3. If the two pages disagree, say so and say which one you trust more and why.
4. Answer in three or four spoken sentences: the direct answer first, then the one detail that matters most. No lists, no links read aloud.
5. Offer once to go deeper or to save the answer as a note (`save_note`).
