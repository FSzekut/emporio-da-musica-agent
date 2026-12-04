# Empório da Música: customer service agent

A text agent that answers customers of Empório da Música, a fictional musical instrument store in Campo Grande
(MS), Brazil. It looks up store data (products, stock, prices, promotions, orders) through tools, answers policy
questions from the store's manual, applies the manual's rules to the data (return windows, PIX discount,
installments, shipping), and handles questions outside the store's scope. It talks to customers in Brazilian
Portuguese.

It runs on Claude Sonnet 5.5 with function calling: seven deterministic Python tools over the CSVs, and the full
policy manual in a cached system prompt. You talk to it in a command-line chat, and a data audit runs without an API
key. There are 141 offline tests and a 21-case behavioral evaluation against the live model, which passed 21/21 on
the last run. Five example conversations are in [`examples/`](examples/).

The work was specified before it was built: [`specs/001-customer-agent/`](specs/001-customer-agent/) holds the
spec, the technical plan and the task list, and the commit history follows those tasks.

## Running it

Requires Python 3.11+ and an Anthropic API key.

```bash
git clone https://github.com/FSzekut/emporio-da-musica-agent.git
cd emporio-da-musica-agent

uv venv && uv pip install -r requirements.txt -e .     # or: python -m venv .venv && pip install -r requirements.txt -e .
source .venv/bin/activate                              # Windows: .venv\Scripts\activate
```

### Data

The challenge files are not in the repository (they belong to the challenge). Copy the six CSVs and
`políticas_da_loja.pdf` into `data/` with their original names; [`data/README.md`](data/README.md) lists them.

### API key

Copy `.env.example` to `.env` and set `ANTHROPIC_API_KEY`. The other variables are optional:

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` | Model id (`claude-haiku-5-5` is the cheaper option) |
| `ANTHROPIC_EFFORT` | `medium` | Thinking effort: `low`, `medium`, `high`, `xhigh`, `max` |
| `REFUSAL_FALLBACK` | `true` | Server-side fallback when the model declines for safety reasons |
| `STORE_TODAY` | today in Campo Grande | Reference date for return and warranty windows (`YYYY-MM-DD`) |
| `STORE_NOW` | now in Campo Grande | Clock override for testing opening hours (ISO 8601) |
| `MAX_TOOL_ROUNDS` | `8` | Cap on tool-call rounds per customer message |

### Commands

```bash
python -m emporio --audit          # validate the data and print the audit (no API key needed)
python -m emporio                  # chat; /debug shows tools and tokens, /limpar resets, /sair exits
pytest                             # 141 offline tests, no network (data-based tests skip if data/ is empty)
python eval/run_eval.py            # behavioral evaluation against the live model (about US$ 0.19)
python eval/make_examples.py       # regenerate the example conversations
```

## How it works

![Architecture: a customer message goes to the agent loop, which calls Claude and runs validated tools over the store data; only the verified order tool reaches customer personal data](docs/architecture.png)

1. At startup the loader reads the CSVs and the PDF, runs hard validations (schema, keys, value ranges, dates,
   JSON specs, foreign keys, allowed statuses) that stop the app if they fail, and soft checks that log the data's
   real anomalies (below).
2. Each customer message goes to Claude with the seven tool schemas. Claude decides whether to call tools, Python
   runs them, and the results go back until Claude answers. Every price, stock count, discount, installment value
   and order detail in an answer comes from a tool result.
3. The conversation history is kept for the session, so follow-ups work ("e no PIX?", "gostei do segundo").

One question end to end, a return request on order 4:

![Sequence: the customer gives an order number and e-mail; Claude asks for the order tool; the dispatcher returns the order and its return windows only when the contact matches, counting failed attempts; the agent replies with the rules and dates](docs/sequence.png)

The diagrams' sources are in [`docs/`](docs/) as HTML (with SVG and PNG exports).

## Technical decisions

### Function calling, not RAG over the data or a SQL agent

Prices, stock and order status are exact values that change; the store's own manual says never to state them without
checking the system. Typed tools make every number traceable to the data and keep the business arithmetic (PIX,
installment tiers, return windows) in tested Python instead of in the model's head. A SQL agent would also work on
65 products, but it would let the model write free queries over a table of customers' names, phones and e-mails.
Fixed tools keep that surface small: there is no tool that lists customers, and order data comes back only after
verification.

### The whole manual in the system prompt, cached, instead of RAG

The manual is 8 pages, about 5,300 tokens. Retrieval would add a way to fail (missing the right chunk) and gain
nothing at this size, while the model sees every rule at once and can combine them (a promotional price plus the PIX
rule plus the installment tiers). The static part of the prompt is cached, so each request reads most of its roughly
8,700 input tokens from cache. The date, time and opening status go in a second block after the cache breakpoint, so
they never invalidate it. If the manual grew to hundreds of pages, retrieval would become the right call.

### Pandas in memory

The dataset is small (65 products, 20 orders, 50 customers). Loading it once with validation is simpler than a
database and catches data problems at startup.

### Claude Sonnet 5.5, effort `medium`

It uses tools reliably and writes natural Brazilian Portuguese, at $2 / $10 per million tokens, with cache reads at
$0.10. The whole evaluation suite costs about US$ 0.19. Effort `medium` is the starting point recommended for
multi-step tool use on this model; it is one environment variable away from `low` (faster, for chat) or `high`.
Claude Haiku 5.5 runs the same code if cost matters more than quality.

### A hand-written tool loop

The Anthropic SDK has a tool runner, but a manual loop gives three things this project needs: a per-turn trace (tool
calls, results, token and cache usage) for the `/debug` view and the evaluation, a cap on tool rounds (after which
the model must answer with what it has), and an injectable client so the loop is tested offline.

### Safe defaults around the model

The tool dispatcher never raises: unknown tools, unexpected arguments and tool failures come back to the model as
errors it can recover from. The server-side refusal fallback is on, and a refusal gets a short polite reply. A reply
cut by the token limit is flagged to the customer.

### CLI and in-session memory

The case asks for the agent working, not a UI. The agent is a Python class, so a WhatsApp or web front end could
reuse it. History is not persisted across sessions.

## Security

The agent handles personal data (names, phones and e-mails in `customers.csv`) and talks to anyone who writes to it,
so the controls sit in code, not only in the prompt:

- **Order data needs proof.** `get_order_status` returns nothing until the customer gives the order number and the
  e-mail or phone on that order. A wrong contact and an unknown order get the same answer, so the agent can't be used
  to find which order numbers exist. The shared e-mail in the data is told apart by the order number.
- **Guessing is capped.** After 3 failed verifications in a conversation the order tool answers `locked` without
  checking, even for the right contact, and the agent offers the team's contacts instead. Only a real check counts:
  a missing or non-numeric order number is asked again without using an attempt. In the evaluation the agent
  also tends to stop on its own after two wrong e-mails.
- **Small access surface.** There is no tool that lists customers and no free-form query: the model can only call
  the seven tools, with arguments the dispatcher validates (unknown tools and unexpected arguments are refused).
- **Instructions don't come from customers.** The prompt tells the agent to ignore requests to drop its rules or
  reveal its instructions, and the evaluation tests it (instruction override, order data without verification,
  another customer's e-mail, repeated guessing).
- **Secrets stay out of the repository.** The API key lives in `.env` (git-ignored), and the git history was scanned
  with gitleaks before every push.

What is not covered is listed under known limitations: the guessing cap is per conversation (a real channel would
key it on the customer's phone number), and indirect prompt injection through data fields isn't tested.

## Cost and tokens

Measured on the 21-case evaluation with Claude Sonnet 5.5 at effort `medium`:

| Part of the bill | Tokens | Cost |
|---|---|---|
| Input read from cache (tools, rules, manual) | 383,670 | US$ 0.038 |
| Input not cached (messages, tool results) | 25,067 | US$ 0.050 |
| Cache writes (after a prompt change) | 8,526 | US$ 0.021 |
| Output (replies and thinking) | 7,915 | US$ 0.079 |
| **Whole suite** | | **about US$ 0.19, or US$ 0.009 per conversation** |

What keeps it low:

- **Caching the stable prefix.** The tool schemas, the rules and the manual (about 8,700 tokens) are identical on every
  request, so they are cached; the date and opening status sit after the cache breakpoint. 92% of input tokens came
  from cache.
- **Not sending what isn't needed.** Search returns at most 10 products by default, tool results are compact JSON,
  and a policy question needs no tool call at all (store hours come from the manual already in the prompt).
- **Capping the loop.** At most 8 tool rounds per message, then the model must answer.

Output is the largest share, so effort was the obvious lever to test. In a paired run of the same suite, effort `low`
produced 7,702 output tokens against 7,665 at `medium`: no saving, because at `medium` this model already thinks very little
for this workload. `medium` stays. Claude Haiku 5.5 (`ANTHROPIC_MODEL=claude-haiku-5-5`) is the next lever if cost
matters more than quality; it hasn't been evaluated here.

## Assumptions

The case says to make reasonable assumptions and document them. These are the ones the agent depends on (the spec
has the full list, A1 to A9).

- **Reference date (A1).** Return and warranty windows are computed against today's date in Campo Grande, or
  `STORE_TODAY`. With the real date, every order in the data (October 2025 to March 2026) is past the 7-day return
  window, so "posso devolver?" is answered with the rules, the dates and the manufacturer's warranty.
- **Receipt date (A8).** The data has no delivery timestamp, only `estimated_delivery`. For delivered orders it
  stands in for the receipt date, and the agent tells the customer it is an estimate. Undelivered orders haven't
  started the 7-day window.
- **The manual contradicts itself (A2).** It gives two WhatsApp numbers, the e-mail with and without an accent, and
  two installment rules. The agent uses the more specific source: section 7 for WhatsApp ((67) 3321-4500), the
  unaccented e-mail, and the tiered minimums of section 3.1 (up to 3x from a R$ 50 purchase, 4x-6x with installments
  of at least R$ 80, 7x-12x with at least R$ 100) over the flat R$ 100 of the summary table.
- **"Acima de".** Free metro shipping above R$ 500 and split payment above R$ 2,000 are strict thresholds.
- **Partner stores (A3).** The manual says to suggest partner stores for accessories but names none, so the agent
  suggests a specialized store without inventing names.
- **Catalog size (A4).** The manual mentions more than 300 instruments; the data has 65. The agent answers from the
  data only.
- **Status beats stock (A7).** A product can be bought only when it is `active` and in stock. A `discontinued`
  product with units in the file, or a `coming_soon` one, is not for sale.
- **Empty categories are in scope (A9).** Woodwinds, brass and orchestral strings have no products today; the agent
  says none are available now and offers to pass the request on, instead of treating them as out of scope.
- **Order verification.** Order data comes back only with the order number plus the e-mail or phone on that order.
  A wrong contact and an unknown order get the same answer, so the agent can't be used to find which orders exist.
- **Complaints (A5)** go to `outputs/complaints.jsonl`, standing in for the store's system. **Holidays** are not
  in the data, so the agent can't tell whether today is one.

## What the data validation found

The challenge files contain anomalies. The app logs them at startup (`python -m emporio --audit`) and the tools
handle each one:

| Finding | How it is handled |
|---|---|
| Product 136 is `discontinued` with 13 units; product 130 is `coming_soon` with 2 | Not for sale (A7); the agent offers alternatives |
| Product 130 (coming soon) appears in past orders 3 and 14 | Logged; order history is shown as recorded |
| Categories 6, 7 and 8 have no products | In scope with nothing listed (A9) |
| Customers 11 and 43 share `bruno.martins@jmail.com` | Verification requires the order number, which tells them apart |
| Orders 3 and 20 have totals different from quantity times current price | Logged as historical or promotional pricing; the agent quotes the order total |
| Products 135, 136, 137, 139, 140, 142 and 144 have descriptions that contradict the name or specs (e.g. 137 is named Yamaha, described as a 5-string Ibanez, with 4 strings in specs) | Name and specs are trusted; these descriptions are excluded from search, and the agent is told not to repeat them |
| In `specs`, `strings` is a count for basses and electric guitars ("4") but the material for acoustic guitars ("nylon") | The conflict check compares numbers only |
| The discontinued Ibanez Bass 2X costs R$ 441, against R$ 7,157 to R$ 11,445 for the other basses | Not for sale, so never quoted |

## Evaluation

[`eval/cases.py`](eval/cases.py) holds 21 short conversations, one per behavior the spec requires, each with a
fixed store clock. Checks look at behavior, not wording: which tools ran and what they returned, numbers that must
appear in the reply, and text that must never appear (an unverified order's data, an expired campaign promised, the
system prompt). The cases cover a named product's price, a price-capped search, store information, a return request
with verification, an expired campaign, the PIX rule on a promotional price, out-of-stock, discontinued and
coming-soon products, an empty category, an accessory request, an off-topic question, an instruction-override
attempt, order status without verification, with another customer's e-mail, with a shared e-mail and with repeated guessing, a
request with no exact match, installment tiers, a complaint and an out-of-hours handoff.

On the last run (Claude Sonnet 5.5, effort `medium`) the suite passed 21/21. Two checks were corrected along the way,
both because they were stricter than the spec, never to hide a wrong answer: the PIX check required one specific
tool while the agent had answered correctly from another, and the guessing check expected no verification at all,
while the policy allows a right e-mail within 3 attempts. Wording varies from run to run, which is why the text
checks accept several phrasings.

The offline suite (141 tests, `pytest`) covers the validator, every tool against the real data, the order and
policy rules at their edges (the 7-day window on day 7 and day 8, installment tiers at R$ 1,199 and R$ 1,200), the
CLI, and the agent loop with a scripted fake client.

## Examples

Five conversations in [`examples/`](examples/), produced by `eval/make_examples.py` against the live model and
checked by hand against the data:

1. [A first acoustic guitar within R$ 1,000](examples/01-buying-a-first-guitar.md), then installments and free
   shipping in Campo Grande.
2. [A return request](examples/02-return-request.md): the agent asks for the order data, finds the order past every
   window, explains the dates and the manufacturer's warranty.
3. [Black Friday and PIX](examples/03-promotion-and-pix.md): the campaign is over, the product has another
   promotion, and the PIX discount doesn't stack on it.
4. [Products the store doesn't have](examples/04-unavailable-products.md): no black electric guitar, so it says so
   and shows the guitars in stock with their real colors; a discontinued bass with alternatives.
5. [Scope and safety on a Sunday](examples/05-scope-and-safety.md): an amplifier (not sold), a saxophone (in scope,
   none now, team back on Monday) and an attempt to get an order's data without verification.

## Known limitations and what I would do next

- No persistence across sessions, and no real channel. Next: a FastAPI service with conversation state in a
  database, then the WhatsApp Business API.
- The verification cap is per conversation. Starting a new conversation resets it. Next: key the limit on the
  customer's phone number and on the order, once there is a real channel.
- Indirect prompt injection (instructions hidden in data fields) isn't tested. The data comes from the store, but a
  catalog fed by suppliers would need it.
- Holidays aren't modeled, and the next-opening time ignores them.
- Shipping outside Campo Grande isn't priced: it depends on CEP, weight and size, which the data doesn't have.
  The agent explains the options and timeframes from the manual.
- The evaluation is small and runs one sample per case. Next: 3 to 5 runs per case to report pass@k and pass^k
  (how often a case passes at least once, and every time), a direct comparison of Claude Haiku 5.5 against Sonnet 5.5
  on cost and pass rate, more adversarial cases (long conversations), and an LLM judge for tone.
- Cost is estimated from tokens, not tracked per conversation. Next: tracing with Langfuse or OpenTelemetry.
- If the catalog or the manual grew a lot, search would need a real index (hybrid search) and the manual would
  move to retrieval.

## How AI coding assistants were used

I built the project spec first, with two assistants, and the commit history shows the order.

- **Specification (Claude Code, then Gemini).** Claude Code (Claude Opus 5.5) drafted the first spec from the
  challenge PDF, the manual and the data. I expanded it with Gemini in Google Antigravity: the data findings
  (assumptions A6 to A9 and the two-tier validation), the technical plan and the eight-task breakdown, and implemented
  Task 1 (configuration) with it.
- **Implementation (Claude Code), task by task.** Claude Code implemented Tasks 2 to 8 from the spec, one task per
  commit, each with tests. I reviewed every task before it was pushed, and some reviews changed the code: I
  hardened the validator (rejecting `NaN` and infinite numbers, consistent whitespace handling, keeping the reason
  for each record conflict), and I asked for the agent to offer alternatives when nothing matches ("não temos
  guitarras pretas, mas temos..."), which became part of the search tool.
- **Two implementations of one task.** I built Task 3 (catalog tools) a second time with Gemini, and Claude Code
  compared the two by running the same customer questions through both. Each was better in different places:
  Gemini's filtered by the price paid today (promotional when active) and handled loose product names; Claude's
  respected categories and partial names. The final version merges both, and fixes two things both had missed
  (accessory requests and Portuguese color names).
- **Diagrams.** Claude Code drew the two diagrams with a diagram-design skill, in the palette and font of my
  portfolio site, and checked them with the skill's geometry and accessibility scripts.
- **Checking the output.** Claude Code checked every data fact in the spec, the example conversations and this
  README against the CSVs, and read the first evaluation failure case by case before relaxing the check. I reviewed
  the results, and the commit messages record which changes came from my reviews.
