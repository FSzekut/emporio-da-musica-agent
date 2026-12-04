# Tasks 001: Empório da Música customer service agent

Ordered implementation plan derived from [`spec.md`](spec.md) and [`plan.md`](plan.md). Each task is scoped to produce
a clean, testable increment and a meaningful Git commit.

---

## Task 1 — Project scaffold and configuration
- [x] Add `pyproject.toml` (`src/` layout, `pytest` config) and `.env.example`.
- [x] Create `src/emporio/__init__.py` and `src/emporio/config.py` (`Settings` dataclass reading `ANTHROPIC_API_KEY`,
  `ANTHROPIC_MODEL`, `DATA_DIR`, `OUTPUTS_DIR`, `STORE_TODAY`, `STORE_NOW`, `MAX_TOOL_ROUNDS`).
- [x] Copy the 7 challenge files locally into `data/` (verify `.gitignore` keeps them untracked).
- **Done when:** `emporio.config.load_settings()` resolves defaults and env overrides cleanly.

## Task 2 — Data loader, PDF extraction, and two-tier validator
- [x] Add `pandas`, `pypdf`, and `pytest` to `requirements.txt`.
- [x] Implement `src/emporio/data/store.py` (`StoreData`, `AuditReport`, `DataWarning`, `is_available_for_purchase`).
- [x] Implement `src/emporio/data/loader.py` (load 6 CSVs + extract page-tagged text from `políticas_da_loja.pdf`).
- [x] Implement `src/emporio/data/validator.py`:
  - Hard validations (Spec 5.1) raising `DataValidationError` with detailed findings.
  - Soft quality checks (Spec 5.2) producing structured `DataWarning` entries (including `PRODUCT_RECORD_CONFLICT`
    detection on IDs 135–144).
- [x] Add `tests/test_data_validation.py` covering synthetic hard-failure cases and the real challenge dataset audit.
- **Done when:** `pytest tests/test_data_validation.py` passes and detects all expected anomalies on the real dataset.
- **Findings while implementing (2026-12-03):**
  - `PRODUCT_RECORD_CONFLICT` flags exactly **135, 136, 137, 139, 140, 142, 144**. 136 is caught through a model hint
    ("Precision" is a Fender model under an Ibanez name). **138, 141 and 143 are consistent** and are not flagged.
  - In `specs`, the key `strings` means two things: a count in basses and electric guitars ("4", "6") and the string
    material in acoustic guitars ("nylon", "steel"). The count check compares numeric values only.
  - Hardening from Fernando's review: `_is_number` enforces `math.isfinite()` (rejecting `NaN`/`inf`), FK/enum
    checks strip whitespace consistently, and `StoreData.conflict_reasons` preserves per-product conflict explanations.

## Task 3 — Catalog and promotion tools
- [x] Implement `src/emporio/tools/catalog.py`:
  - `list_categories`
  - `search_products` (accent-insensitive search, price bounds, availability rule, empty-category signal, active promo
    enrichment)
  - `get_product_details` (ID or name lookup, conflict warning flag, active/inactive promo info, similar available
    alternatives for unavailable items)
  - `list_active_promotions` (including expired campaign lookup transparency)
- [x] Add `tests/test_catalog_tools.py` covering Takamine GD20, acoustic guitars <= R$ 1,000, out-of-stock (96),
  discontinued with stock (136), coming soon (130), empty categories (6/7/8), active vs. Black Friday promos, and
  record conflict flags (135–144).
- **Done when:** `pytest tests/test_catalog_tools.py` passes.
- **Notes (2026-12-03):** customer words map to categories through an explicit alias table (`violão` does not match
  `Violões` as a substring, and `saxofone` must land in the empty woodwinds category). Category words inside a query
  become the category filter. Descriptions of conflicting records (A6) are excluded from search text, so "ibanez" does
  not return the Yamaha-named product 137. A shared `emporio/text.py` holds accent folding for validator and tools.
- **Revision after comparing with a parallel implementation (Gemini, in Fernando's environment):** both agreed on the
  core cases. From that version: price bounds use the price paid today (promotional when active), so ukulele 121
  (R$ 549, R$ 439.20 on sale) fits "up to R$ 450"; loose names like "takamine gd 20" resolve to the GD20; conflicting
  records expose `conflict_reason` and `authoritative_fields`. Kept from this version: strict category filtering
  (ukulele 128 no longer appears as a "violão") and prefix name matching ("Fender Strato"). New in both: accessory
  queries ("amplificador", "palhetas") return `out_of_scope_accessory` while "pré-amplificador" stays an instrument
  feature, and Portuguese colors match English specs ("preto" -> "Black").
- **No exact match (Fernando's suggestion):** when nothing matches every filter, `search_products` returns up to three
  available alternatives from the same category, relaxing descriptive words first and the price range last, with
  `relaxed_filters` so the agent says what is missing before offering them ("não temos guitarras pretas, mas temos…").

## Task 4 — Order verification, payment/hours rules, and complaint tools
- [x] Add `tzdata` to `requirements.txt` (Windows timezone support for `America/Campo_Grande`).
- [x] Implement `src/emporio/tools/orders.py`:
  - `get_order_status` with strict FR6 verification (case-insensitive email, digits-only phone, uniform failure message,
    duplicate-email disambiguation by `order_id`) and return/warranty eligibility calculation against `STORE_TODAY`
    (A1, A8).
- [x] Implement `src/emporio/tools/policies.py`:
  - `calculate_purchase_conditions` (PIX 5% non-cumulativeness, tiered installments 3.1, split payment > R$ 2,000,
    Campo Grande metro shipping).
  - `get_opening_hours_status` (Mon–Fri 09:00–18:00, Sat 09:00–13:00, closed Sun, next opening window).
- [x] Implement `src/emporio/tools/complaints.py`:
  - `register_complaint` writing structured JSONL entries to `outputs/complaints.jsonl` (A5).
- [x] Add `tests/test_order_tools.py` and `tests/test_policy_tools.py`.
- **Done when:** `pytest tests/test_order_tools.py tests/test_policy_tools.py` passes.
- **Decisions (2026-12-03), for review:**
  - Verification accepts the e-mail (case-insensitive) or the phone with or without +55 and with or without the area
    code; partial numbers (fewer than 8 digits) are refused. A wrong contact and an unknown order get the same answer,
    so the agent can't be used to discover which order numbers exist.
  - Windows: regret 7 days from receipt (4.1), defect exchange 30 days from purchase (4.2), legal warranty 90 days from
    receipt (8.1). Receipt = `estimated_delivery` for delivered orders (A8); not started for undelivered orders; not
    applicable to cancelled ones.
  - Installments follow 3.1: up to 3x with no minimum installment for purchases from R$ 50 (reading "exceto abaixo de
    R$ 50,00" as the purchase total), 4x-6x from R$ 80 per installment, 7x-12x from R$ 100. The R$ 100 minimum in the
    summary table is the conflicting source (A2).
  - "Acima de R$ 500" (free metro shipping) and "acima de R$ 2.000" (split payment) are strict: exactly R$ 500 pays
    the fee. Holidays are not modeled: the data has no calendar, and the hours tool says so.

## Task 5 — Tool registry, cached system prompt, and Claude agent core
- [x] Add `anthropic` and `python-dotenv` to `requirements.txt`.
- [x] Implement `src/emporio/tools/registry.py` with typed Anthropic tool schemas and a safe dispatcher.
- [x] Implement `src/emporio/agent/prompt.py` with two-block system prompt (static cached block with persona, rules,
  contradiction resolutions and full manual + dynamic uncached block with `STORE_TODAY` and Campo Grande hours status).
- [x] Implement `src/emporio/agent/core.py` (`CustomerAgent`, `AgentTurn`, `ToolCallTrace`, multi-round tool-use loop,
  in-session memory, injectable client).
- [x] Add `tests/test_agent_loop.py` with a mocked Anthropic client covering tool execution, follow-up memory, loop cap,
  and cache-control block layout.
- **Done when:** `pytest` passes across all offline test suites.
- **Notes (2026-12-03):** Claude Sonnet 5.5 specifics: adaptive thinking by default (`disabled` is a 400 on this
  model), effort `medium` by default (`ANTHROPIC_EFFORT`), `tool_choice: auto` (forced tool choice is a 400; when the
  round cap is hit the last call uses `none` to force an answer), the assistant content goes back unchanged
  (thinking blocks included), and the server-side refusal fallback (`fallbacks: "default"`, beta
  `server-side-fallback-2026-07-01`) is on by default (`REFUSAL_FALLBACK=false` to turn off). A manual loop instead
  of the SDK's beta tool runner, for the per-turn trace, the round cap and an injectable client. Live smoke test:
  two questions answered with the right tools and prices; on the second, 25,377 input tokens came from the cache.

## Task 6 — Interactive CLI and data audit command
- [x] Implement `src/emporio/cli.py` and `src/emporio/__main__.py`:
  - Interactive chat loop (`/sair`, `/limpar`, `/audit`, `/debug`).
  - `--audit` mode to load/validate data and print the audit report without requiring an API key.
- [x] Smoke-test `--audit` and interactive chat locally against Claude API.
- **Done when:** CLI starts cleanly, displays audit output accurately, and handles live multi-turn Portuguese chats.
- **Notes (2026-12-03):** `python -m emporio` needs the package installed (`uv pip install -e .`). Live run: a return
  request on order 4 got the three windows with manual items, the estimated-receipt caveat, the manufacturer
  warranty and the next opening of the team; an accessory request was redirected. To refine in Task 7: the accessory
  redirect is correct but blunt ("você vai ter que procurar em outro lugar").

## Task 7 — Automated evaluation suite and example transcripts
- [x] Create `eval/cases.py` and `eval/run_eval.py` covering every scenario in Spec Section 7 with deterministic tool
  and grounded-value assertions.
- [x] Run the evaluation suite against the live Anthropic API and refine prompts/tools if any failure surfaces.
- [x] Capture 4–5 diverse, realistic conversations in `examples/` (`.md`), including at least two non-trivial
  multi-turn cases combining live data lookups and policy rule application (e.g., return eligibility on an order,
  active vs. expired promotion + PIX rule, discontinued/out-of-stock alternative recommendation, scope/verification
  guardrail).
- **Done when:** All evaluation cases pass and `examples/` contains clean, verified transcripts.
- **Results (2026-12-03, Claude Sonnet 5.5, effort medium):** run 1 passed 19/20; the failure was the PIX case
  requiring `calculate_purchase_conditions` specifically, while the agent answered correctly from
  `get_product_details` (the spec requires numbers from tools, not one tool), so the check now accepts any pricing
  tool. The accessory redirect got one prompt line (suggest a specialized accessories store, name none). Run 2:
  20/20. Whole suite: about US$ 0.15, 331k of the input tokens read from cache.
- **Examples:** five multi-turn conversations generated by `eval/make_examples.py` and checked by hand against the
  data. Side finding: the discontinued Ibanez Bass 2X (136) costs R$ 441, against R$ 7,157 to R$ 11,445 for the other
  basses; it isn't for sale, so the agent never quotes it.

## Task 8 — Final README and pre-submission check
- [x] Write complete English `README.md` covering:
  - Setup, data placement, environment variables, and run/test/eval commands;
  - Technical decisions and rationale (function calling, prompt caching vs. RAG, Pandas vs. SQL, Claude model choice,
    CLI, session memory);
  - Data validation design, observed anomalies, and documented assumptions (A1–A9);
  - Evaluation results and pointers to `examples/`;
  - Known limitations and next steps;
  - Clear explanation of how AI coding assistants were used in the workflow.
- [ ] Verify `git status` / `git log`: clean commit progression, no challenge files in `data/` committed, no `.env` or
  `outputs/` committed.
- **Done when:** Repository is ready to share before the 2026-12-04 23:59 deadline.
- **Notes (2026-12-03):** README drafted by Claude Code and passed through the humanizer process (bold lead-ins
  turned into subheadings, one verbless sentence rewritten, a wrong token count fixed: the manual is about 5,300
  tokens). Pending Fernando's review: the README's first-person voice and the AI-assistant section, and the final
  `git log` check before submission.

## Task 9 — Security and token-cost review (added 2026-12-04, from Fernando's review)
- [x] Cap failed order verifications per conversation: after 3, `get_order_status` answers `locked` without checking,
  even for the right contact, and the agent hands off to the team. Missing data doesn't count as an attempt; a new
  conversation starts a new count. A real channel would key the limit on the customer's phone number.
- [x] Compact JSON in tool results (they are uncached input on every later round).
- [x] Eval case `order_guessing_is_locked`: at most 3 failed checks, no verification after the lock. In one run the
  agent stopped on its own after two wrong e-mails; in another the right e-mail came on the third attempt and passed,
  which the policy allows.
- [x] Measured effort `low` against `medium` on the whole suite: 20/21 vs 20/21 on the same lock-case check (later
  fixed), and output tokens 7,702 vs 7,665. No saving at `low` for this workload, so `medium` stays. About US$ 0.009
  per conversation.
- **Done when:** 137 offline tests pass and the eval passes with the new case.
- [x] Architecture and sequence diagrams in `docs/` (HTML sources, SVG and PNG exports), in the portfolio palette,
  checked with the diagram skill's geometry and accessibility scripts and reviewed as rendered previews. README gains
  the diagrams, a Security section and a Cost and tokens section with measured numbers.
- **Final full eval (2026-12-04): 21/21**, about US$ 0.19 for the suite, 92% of input tokens from cache.

## Task 10 — Refinements from the external review (2026-12-04)
- [x] Search keeps single digits as whole words ("violão 7 cordas" returned 8 guitars, two of them not 7-string,
  because "7" was dropped; now it returns the five 7-string models) and drops Portuguese connector words from the
  query when a meaningful word remains.
- [x] `get_order_status` returns a `reason`: `missing_or_invalid_input` or `not_verified` (the same for a wrong contact
  and an unknown order). Only `not_verified` counts toward the lock, so a non-numeric order number no longer uses an
  attempt.
- [x] `eval/` runs both as `python eval/run_eval.py` and as `python -m eval.run_eval`.
- [x] Sequence diagram: the `alt` frame's tab sat under the dispatcher's activation bar; the frame moved left and the
  guards moved right of the bar.
- Not changed, on purpose: the verb slip in `examples/02-return-request.md` ("se você receber", for an order already
  delivered). It is a real transcript, and editing it would misrepresent what the model said.
- README next steps gain pass@k / pass^k and a direct Haiku 5.5 vs Sonnet 5.5 comparison.
