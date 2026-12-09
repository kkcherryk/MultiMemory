# MultiMemory: 3-minute demo

Every answer below was checked in a real run with Gemini (`gemini-3.5-flash-lite`). An LLM may word
things a little differently, but the facts and the decisions come from code.

## Before you start (5 minutes, once)

1. Start everything: `docker compose up`
2. Open http://localhost:3000, create an account, then make an API key that can read and teach
   (Settings, API keys). The first account owns the memories that existed before accounts did.
3. Load the three stories (about 15 LLM calls), with your key:

   ```powershell
   $env:MULTIMEMORY_API_KEY = "mmk_..."
   backend/.venv/Scripts/python scripts/seed_demo.py
   ```

   It prints what was decided for every text. Keep that terminal visible.
4. Reload the dashboard.

> The demo is clearest in an empty memory. If you taught it other things before, those show up too.
> To start empty, delete the database volume yourself: `docker compose down -v` deletes **all** data.

## The pitch (15 seconds)

"AI memory usually stores everything and hopes the LLM picks the right fact. MultiMemory decides
what happens to every new fact, keeps history, and can say why it believes what it believes."

## 1. A migration and a wrong claim (60 seconds)

Show the seed output for **Server ops**:

| Text | Decision |
|---|---|
| Server A was migrated to Python 3.12 | **Replaced** 3.10, "because it is 104 days newer" |
| Server A runs on Python 3.12 (team chat) | **Merged**, not stored twice. Confidence raised: a second source |
| Server A still uses Python 2.7 (forum) | **Rejected**: "forum (trust 0.40) is too weak to contradict 3.12 from monitor (trust 0.90)" |

Then in **Chat**, choose **Ask**:

- "What was Server A's Python version before it was decommissioned?" → 3.12 until 1 Oct, and
  before that 3.10, each with its source and dates.

Say: "Plain RAG would find 3.10, 3.12 and 2.7 and let the LLM guess. Here the wrong one was
rejected when it arrived, and history is kept, not overwritten."

## 2. A retirement and what it breaks (40 seconds)

- Ask: "Is Server A still running?" → "Server A has status decommissioned."
- Ask: "What depends on Server A?" → App X and Web Shop **may be affected**, with the path
  Server A → App X → Web Shop.
- Open **Memory graph**: Server A is retired, the two apps are marked as affected.

Say: "No sentence says that Web Shop needs Server A. The chain was found by following the
dependencies."

## 3. The personal assistant (30 seconds)

- Ask: "Where do I live?" → Hyderabad.
- Ask: "Which language do I use at college?" → Python. (JavaScript is for freelance work, so it is
  not mixed in.)
- Open **Timeline**, choose **user**: Delhi, then Hyderabad.

## 4. An old log that arrives late (30 seconds)

Seed output for **Out of order**: the February log arrived in November, but was **stored as history**:
"Ubuntu 22.04 from 05 Feb 2026 was later replaced by Ubuntu 24.04 on 01 Sep 2026. It arrived late."

- Ask: "Which Ubuntu did the billing server run on 1 March 2026?" → 22.04.

Say: "Arrival order does not decide what is current. Dates do."

## 5. A human decides (20 seconds)

Open **Conflicts**: "the billing server might run Debian 12, I am not sure" waits there, because a
doubtful remark may not replace a log. Choose **The new one is wrong**, give a reason, save. Then
open **Decisions**: the answer is logged as decided "by a human".

## Questions you may get

**"Does it work without the LLM?"** Reading needs one, but every page that only reads works without
it, and if the LLM is down, answers are written by code from the facts.

**"What if the LLM writes something wrong?"** Each sentence is checked against the fact that it
cites: names, values, dates, tense and denials. A wrong sentence is sent back once, then replaced by
one written by code.

**"How is this different from Mem0 or Zep?"** Others mostly store and search. This one decides,
keeps time, weighs sources, checks answers, and leaves doubtful cases to a human.

## Known limits (be honest if asked)

- "What is affected by the decommissioning of Server A?" was understood as a question about Server
  A's own facts in one run. "What depends on Server A?" works reliably.
- "Which Python does Server A use?" after the retirement can get "I don't know" plus what is known,
  instead of "nothing now, previously 3.12". Ask about "before it was decommissioned" instead.
- Explanations of a cascade show dates in UTC.
