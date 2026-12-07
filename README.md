# POS Product Exchange

Odoo 17 Community module that adds an exchange-oriented workflow to the
Point of Sale interface and stores exchange records in the backend.

## Current scope

The module currently supports this flow:

1. A cashier clicks **Exchange** beside the native POS **Refund** button.
2. The module opens a paid-order browser based on Odoo's `TicketScreen`.
3. The cashier searches for an order and selects an eligible product line.
4. A negative line for the original product is added to the current POS order.
5. The next positive product added while exchange mode is active is treated as
   the replacement product.
6. When the POS order is validated, exchange metadata is sent to the backend.
7. Odoo creates a `pos.exchange.record` and related exchange lines.

The module does not replace or modify Odoo core files.

## Features

- Exchange button added to `ProductScreen` after `RefundButton`.
- Paid-order search and pagination using Odoo's native POS mechanics.
- Order-detail popup showing receipt, customer, cashier, date, total, and lines.
- Eligibility check that prevents selecting a line whose remaining quantity is
  zero.
- Negative return line and replacement-product tracking in the frontend.
- Exchange reference sequence in the `EXC/00001` format.
- Backend exchange header and line models.
- Exchange-record list, form, search, date filter, status filters, and grouping
  by shop, customer, cashier, or status.
- Exchange data attached to the validated POS order through `exchange_data`.
- POS Closing Session Cash Denominations (1000, 500, 200, 100, 50, 20, 10, 5, 2, and 1 BDT).
- Cash payment amount displayed in the closing session table above City Bank.
- Simplified branch-specific cash labels to "Cash" in the closing session interface.
- Real-time cash denomination total validation against the rounded cash payment amount.
- Rounding rule applied: amounts below 0.50 round down, and 0.50 or above round up.
- Rejection and restore of previous valid quantity with validation warning on excessive cash entry.
- Prevention of session closing when cash denomination total exceeds the cash amount.
- Read-only opening cash for Branch Inventory Users on every POS configuration.
- Existing accounting and payment amounts remain completely unchanged.

## Opening Cash Control

The Opening Cash Control popup shows the starting balance already prepared by
Odoo for the session. A login with
`kio_branch_inventory.group_branch_inventory_user` sees a read-only amount
with no clear or opening denomination buttons. The user can enter an opening
note and open the session as usual. This rule also applies if that login has
POS Manager, Branch Inventory Admin, or Settings access. Changing the employee
selected in the POS does not change the login's permission.

The server uses the stored starting balance for restricted confirmations and
rejects direct edits to that balance. Existing POS branch and company access
rules still apply. Non-Branch Users retain the normal opening controls and
accounting for opening adjustments. The feature uses the core carry-forward
calculation and requires no per-shop settings.

See [the opening cash test report](POS_OPENING_CASH_CONTROL_TEST_REPORT.md) for
the isolated test results and deployment verification limits.

## Strict Closing Cash Validation (17.0.1.4.0)

For an authenticated Branch User in
`kio_branch_inventory.group_branch_inventory_user`, Counted Cash must match
positive Expected Cash at the POS currency's precision. POS Manager,
Branch Inventory Admin, and Settings membership leave the restriction in effect.
The Odoo login determines the policy during POS employee switching. Non-Branch
Users keep their existing cash difference authorization and accounting flows.

The rule applies to every cash-controlled POS with no per-shop or warehouse
setup. A zero-sales shift with 4,600.00 carried forward still requires 4,600.00
counted. Counts of 4,500.00 or 4,700.00 block closing. For 4,672.51 expected,
both 4,672.50 and 4,672.52 block, and 4,672.51 allows closing. A breakdown of
4,672.00 in banknotes and 0.51 Poisha counts as 4,672.51. Where denomination
evidence is required, its server-calculated sum must agree with Counted Cash.
Zero expected and zero counted can close with an empty breakdown.

The popup shows the expected, counted and difference figures while the count
is being corrected. The server validates the count after order sync, using
Odoo's theoretical cash formula for the authorized drawer. It validates the
same amounts before closing changes state or posts accounting. The protected
POS request saves denomination evidence and closes in one transaction.

Pending business decisions cover positive counts against zero expected cash
and negative Expected Cash. Those cases retain the previous authorization,
shortage, and denomination-cap rules.

To deploy after review, upgrade `kio_pos_product_exchange` in the intended
database using the [module upgrade command below](#installation), restart the
Odoo service, and reload POS assets. Isolated verification passed
64 Odoo tests and the separate PostgreSQL contention test. See the
[strict closing test report](POS_STRICT_CLOSING_CASH_VALIDATION_TEST_REPORT.md)
for the isolated Python, QUnit, browser, and concurrent-closing results.

## Important limitations

This is not yet a complete production-grade exchange implementation.

- The cashier can leave the exchange flow before selecting a replacement.
- The return line is not linked to Odoo's native `refunded_orderline_id`, so
  original order `refunded_qty` tracking is not updated by this module.
- Exchange data is generated in the browser and financial values are currently
  accepted by the backend without recalculation.
- The backend validates the source order/line relationship, but does not yet
  fully validate order state, company/POS scope, quantities, products, or
  submitted totals.
- The replacement is inferred from the next positive product line; there is no
  dedicated replacement screen or quantity workflow.
- Exchange records are created only after the exchange POS order is validated.
- Automated tests cover the exchange-adjustment visibility and the POS
  session cash-journal recovery (see the 17.0.1.1.0 section below);
  full frontend exchange-flow coverage is still limited.

Use the feature only after confirming that its refund, stock, accounting, and
multi-company behavior matches the business process.

## Compatibility

- Odoo 17 Community
- OWL-based POS frontend
- Dependency: `point_of_sale`
- License: LGPL-3

## Installation

1. Place `kio_pos_product_exchange` in an Odoo addons path.
2. Update the Apps list and install **POS Product Exchange**.
3. Restart Odoo and refresh the POS browser assets if necessary.

To upgrade an existing installation:

```bash
odoo-bin -d <database> -u kio_pos_product_exchange
```

## Usage

1. Open a POS session.
2. Go to the Product Screen and click **Exchange**.
3. Search or browse the paid orders.
4. Select an order and choose an eligible product line.
5. Add the replacement product to the current order.
6. Review and validate the POS order.

The resulting records are available under:

**Point of Sale → Exchange Records**

## POS Closing Session: Cash Denomination & Verification

The module extends the POS session closing flow (`ClosePosPopup`) with cash denomination tracking and validation:

- **Cash Denominations**: The cash denomination table supports 1000, 500, 200, 100, 50, 20, 10, 5, 2, and 1 BDT notes.
- **Poisha Input**: A Poisha field appears immediately before the Total row. It accepts 0.00 through 0.99 BDT with up to two decimal places, defaults to 0.00, contributes to total counted cash, and is saved with the session's denomination record. It is excluded from Total Notes.
- **Cash Payment Amount Display**: A dedicated Cash payment row is positioned directly above City Bank and other payment methods in the payment overview table, displaying the current session's actual cash sales amount (`payment_amount`).
- **Simplified Cash Label**: Branch-specific cash payment method names (e.g. `JOYDEVPUR Cash`, `BCDL-64 Cash`) are cleanly simplified to **"Cash"** for consistent presentation.
- **Immediate Input Validation & Reversion**: Whenever a cashier modifies a note quantity or Poisha, the combined total is validated in real time against the session's cash payment amount.
- **Validation Warning**: If an input causes the denomination total to exceed the cash payment amount, the excessive input is rejected, the input field instantly reverts to its previous valid quantity, and an error warning is displayed:
  > *"Total cash denomination amount cannot exceed the cash amount."*
- **Allowed Thresholds**: Quantities yielding combined totals equal to or less than the cash payment amount are accepted.
- **Decimal Cash Counting**: Poisha is added as an exact two-decimal amount; the module does not round cash counts.
- **Session Closing Enforcement**: The module prevents closing the POS session if the cash denomination total exceeds the cash payment amount, validated both on the frontend and enforced by backend constraints.
- **Accounting & Payment Integrity**: Existing journal entries, payment method configurations, accounting balances, and financial moves remain completely unaffected and unchanged.

## Backend models

### `pos.exchange.record`

Stores the exchange reference, original order, exchange order, customer,
session, POS, cashier, date, totals, difference, status, and exchange lines.

### `pos.exchange.record.line`

Stores the original product/quantity/price, replacement product/quantity/price,
and the line difference supplied by the POS frontend.

### `pos.cash.denomination`

Stores the cash denomination reference (`CD/00001`), POS session, POS config,
closing user, closing date, total notes count, Poisha amount, and total counted amount.

### `pos.cash.denomination.line`

Stores individual note denominations (1000, 500, 200, 100, 50, 20, 10, 5, 2, 1 BDT),
note quantity, and the calculated line amount.

### `pos.order` extensions

The module adds:

- `is_exchange_order`
- `source_order_id`
- `source_order_line_id`
- `exchange_record_id`

## Module structure

```text
kio_pos_product_exchange/
├── __manifest__.py
├── models/
│   ├── pos_cash_denomination.py
│   ├── pos_config.py
│   ├── pos_exchange_record.py
│   ├── pos_order.py
│   ├── pos_product_information.py
│   └── pos_session.py
├── security/
│   ├── ir.model.access.csv
│   ├── pos_cash_denomination_rules.xml
│   └── pos_exchange_record_rules.xml
├── data/
│   ├── pos_cash_denomination_sequence.xml
│   ├── pos_exchange_adjustment_product.xml
│   └── pos_exchange_sequence.xml
├── views/
│   ├── cash_denomination_views.xml
│   ├── menu_views.xml
│   └── pos_config_views.xml
└── static/src/
    ├── js/
    │   ├── closing_cash_denominations.js
    │   ├── exchange_button.js
    │   ├── exchange_details_popup.js
    │   ├── exchange_flow.js
    │   ├── exchange_order.js
    │   ├── exchange_payment.js
    │   ├── exchange_screen.js
    │   ├── internal_product_visibility.js
    │   └── product_information.js
    ├── scss/
    │   ├── closing_cash_denominations.scss
    │   ├── exchange_record.scss
    │   ├── exchange_screen.scss
    │   ├── pos_exchange_receipt.scss
    │   └── product_information.scss
    └── xml/
        ├── closing_cash_denominations.xml
        ├── exchange_button.xml
        ├── exchange_receipt.xml
        ├── exchange_screen.xml
        └── product_information.xml
```

## Technical implementation

- `ExchangeButton` registers through `ProductScreen.addControlButton`.
- `ExchangeScreen` extends the native `TicketScreen` and is registered in the
  `pos_screens` registry.
- `PosStore` and `Order` are patched to track replacement selection and export
  `exchange_data` with the POS order JSON.
- `pos.order._process_order()` creates an exchange record after a validated
  exchange order is processed.
- `ClosePosPopup` is patched to integrate cash denomination inputs, real-time total
  validation against `props.default_cash_details.payment_amount`, and automatic counted cash synchronization.
- Real-time input rejection restores the previous valid quantity and presents an
  error popup if the total exceeds the rounded cash payment amount.
- `pos.session` and `pos.cash.denomination` enforce validation constraints on session closing.
- Access is currently granted to the Point of Sale user group for reading and
  creating exchange records; users cannot edit or delete them through access
  rights.

## POS Session Cash Journal Recovery (17.0.1.1.0)

### Root cause

`pos.session.cash_journal_id` is a **stored** computed field (journal of
the first cash-count payment method of the POS configuration), while
`pos.config.cash_control` is computed live.  A session created before a
cash payment method was linked to its configuration therefore keeps
`cash_journal_id = NULL` forever.  When the configuration later gains a
cash method, the live config reports cash control, the frontend calls
`post_closing_cash_details()`, and core raises
*"There is no cash register in this session"* because the stored journal
on that pre-existing session row was never recomputed — even though the
counted cash (including denomination notes + Poisha) is correct.  Cash
denomination/Poisha calculations were never the cause, and no accounting
entry is posted when the error occurs.

### Permanent solution (three layers, in `models/pos_session.py`)

1. **Expanded compute dependencies.** `_compute_cash_journal()` is
   overridden with `@api.depends` paths through
   `config_id.payment_method_ids(.journal_id[.type]|.is_cash_count)` in
   addition to the core paths, so linking/unlinking payment methods or
   changing their journal recomputes the journal of existing sessions.
   The original core logic is kept via `super()`; a safety guard then
   (a) never rewrites the journal of a **closed** session, and
   (b) never silently reassigns the register away from the journal the
   session's existing cash payments were recorded in.
2. **Closing self-heal.** `post_closing_cash_details()` first checks, when
   the configuration requires cash control, whether the session has a
   valid cash journal.  A missing/stale journal is recomputed through
   the ORM compute (`_recover_cash_journal`) after validating that there
   is exactly one cash-count payment method, its journal is a cash
   journal of the session company, and existing cash payments belong to
   that journal.  On success the standard Odoo closing workflow
   continues unchanged; on failure a clear configuration `UserError` is
   raised (nothing is force-closed and no accounting is bypassed).
   Configurations without cash control keep exact core behaviour.
3. **Idempotent batch recovery + migration.** `pos.session.
   _recover_missing_cash_journals()` (and
   `migrations/17.0.1.1.0/post-migrate.py`, run on upgrade) recomputes
   missing journals on **non-closed** sessions only, under the same
   unambiguous-candidate rules, and logs/reports recovered and skipped
   sessions with reason codes.  Running it repeatedly changes nothing.

Core payment-method safety is preserved and still relied upon: Odoo
forbids editing a payment method (e.g. its journal) or the config's
payment-method list while a session is open; this module adds no new
restrictions for configurations without cash methods.  Cash
denominations, Poisha, exchange/refund, cash deposit/in-out and all
accounting entry generation are unchanged; the recovery only recomputes
the stored computed `cash_journal_id` through the ORM — no direct SQL
updates, no hardcoded record IDs, no order/payment/journal-entry changes.

### Modified files (17.0.1.1.0)

- `models/pos_session.py` — compute override, recovery helpers,
  `post_closing_cash_details` guard, `_recover_missing_cash_journals()`.
- `migrations/17.0.1.1.0/post-migrate.py` — upgrade-time recovery.
- `tests/test_pos_session_cash_journal.py` — automated tests (new).
- `tests/__init__.py`, `__manifest__.py` (version `17.0.1.1.0`), this README.

### Installation / upgrade

```bash
odoo-bin -d <database> -u kio_pos_product_exchange
```

On upgrade from `17.0.1.0.0` the post-migration runs
`_recover_missing_cash_journals()`: check the server log for
`Recovered cash journal …` / `Skipped cash journal recovery …` lines
after upgrading.  Fresh installs at `17.0.1.1.0` do not run migrations;
new sessions are handled by the expanded compute + closing guard.
Administrators can also run the recovery manually (Odoo shell):
`env["pos.session"]._recover_missing_cash_journals()`.

### Rollback considerations

Reverting the code (git revert / redeploy `17.0.1.0.0`) does not undo
recovered `cash_journal_id` values — they are correct core-computed
values that standard closing would have produced anyway, and sessions
closed with them stay validly closed.  No data migration needs reversing
(there are no schema changes).  The only effect of a rollback is that
*remaining* stale open sessions would again hit the original core error
at closing; re-upgrading re-enables automatic recovery.

### Automated tests (isolated test database)

`tests/test_pos_session_cash_journal.py` (16 tests) plus the pre-existing
adjustment-visibility test — **17/17 passing**
(`--test-tags /kio_pos_product_exchange`, isolated DB, no production
data touched).  Coverage includes: new session with cash method;
missing/stale journal on an open session and its safe ORM recomputation
(flushed); closing after recovery; no-cash-method configurations
(standard core behaviour preserved); invalid journal type and
cross-company journal refusal; multiple cash methods (ambiguous →
refused); payments recorded in a different journal (recovery and
compute reassignment blocked); payment-method change restrictions and
dependency recomputation; denomination + Poisha; denomination exceeding
cash refused; zero-difference closing; cash loss/profit accounting;
closed sessions unchanged by config changes and by recovery runs;
recovery idempotency across repeated runs; product-exchange and
standard-refund regressions; branch-insulation (fail-closed record
rules / requirement gating) and multi-company behaviour.  The reported
scenario is reproduced exactly: orders 2,995.00 + 697.54, denomination
3,692.00 + Poisha 0.54 = 3,692.54 counted, opening 0, journal initially
missing → journal recovered, session closes, difference 0.00, sales
move posted, no loss/gain entry, no order/payment lost or duplicated.
The 17.0.1.1.0 post-migration was additionally verified end-to-end by
downgrading the test module version to 17.0.1.0.0, creating a stale
session and upgrading (`-u` recovered the session in the migration log).

## Cross-Branch Search: Product List Refresh on Clear

During POS product search, the cross-branch typeahead
(`static/src/js/product_information.js`) loads products that have no
stock in the current branch but stock in another authorised branch into
the POS client database so the normal search box can find them.
Previously, clearing the search (X button, Backspace, Delete, …) left
those products visible in the normal grid until a manual browser
reload, because `db.add_products()` registers them in every category
list permanently and the zero-stock filter treats them as unmanaged.

Fix (frontend only, `ProductsWidget` patch in
`static/src/js/product_information.js`):

- Products that enter the POS database through the typeahead are tracked
  in `_crossBranchProductIds` (products already loaded normally are
  never tracked).
- A `productsToDisplay` getter filter hides tracked products **only
  while the search word is empty**; during an active search they remain
  visible exactly as before.  Products are never removed from the POS
  database, so cart items, refunds and other workflows keep working.
- Products additionally loaded through the standard **Search More**
  flow are un-tracked (`loadProductFromDB` override) and therefore
  qualify under the normal visibility rules again.
- Late typeahead RPC responses arriving after the search was cleared
  (or changed) no longer refresh the grid (`loadCrossBranchProducts`
  only calls `updateProductList()` when its word is still current);
  the loaded products stay hidden while the search is empty and
  reappear when the same keyword is searched again (word cache +
  retained DB products, no refetch needed).  A failed RPC removes the
  word from the fetched cache so the same keyword can be retried.

No backend, search-algorithm, badge, stock-calculation or
sale-restriction behaviour changes.  Covered by QUnit tests in
`static/tests/unit/cross_branch_search_visibility_tests.js`
(run in a real headless-Chrome POS bundle via
`point_of_sale.tests.test_js.WebSuite`): empty-search hiding,
in-search visibility, only-newly-added tracking, late-response race,
same-keyword repeat search, RPC-failure retry, and Search More
un-tracking all pass.  The Python suite
(`--test-tags /kio_pos_product_exchange`) still passes 17/17.
Note: one pre-existing QUnit failure in the older
`internal_product_visibility_tests.js` packaging-barcode test
(`db.add_packagings is not a function` in its mock against this core
build) is unrelated to this change.

## POS Cash Shortage Restriction for Branch Users (17.0.1.2.0)

This section describes the policy before the strict closing change in
17.0.1.4.0.

Branch users (`kio_branch_inventory.group_branch_inventory_user`, excluding `kio_branch_inventory.group_branch_inventory_admin`, `point_of_sale.group_pos_manager`, and `base.group_system`) cannot close a POS session when the counted cash amount is less than the expected cash amount (even by 0.01):

- **Frontend (`ClosePosPopup`)**:
  - Disables the **Close Session** button while a cash shortage exists.
  - Displays an **Insufficient Cash Amount** alert with the formatted shortage amount.
  - Blocks closing through the **Payments Difference** confirmation popup and `closeSession()`.
  - Automatically clears the restriction once counted cash (including Cash Denomination and Poisha inputs) meets or exceeds expected cash.
- **Backend (`pos.session`)**:
  - Enforces server-side validation using authoritative `cash_register_balance_end` and `currency.compare_amounts` in `post_closing_cash_details()`, `_cannot_close_session()`, `action_pos_session_closing_control()`, and `_validate_session()`.
  - Prevents direct RPC or backend closing bypasses and leaves blocked sessions open and recoverable without creating cash loss journal entries.
- **Preserved Behavior**:
  - Excess cash, exact cash (including Poisha), Admin/POS Manager closing, and all unrelated POS/accounting/inventory features remain unchanged.

## Cash Denomination Expected Cash Validation Fix (17.0.1.2.1 - 17.0.1.2.2)

- **Root Cause**:
  - Frontend: `getMaxCashAmount()` in `static/src/js/closing_cash_denominations.js` compared the cash denomination total against `props.default_cash_details.payment_amount` (session cash payments only) instead of `props.default_cash_details.amount` (Expected Cash).
  - Backend: `pos.cash.denomination._check_total_amount_does_not_exceed_cash_amount()` and `pos.session._check_cash_denomination_requirement()` also compared `total_amount` against session cash order payments only (`orders.payment_ids`), excluding opening balance and cash in/out statement lines from Expected Cash (`cash_register_balance_end`).
- **Fix**:
  - Updated `getMaxCashAmount()` in `static/src/js/closing_cash_denominations.js` to use `props.default_cash_details?.amount` (with fallback to `payment_amount` and `0`).
  - Added `pos.session._get_expected_cash_amount()` (invalidating cached cash register fields and returning `cash_register_balance_end`) and updated both backend denomination validations to compare against Expected Cash using `currency.compare_amounts()`, preserving all cash shortage, excess cash, Poisha, and role-based validations.

## Author

Md Rakib Hasan
