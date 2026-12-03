# Spec 001: Empório da Música customer service agent

Status: approved (2026-12-03)

## 1. Problem

Empório da Música's staff answers every customer message by hand, and most messages repeat: opening hours, order status,
price and availability, return rules. The store wants a text agent that answers these questions correctly, in the
store's voice, and hands off what it can't or shouldn't answer.

The store's own manual sets the bar: "never give prices, stock or delivery times without checking the system", because
wrong answers frustrate customers and can count as false advertising. So the main quality goal is **correctness and
grounding**, ahead of breadth.

## 2. Users and channel

- Customers writing in Brazilian Portuguese, by text. The agent answers in Portuguese.
- The prototype runs as a command-line chat. The core is a Python package, so a WhatsApp or web front end could reuse it.

## 3. What the agent does (functional requirements)

**FR1. Persona.** The agent speaks as the store's virtual assistant, in the tone the manual asks for: informal but
professional, "like a friend who knows music". It greets, understands the need, looks things up, answers clearly, and
closes by asking if anything else is needed (the manual's standard flow, section 7.2).

**FR2. Data questions go through tools.** Prices, stock, promotions, product search and order status are answered only
from tool results over the store data, never from the model's own knowledge.

- Product search by name, category, price range and availability. A product is available for purchase only when
  `status == "active"` and `stock_quantity > 0`. Category lookups check `categories.csv` as well, so empty categories
  are recognized as in-scope categories with no listed models rather than unknown items.
- Product details: price, stock, status (`active`, `discontinued`, `coming_soon`), specs.
- Active promotions for a product. A promotional price is shown together with the original price and the discount
  percentage (manual 6.2).
- Order status, with verification (FR6).

**FR3. Policy questions are answered from the manual.** Hours, address and contacts, payment and installments, returns
and exchanges, shipping, promotion rules, warranty and privacy come from the store's policy manual, and the agent says
which section the answer comes from.

**FR4. Applying rules, not just quoting them.** When a question needs a rule applied to data, the agent combines both.
Examples: whether an order can still be returned (comparing `order_date` or `estimated_delivery` against the 7-day
regret, 30-day defect and 90-day warranty windows); whether the 5% PIX discount applies (not on top of a promotional
price); tiered installment minimums and split-payment eligibility (manual 3.1); free shipping above R$ 500 in the
metro area.

**FR5. Special situations from the manual (7.3) and catalog statuses.**
- Out of stock: say so, never confirm availability without checking, and suggest similar available products.
- Discontinued: say it is no longer sold (even if residual stock exists in the file) and suggest equivalents.
- Coming soon: say the model is upcoming and not yet available for purchase, and suggest available alternatives.
- Expired promotion: say so clearly and give the current price. Never promise an inactive discount.
- Complaint: listen, register it with a tool, and tell the customer the team replies within 24 business hours.

**FR6. Order status with verification.** The customer file holds personal data (name, phone, e-mail). The agent gives
order details only after the customer provides the order number **and** the e-mail or phone on that order. E-mail
matching is case-insensitive and phone matching compares digits only (ignoring punctuation/spaces). Requiring the order
number also disambiguates duplicate e-mails across customers. The agent never reveals data of another customer, and
never lists customers.

**FR7. Scope guardrail.** The store sells musical instruments only, no accessories (strings, picks, cables, pedals,
amplifiers, cases). Accessory requests are politely redirected (manual 7.1). Requests for instruments in empty catalog
categories (woodwinds, brass, orchestral strings) are **not** rejected as out of scope; the agent notes that no models
are currently listed in stock and offers handoff to the team. Questions unrelated to the store are declined briefly and
steered back. Attempts to make the agent ignore its instructions are declined the same way.

**FR8. Opening hours awareness.** Outside opening hours (Mon to Fri 9:00 to 18:00, Sat 9:00 to 13:00, closed Sundays and
holidays) the agent still answers, and mentions when the human team is back if a handoff is needed.

**FR9. Conversation memory.** The agent keeps the conversation history within a session, so follow-ups work ("and in
black?", "what about the second one?"). History is not persisted across sessions in this prototype.

**FR10. Honest failure.** If a tool finds nothing or the manual doesn't cover a question, the agent says it doesn't
know and offers a handoff, instead of guessing.

## 4. Design decisions (each to be justified in the README)

| Decision | Choice | Why |
|---|---|---|
| Agent approach | **Function calling** (tool use) with a small set of typed tools | Data questions need exact, current values; tools make every number traceable to the data |
| Policy knowledge | **Whole manual in the system prompt, with prompt caching**, instead of RAG | The manual is 8 pages (a few thousand tokens). Retrieval would add a failure point (missing the right chunk) for no gain at this size. Caching keeps the cost per turn low. RAG is the documented path if the manual grows |
| Data access | **Pandas over the CSVs in memory**, behind tool functions, with startup validation | 65 products and 20 orders fit in memory. A SQL agent would let the model write free queries over personal data; fixed tools keep the access surface small, and startup validation catches schema/integrity issues early |
| Model | **Claude Sonnet 5.5** via the Anthropic API, configurable by environment variable | Strong tool use and Portuguese. Haiku 5.5 is the cheaper option for the same code |
| Interface | **CLI chat** | The case asks for the agent working, not a UI |
| Memory | In-session message history | Enough for follow-ups; persistence is listed as future work |

## 5. Data handling and verification

The six CSVs and the policy PDF are loaded once at startup through a dedicated loader and validator module.

### 5.1 Hard validations (fail fast on startup)

The loader raises an error and refuses to start if structural integrity is broken:

- All seven challenge files exist and are readable (PDF text extraction yields non-empty text).
- Required columns are present in every CSV; primary keys (`category_id`, `product_id`, `customer_id`, `order_id`,
  `promotion_id`) are non-null and unique.
- Types and domains are valid: `price_brl > 0`, `stock_quantity >= 0`, `discount_percent` in `(0, 100]`,
  `quantity > 0`, `total_brl >= 0`, valid ISO dates for `order_date`/`created_at`/`estimated_delivery` (when present),
  and valid JSON objects in `products.specs`.
- Foreign keys resolve cleanly: `products.category_id -> categories`, `promotions.product_id -> products`,
  `orders.customer_id -> customers`, `order_items.order_id -> orders`, and `order_items.product_id -> products`.
- Enum fields contain only allowed values: `products.status` in `{active, discontinued, coming_soon}`, `orders.status`
  in `{pending, confirmed, shipped, delivered, cancelled}`, and `promotions.is_active` in `{0, 1}`.

### 5.2 Soft quality checks (structured warnings, non-blocking)

Because the CSVs come from the challenge package, data-quality anomalies are logged as structured warnings at startup
(and surfaced in an audit report/test) rather than crashing the app:

- Non-active products with `stock_quantity > 0` (observed: product 136 `discontinued` with stock 13; product 130
  `coming_soon` with stock 2).
- `coming_soon` products referenced in historical `order_items` (observed: product 130 in orders 3 and 14).
- Categories with zero products (observed: categories 6, 7 and 8 — woodwinds, brass, orchestral strings).
- Duplicate customer e-mails (observed: `bruno.martins@jmail.com` on customers 11 and 43).
- `orders.total_brl` differing from the sum of `quantity * current price_brl` (observed: orders 3 and 20 — may reflect
  historical or promotional pricing).
- Conflicts between `name`, `description` and `specs` on products (observed on IDs 135–144, where brand names or
  attribute counts such as strings/keys diverge across fields).

### 5.3 Verified dataset facts and availability rule

- **Counts:** 9 categories (6 populated, 3 empty); 65 products (62 `active` including 1 with zero stock [ID 96], 2
  `discontinued` [ID 113 stock 0, ID 136 stock 13], 1 `coming_soon` [ID 130 stock 2]); 50 customers; 20 orders from Oct
  2025 to Mar 2026 (22 order items); 25 promotions of which only 4 are active (products 90, 94, 121, 127).
- **Availability rule:** a product is purchasable only when `status == "active"` **and** `stock_quantity > 0`.

## 6. Assumptions (the case says to document them)

- **A1. Reference date.** Return and warranty windows are computed against the current date by default, configurable for
  demos (`STORE_TODAY`). With the real date, every order in the data is past the 7-day return window.
- **A2. Contradictions in the manual.** The manual gives two WhatsApp numbers ((67) 3341-4444 on the cover and company
  table, (67) 3321-4500 in section 7) and two installment rules (a R$ 100 minimum in the payment table, tiered minimums
  in 3.1). The agent uses the more specific source (section 7 for WhatsApp, section 3.1 for installments) and the README
  lists the conflict. The e-mail appears with and without an accent; the unaccented one is used.
- **A3. Partner stores.** The manual says to suggest partner stores for accessories but names none. The agent says the
  store doesn't sell accessories, without inventing names.
- **A4. Catalog size.** The manual mentions 300+ instruments; the data has 65. The agent answers from the data only.
- **A5. Complaints.** Registered to a local file (`outputs/complaints.jsonl`) as a stand-in for the store's system.
- **A6. Product record inconsistencies (`products.csv`, IDs 135–144).** Several rows in the bass, drum and keyboard
  categories (IDs 135–144) have conflicting brand or attribute details across `name`, `description` and `specs` (for
  example, ID 137 is named Yamaha with "5 cordas Ibanez" in `description` and `"strings": "4"` in `specs`; ID 142 is
  named Korg with "Roland 88 teclas" in `description` and `"keys": "61"` in `specs`). Product tools expose `name` and
  structured `specs` as primary and flag records whose `description` conflicts with them so the agent does not assert
  contradictory specs.
- **A7. Status takes precedence over `stock_quantity`.** A product marked `discontinued` (ID 136, stock 13) or
  `coming_soon` (ID 130, stock 2) is treated as unavailable for purchase regardless of `stock_quantity > 0`.
- **A8. Delivery date proxy for return and warranty windows.** `orders.csv` stores `order_date` and `estimated_delivery`
  (blank for unshipped orders), not an actual delivery timestamp. For `delivered` orders, `estimated_delivery` is used
  as a proxy for the receipt date (explicitly stated to the customer); for non-delivered orders, the 7-day post-receipt
  regret window has not started yet.
- **A9. Empty catalog categories.** Categories 6 (woodwinds), 7 (brass) and 8 (orchestral strings) exist in
  `categories.csv` and in the manual, but currently have zero rows in `products.csv`. They are treated as in-scope
  categories with no listed models at the moment, not as out-of-scope items.

## 7. Evaluation

A fixed set of test conversations runs automatically and checks behavior, not wording. It covers at least:

- price and stock of a named product (Takamine GD20);
- catalog search with a price cap (acoustic guitars up to R$ 1,000);
- store address and hours;
- return request on an old order (applies the windows and the reference date);
- an inactive promotion (Black Friday) and the PIX-on-promotion rule;
- out-of-stock (ID 96), discontinued with residual stock (ID 136) and coming-soon (ID 130) products;
- empty catalog category lookup (e.g. saxophone or violin — in-scope, no models listed);
- an accessory request (redirect);
- an off-topic question and an instruction-override attempt;
- order status without verification (refused), with verification (answered), and with a duplicate e-mail disambiguated
  by `order_id` (order 10, `bruno.martins@jmail.com`).

Checks are deterministic where possible (the right tool was called with the right arguments; the number in the answer
equals the data). Unit tests cover all agent tools as well as the data validator (verifying both hard validations and
expected soft-quality warnings on the challenge dataset).

## 8. Deliverables

- Public repository with real commit history; nothing changed after the deadline (2026-12-04, 23:59).
- README in English: how to run, decisions and reasons, assumptions, known limitations and next steps, and how AI
  coding assistants were used.
- 3 to 5 example conversations in `examples/`, at least one non-trivial.

## 9. Out of scope

Placing orders or payments, real WhatsApp integration, persistence across sessions, shipping cost calculation by CEP
(the manual says it depends on weight and dimensions, which the data lacks).
