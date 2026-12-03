# Plan 001: Empório da Música customer service agent

Implements [`spec.md`](spec.md) (`approved`, 2026-12-03).

## 1. Architecture overview

The system is a small, layered Python package (`emporio`) with a strict boundary between **LLM reasoning** and **store
data/business calculations**:

```
CLI (cli.py) / Eval runner (eval/run_eval.py)
        │
        ▼
CustomerAgent (agent/core.py)
  ├── Prompt builder (agent/prompt.py)  ──► Cached policy manual + runtime clock/hours
  ├── Anthropic Messages API (Claude Sonnet 5.5 / Haiku 5.5)
  └── Tool Registry & Dispatcher (tools/registry.py)
        ├── catalog.py     (categories, search, details, active promotions)
        ├── orders.py      (verified order status + return/warranty windows)
        ├── policies.py    (PIX/promo math, tiered installments, metro shipping, hours)
        └── complaints.py  (append-only JSONL complaint log)
              │
              ▼
        StoreData (data/store.py) ◄── loader.py + validator.py (6 CSVs + policy PDF)
```

Key design principles:
- **Grounding by construction:** every price, stock count, promotion discount, installment value and order detail is
  computed in Python over validated DataFrames, never guessed by the model.
- **Small access surface:** the model cannot query raw DataFrames or list customers; `get_order_status` enforces FR6
  inside Python before returning any order or customer field.
- **Zero-RAG, prompt-cached manual:** the 8-page manual is extracted once from `políticas_da_loja.pdf` and placed in a
  cached static system block; dynamic time/date context goes in a separate short uncached block so the cache remains hot
  across turns.

## 2. Package structure

```
emporio-da-musica-agent/
├── data/                         # Challenge files (gitignored except README.md)
├── examples/                     # 4–5 saved conversation transcripts (.md)
├── outputs/                      # Runtime logs (complaints.jsonl — gitignored)
├── specs/001-customer-agent/
│   ├── spec.md
│   ├── plan.md
│   └── tasks.md
├── src/emporio/
│   ├── __init__.py
│   ├── __main__.py               # `python -m emporio` entrypoint
│   ├── config.py                 # Environment configuration (Settings dataclass)
│   ├── data/
│   │   ├── __init__.py
│   │   ├── loader.py             # CSV loading + pypdf extraction
│   │   ├── validator.py          # Hard validations (raise) + soft quality checks (warnings)
│   │   └── store.py              # StoreData container + AuditReport / DataWarning models
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── catalog.py            # Catalog search, details, categories, promotions
│   │   ├── orders.py             # Verified order lookup + return/warranty eligibility
│   │   ├── policies.py           # Payment/installment/shipping calculator + opening hours
│   │   ├── complaints.py         # Complaint persistence to outputs/complaints.jsonl
│   │   └── registry.py           # Anthropic tool schemas + safe dispatcher
│   ├── agent/
│   │   ├── __init__.py
│   │   ├── prompt.py             # Static cached system prompt + dynamic runtime context
│   │   └── core.py               # CustomerAgent tool-use loop, session history, turn trace
│   └── cli.py                    # Interactive CLI chat + `--audit` flag
├── tests/
│   ├── test_data_validation.py
│   ├── test_catalog_tools.py
│   ├── test_order_tools.py
│   ├── test_policy_tools.py
│   └── test_agent_loop.py
├── eval/
│   ├── cases.py                  # Evaluation scenarios covering Spec Section 7
│   └── run_eval.py               # Automated behavioral evaluator against live API
├── .env.example
├── pyproject.toml
├── requirements.txt
└── README.md
```

## 3. Module specifications

### 3.1 Configuration (`config.py`)

Loaded from environment variables (with `.env` support via `python-dotenv`):

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | *(required at agent runtime)* | Anthropic API authentication |
| `ANTHROPIC_MODEL` | `claude-sonnet-5-5` *(overrideable to exact API model ID or Haiku 5.5)* | Model selection |
| `DATA_DIR` | `./data` | Directory holding the 6 CSVs and PDF |
| `OUTPUTS_DIR` | `./outputs` | Directory for `complaints.jsonl` |
| `STORE_TODAY` | *(empty → real date in `America/Campo_Grande`)* | Reference date (`YYYY-MM-DD`) for return/warranty demos (A1) |
| `STORE_NOW` | *(empty → real clock in `America/Campo_Grande`)* | Optional ISO timestamp override for opening-hours testing (FR8) |
| `MAX_TOOL_ROUNDS` | `8` | Safety cap per user turn on tool-call loops |

### 3.2 Data loader, validator and store (`data/`)

- **`loader.py`**
  - Reads the 6 CSV files by their original filenames into Pandas DataFrames (UTF-8, preserving string columns like
    `phone`, `tracking_code`, `notes` cleanly without turning empty strings into `"nan"`).
  - Extracts text from `políticas_da_loja.pdf` with `pypdf`, tagging each page (`--- Página N ---`) so section citations
    remain clear.
- **`validator.py`**
  - Runs **hard validations** (Spec 5.1) first and raises `DataValidationError` with a complete list of all failures if
    any check fails: missing files, missing columns, null/duplicate PKs, invalid numeric ranges, unparseable ISO dates,
    invalid JSON in `products.specs`, broken FKs, invalid status/active enums, empty PDF text.
  - Runs **soft quality checks** (Spec 5.2) next and returns an `AuditReport` containing typed `DataWarning` entries:
    1. `NON_ACTIVE_WITH_STOCK` (IDs 136, 130)
    2. `COMING_SOON_IN_ORDERS` (ID 130 in orders 3, 14)
    3. `EMPTY_CATEGORY` (categories 6, 7, 8)
    4. `DUPLICATE_CUSTOMER_EMAIL` (`bruno.martins@jmail.com` on IDs 11, 43)
    5. `ORDER_TOTAL_MISMATCH` (orders 3, 20)
    6. `PRODUCT_RECORD_CONFLICT` (brand or string/key count conflicts between `name`, `description` and `specs` in IDs
       135–144)
- **`store.py`**
  - Holds the validated DataFrames, pre-parsed `specs` dicts per `product_id`, a set of `product_id`s flagged with
    `PRODUCT_RECORD_CONFLICT`, the extracted `policy_text`, and the `AuditReport`.
  - Exposes helper `is_available_for_purchase(row) -> bool` enforcing `status == "active" and stock_quantity > 0` (A7).

### 3.3 Tools (`tools/`)

All tools return JSON-serializable dicts with explicit keys and never raise uncaught exceptions into the LLM loop.

1. **`list_categories()`**
   - Returns all 9 categories with `category_id`, `name`, `description`, `total_products`, `available_products`.
2. **`search_products(query=None, category=None, max_price=None, min_price=None, only_available=True, limit=10)`**
   - Accent- and case-insensitive matching against `name`, category name, `specs` values, and (only for non-conflicting
     records) `description`.
   - Applies availability rule (`status == "active" and stock_quantity > 0`) when `only_available=True`.
   - Enriches each result with active promotion info (`original_price_brl`, `discount_percent`, `promotional_price_brl`,
     `promotion_name`) when an active promotion exists.
   - If a requested category exists in `categories.csv` with 0 products (A9), returns `category_status: "empty_in_scope"`
     so the agent does not treat it as out-of-scope.
3. **`get_product_details(product_id=None, product_name=None)`**
   - Looks up by exact `product_id` or best fuzzy/substring match on `product_name` (if ambiguous, returns top candidate
     matches so the agent can clarify).
   - Returns `product_id`, `name`, `category`, `price_brl`, `stock_quantity`, `status`, `available_for_purchase`,
     `specs`, `description` (with `record_conflict_warning` if flagged under A6), `active_promotion`,
     `inactive_promotions_count`, and up to 3 `similar_available_products` (same category, active, in stock, closest
     price) whenever `not available_for_purchase` (FR5).
4. **`list_active_promotions(category=None, campaign_query=None)`**
   - Returns all active promotions (`is_active == 1`) joined with product price, stock and calculated promotional price,
     plus `pix_discount_applicable: False` (manual 6.2).
   - If `campaign_query` matches only inactive promotions (e.g. "Black Friday"), explicitly reports
     `campaign_active: False` with the matching expired campaign names so the agent follows FR5 transparently.
5. **`get_order_status(order_id, email_or_phone)`**
   - Validates that both `order_id` (int) and `email_or_phone` (non-empty string) are provided.
   - Normalizes e-mail (`strip().lower()`) and phone (digits only) and verifies against the single customer linked to
     `order_id` (FR6). On any mismatch or unknown `order_id`, returns a uniform `{"verified": False, "message": ...}`
     without confirming whether the order exists.
   - On success, returns order status, items (with product names and quantities), `total_brl`, `payment_method`,
     `tracking_code`, `order_date`, `estimated_delivery`, `notes`, customer `city`, and pre-computed return/warranty
     eligibility against `STORE_TODAY`:
     - `reference_date`
     - `days_since_order`
     - `receipt_date_proxy` (`estimated_delivery` for `delivered` orders, `None` otherwise) and `receipt_is_proxy` (A8)
     - `regret_7d_eligible`, `defect_30d_eligible`, `warranty_90d_eligible` with clear reasons.
6. **`calculate_purchase_conditions(product_id, quantity=1, in_campo_grande_metro=None)`**
   - Deterministic calculator for FR4:
     - Unit & total list price; active promotion price (if active).
     - PIX price: 5% off **only** when there is no active promotion; explicitly states `pix_discount_applied: False` and
       reason when promotional.
     - Valid credit installment tiers from manual section 3.1 (1–3x if total >= R$ 50; 4–6x if installment >= R$ 80;
       7–12x if installment >= R$ 100), returning max installments and per-installment values.
     - Split-payment eligibility (`total > R$ 2,000`).
     - Campo Grande metro shipping (free above R$ 500, R$ 35 otherwise, 1–3 business days) when `in_campo_grande_metro`
       is provided, or a note that outside-metro shipping requires CEP/weight/dimensions (manual 5.2).
7. **`register_complaint(summary, customer_name=None, contact=None, order_id=None)`**
   - Appends a JSON record (`complaint_id`, `created_at_utc`, `summary`, `customer_name`, `contact`, `order_id`) to
     `outputs/complaints.jsonl` (creating `outputs/` if needed) and returns `complaint_id`, `sla: "24 business hours"`,
     and current opening-hours handoff note if outside business hours.

### 3.4 Prompt and agent loop (`agent/`)

- **`prompt.py`**
  - Builds the `system` parameter as two Anthropic text blocks:
    1. **Static block (`cache_control={"type": "ephemeral"}`)**:
       - Role & Brazilian Portuguese informal-professional persona (manual 7.1, 7.2).
       - Strict grounding rules (never state prices, stock, promotions or order status without tool calls; cite manual
         section numbers on policy answers).
       - Explicit rules for special situations (FR5), verification (FR6), scope/prompt-injection guardrails (FR7),
         manual contradiction resolutions (A2), no invented partner stores (A3), record-conflict handling (A6), and
         honest failure (FR10).
       - Full extracted text of `políticas_da_loja.pdf`.
    2. **Dynamic block (uncached)**:
       - Current reference date (`STORE_TODAY`), current Campo Grande local time (`America/Campo_Grande`), and
         pre-computed store open/closed status + next opening window (FR8).
- **`core.py`**
  - `CustomerAgent(store, settings, client=None)` supports dependency injection of the Anthropic client for deterministic
    unit tests without network calls.
  - Maintains `self.messages` for in-session conversation memory (FR9).
  - `send(user_message) -> AgentTurn`: runs the tool-use loop up to `MAX_TOOL_ROUNDS`, recording every tool call,
    tool output, final text response, and token/cache usage into an `AgentTurn` dataclass (used by both the CLI debug
    mode and `eval/run_eval.py`).

### 3.5 CLI (`cli.py` and `__main__.py`)

- `python -m emporio`: starts interactive Portuguese chat session with commands `/sair` (exit), `/limpar` (reset
  history), `/audit` (show startup data audit summary), `/debug` (toggle tool-call trace display).
- `python -m emporio --audit`: runs data loading & validation only (no API key needed) and prints the structured
  validation & soft-warning report.

## 4. Testing and evaluation strategy

1. **Offline unit tests (`pytest` — no API calls, fast & deterministic):**
   - `test_data_validation.py`: tests every hard-validation failure on synthetic temporary fixtures + asserts the real
     challenge dataset passes all hard validations and emits the exact expected soft warnings.
   - `test_catalog_tools.py`: accent-insensitive search, price cap, availability rule (`96`, `130`, `136`), empty
     categories (`6`, `7`, `8`), active vs expired promotions, conflict flags (`135–144`), similar product suggestions.
   - `test_order_tools.py`: verification refusal without order/contact, wrong contact, email case-insensitivity, phone
     formatting normalization, duplicate email disambiguation (`order_id=10`, `bruno.martins@jmail.com`), return/warranty
     windows under different `STORE_TODAY` values.
   - `test_policy_tools.py`: PIX non-cumulativeness on promotional items, installment tiers (3.1), split payment > R$ 2k,
     metro free shipping > R$ 500, opening hours open/closed edge cases, complaint JSONL persistence.
   - `test_agent_loop.py`: mocked Anthropic client verifying multi-step tool dispatch, session memory, error resilience,
     and prompt caching block structure.
2. **Live behavioral evaluation (`eval/run_eval.py`):**
   - Runs the scenarios from Spec Section 7 against the real Claude API with fixed `STORE_TODAY` and deterministic
     assertions (expected tools called, expected numeric values/IDs present, forbidden leaks absent, refusal behavior on
     unverified orders/accessories/prompt injection).
   - Outputs a concise pass/fail summary table.

## 5. Dependencies (added per task)

- Task 2: `pandas`, `pypdf`, `pytest`
- Task 4: `tzdata` (ensures `America/Campo_Grande` timezone works on Windows)
- Task 5: `anthropic`, `python-dotenv`
