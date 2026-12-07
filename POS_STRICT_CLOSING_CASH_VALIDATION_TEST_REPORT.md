# POS Strict Closing Cash Validation Test Report

## Executive Summary

`kio_pos_product_exchange` **17.0.1.4.0** enforces exact closing cash for the authenticated Branch User on standard cash-controlled POS sessions with positive Expected Cash. Shortages and excesses both block closing, including a one-Poisha difference or a shift with no sales. Zero expected and zero counted can close with an empty denomination table.

The test run used `kio_strict_closing_isolated_20261207`, a clone of the already-isolated opening cash test database, with a separate filestore and a loopback test server. The addon source was loaded from the active checkout at `/home/rakib/odoo17_env/odoo-17.0/custom_addons/westeen/custom-addons/kio_pos_product_exchange`. The test database also included the real Westeen Cash Deposit, Cash In / Cash Out, Payment Method Correction, POS HR, and own-document addons. Production records, sessions, module version and assets were outside the run.

## Verified Root Cause

- The old rule blocked `counted < expected` only. It explicitly exempted POS Managers, Branch Inventory Admins and Settings users.
- All 20 active Branch Users in the investigation's database snapshot had POS Manager membership. They therefore followed the core Payments Difference confirmation path.
- The old excess check capped the custom denomination total. Core's separately editable Counted Cash and Coins/Bills popup could supply a different count.
- The POS-user session ACL allowed generic state and count writes. The existing opening guard protected historical and opening sessions but did not require the closing workflow for active sessions.

## Implemented Solution

| Case | Previous behavior | 17.0.1.4.0 |
| --- | --- | --- |
| Covered user, positive Expected Cash | Shortage rejected for the subset without exemptions. Manual excess could be accepted. | Shortage and excess rejected with `currency.compare_amounts()`. Validated denominations must agree with the accepted count when required or supplied. |
| Positive Expected Cash with no sales | Role exemptions and order-based denomination requirements could allow closing with a mismatch. | Apply exact matching regardless of order count. A carried-forward 4,600.00 requires a count of 4,600.00. |
| Zero Expected Cash and zero counted | A positive-sales session could still require a positive denomination entry. | An empty denomination breakdown is valid. Other Odoo closing validations still apply. |
| Zero expected with a positive count | Allowed or rejected through existing role, denomination and accounting checks. | The same legacy checks remain. |
| Negative Expected Cash | Existing shortage exemptions, cap and signed count handling. | The same legacy policy remains. |
| Non-Branch User | Standard cash mismatch authorization and accounting. | Standard authorization and accounting paths continue. |

### Permission Matrix

| Authenticated Odoo login | Exact closing cash rule for positive expected |
| --- | --- |
| Branch User | Applies |
| Branch User + POS Manager | Applies |
| Branch User + Branch Inventory Admin or Settings | Applies |
| Non-Branch User, including a POS Manager or administrator | Standard Odoo closing |
| Branch User selects a different POS employee | The rule continues to follow the authenticated Odoo login |

Cashless and offline rescue operations follow their existing accounting workflows. A rescue session can use Odoo's computed closing amount without a cashier denomination table.

### Backend Security Validation

- The model checks the submitted count before saving and rechecks the stored count at state transition and accounting finalization. Protected branch users cannot set the counted amount or closing state directly through generic ORM writes. The trusted path uses process-local markers that JSON context values cannot reproduce. Guards also cover active branch cash setup and generic edits to branch denomination evidence.
- The popup and backend use the same Odoo theoretical cash formula. Testing exposed a scope discrepancy where a cashier could close the authorized drawer but could not read a prior cashier session or one of the statement records. The covered closing computation uses complete totals for that authorized drawer, after verifying session and config access. It uses those same totals for final cash-difference calculation. The underlying session, payment, statement and branch document access rules still apply, and the calculation does not expose the hidden source records.
- The new `close_session_with_cash()` call saves denomination evidence, accepted count, note, state and final close within the same transaction. An invalid request rolls back its changes. Existing compatibility endpoints still validate their own stage and recheck at finalization. The core balancing wizard retains its rollback behavior.
- The close RPC locks the session row. POS order ingestion, payment writes and related statement movement also coordinate on that row. The repeatable-read transaction retries when the snapshot is outdated. The independent contention test confirmed that two requests can both receive a successful acknowledgment while one final close, one breakdown, and one note are persisted.
- Authorization is based on the current login. No frontend expected amount, selected employee, or caller-supplied security flag determines whether the cash is accepted.

### Frontend Validation

The existing Closing Session popup keeps the cash/other payment table, native Coins/Bills, close note, Daily Sales Report, denomination entry and Poisha. **Cash Balance Mismatch** shows Expected Cash, Counted Cash and the signed difference. The button disables and re-enables as the count changes. Permission-load failure offers a retry and keeps closing disabled. The existing Payments Difference confirmation remains available for eligible non-cash differences and cannot authorize a covered cash mismatch. The branch close refreshes the expected amount after syncing orders. Local note and denomination inputs remain available for correction when validation fails.

## Modified Files

| File | Change |
| --- | --- |
| `models/pos_session.py` | Scope, expected cash, denomination matching, close guards, locked transactional endpoint and compatibility paths. |
| `models/pos_cash_denomination.py` | Keeps branch denomination write operations inside the trusted closing workflow. |
| `models/pos_cash_balance_sources.py`, `models/__init__.py` | Coordinates payment and cash statement changes with session locking; guards active cash payment setup. |
| `models/pos_config.py`, `models/pos_order.py` | Protects active cash setup, and coordinates order ingestion with the drawer lock. |
| `static/src/js/closing_cash_denominations.js`, `static/src/xml/closing_cash_denominations.xml` | OWL policy, warning, confirmation and retry behavior. |
| `__manifest__.py` | Version 17.0.1.4.0 and QUnit asset. |
| `tests/test_cash_shortage_restriction.py`, `tests/test_pos_session_cash_journal.py`, `tests/test_opening_cash_control.py` | Updated strict policy expectations; model, authenticated RPC, browser, and regression coverage. |
| `static/tests/unit/strict_closing_cash_tests.js`, `tests/strict_closing_concurrency.py` | QUnit cases and a standalone two-transaction test for the dedicated isolated database. |
| `README.md`, this report | Business rules, deployment guidance and verification. |

## Automated and Regression Test Results

**Full isolated Odoo run: 64 passed, 0 failed, 0 skipped, 0 errors.** Opening and closing QUnit wrappers are included in those 64. The strict-closing QUnit wrapper ran **five cases with 28 passing assertions**. The opening-control wrapper ran **three cases with 14 passing assertions**. A separate two-transaction concurrency run passed with zero failures or errors. Python, JavaScript and XML syntax checks passed, as did `git diff --check`.

| Suite | Passed | Failed | Skipped | Errors | Coverage |
| --- | ---: | ---: | ---: | ---: | --- |
| Branch cash model tests | 16 | 0 | 0 | 0 | Positive/zero/negative cases, role overlap, cash evidence, workflow security, payment correction, rescue. |
| Opening/closing Python, RPC, browser and QUnit runners | 19 | 0 | 0 | 0 | Branch/non-branch opening, actor identity, previous cashier visibility, authenticated bypass, three live popup closing scenarios in the test database. |
| Cash journal / Poisha / exchange regression | 16 | 0 | 0 | 0 | Journal recovery, cash denominations, profit/loss accounting, cash/no-cash, product exchange/refunds and closed history integrity. |
| Cash Deposit | 7 | 0 | 0 | 0 | Real approval lowers theoretical cash from 100.00 to 60.00, links the expected move and statement, and rejects deposits after closing starts. |
| Core Daily Sales Report | 5 | 0 | 0 | 0 | Core report totals, session cash and bank data, and cash rounding. |
| Exchange visibility | 1 | 0 | 0 | 0 | Existing adjustment-product visibility. |
| Independent concurrency test | 1 | 0 | 0 | 0 | Genuine PostgreSQL lock contention, serialization retry and idempotent replay. Separate from the 64. |

| Requested IDs | Executed verification |
| --- | --- |
| TC01–TC04, TC09 | Carried forward 4,600.00 with no sales. Counts 0, 4,500 and 4,700 rejected. Exact count closed without an adjustment line. |
| TC05–TC07 | 4,672.50 and 4,672.52 rejected against 4,672.51. The exact count including 0.51 Poisha closed. BDT currency comparison independently verified the one-Poisha differences. |
| TC08 | Zero/zero closed with no custom header. Covered the browser flow and a cash-enabled model fixture with bank-only sales. |
| TC10–TC12 | Branch POS Manager and Branch Inventory Admin/Settings blocked for mismatched cash. Non-Branch administrator closed through the legacy approval path. |
| TC13–TC15 | Actual authenticated JSON-RPC, direct ORM, backend closing actions and a forged expected/context rejected without closing the session. |
| TC16–TC17 | Count and denomination evidence mismatch rejected and rolled back. Corrected denomination and Poisha values then closed. |
| TC18–TC22 | Cash Deposit, Cash In/Out, journal recovery, opening cash, and per-configuration/branch tests passed. Payment Method Correction changed cash expected from 25.00 to zero when payment moved to bank. |
| TC23–TC24 | Duplicate confirmation blocked in QUnit. Real concurrent attempts produced one completed close; mismatch left no invalid count, denomination record, state, move or closing note in the transactional model/RPC tests. |
| TC25–TC26 | QUnit verified fail-closed permission handling; actual native Coins/Bills in the closing popup could not override cash matching. The entered custom breakdown remained available for correction. |
| TC27–TC28 | Existing behavior exercised with an excess on a zero-expected session and a negative theoretical drawer from Cash Out. |
| TC29 | A changed server payment invalidated a previously accepted count. QUnit verified order sync precedes refresh and a stale count prevents submission. |

Earlier verification runs exposed a record-visibility discrepancy in cash totals and missing localization/POS HR stubs in the QUnit fixtures. Those were corrected before the successful full run.

## Browser Verification

Headless Chrome used authenticated test users through Odoo `HttpCase`. A Branch User with overlapping manager and administrator access opened the existing read-only opening popup, then used the actual Closing Session menu. The closing tests covered the initial zero count, insufficient denominations, exact 4,600.00, one-Poisha shortage, exact 4,672.51, native Coins/Bills entering a mismatched count, and zero cash with an empty breakdown. Each successful browser close also checked the session's stored count and note. The isolated accounting fixture displays USD with two decimal places. The BDT comparison was executed separately in the model tests.

After placing the alert above the payment table, the three actual-popup closing
browser tests were rerun. **3 passed, 0 failed, 0 skipped, 0 errors.**

- [4,600.00 expected and zero counted](/tmp/kio-strict-closing.ZIkJHZ/screens-review/kio_strict_closing_isolated_20261207/screenshots/strict_cash_capture_carry_forward_blocked_20261207_063759_323677_TestOpeningCashControl.png)
- [4,500.00 counted with a −100.00 difference](/tmp/kio-strict-closing.ZIkJHZ/screens-review/kio_strict_closing_isolated_20261207/screenshots/strict_cash_capture_carry_forward_shortage_20261207_063759_527338_TestOpeningCashControl.png)
- [Exact 4,600.00 ready to close](/tmp/kio-strict-closing.ZIkJHZ/screens-review/kio_strict_closing_isolated_20261207/screenshots/strict_cash_capture_carry_forward_exact_20261207_063759_987328_TestOpeningCashControl.png)
- [One Poisha short and blocked](/tmp/kio-strict-closing.ZIkJHZ/screens-review/kio_strict_closing_isolated_20261207/screenshots/strict_cash_capture_poisha_one_poisha_short_20261207_063804_315096_TestOpeningCashControl.png)
- [Exact 4,672.51 ready to close](/tmp/kio-strict-closing.ZIkJHZ/screens-review/kio_strict_closing_isolated_20261207/screenshots/strict_cash_capture_poisha_exact_20261207_063804_717197_TestOpeningCashControl.png)
- [Zero/zero with no denominations, ready to close](/tmp/kio-strict-closing.ZIkJHZ/screens-review/kio_strict_closing_isolated_20261207/screenshots/strict_cash_capture_zero_exact_20261207_063807_855202_TestOpeningCashControl.png)

## Reproduction

From the Odoo installation root, use the dedicated, initialized isolated test
database and its separate data directory. Install Payment Method Correction and
the Westeen POS/cash regression addons before running the combined suite.

```bash
PYTHONDONTWRITEBYTECODE=1 /home/rakib/odoo17_env/bin/python3 odoo-bin -c odoo.conf \
  -d kio_strict_closing_isolated_20261207 \
  --db-filter='^kio_strict_closing_isolated_20261207$' \
  --data-dir=/tmp/kio-strict-closing.ZIkJHZ \
  --http-interface=127.0.0.1 --http-port=8108 \
  -u point_of_sale,kio_pos_product_exchange,kio_cash_deposit --test-enable \
  --test-tags '/point_of_sale:TestReportSession,/kio_pos_product_exchange,/kio_cash_deposit' \
  --stop-after-init
```

Run the independent concurrency check in an Odoo shell explicitly connected to
the dedicated test database. It commits synthetic fixtures so two PostgreSQL
transactions can see the same session.

```python
from odoo.addons.kio_pos_product_exchange.tests.strict_closing_concurrency import test_concurrent_close

test_concurrent_close(env)
```

## Remaining Limitations

- The existing policy for positive counted cash against zero Expected Cash and for negative Expected Cash remains pending a business decision. The legacy denomination cap and role exemptions still determine outcomes for those cases.
- The concurrent test exercised two genuine closing transactions. Deposit, cash movement, payment correction and sync were verified separately. Hardware drawers, a production-size audit history and a concurrent race for each type of cash writer were outside this run.
- The authoritative cash total can include a prior session or movement that is absent from the actor's line-level breakdown due to record rules. The popup's total and final accounting check use the same authorized drawer total. The breakdown keeps its existing visibility.
- The early suite iterations exposed pre-existing environment warnings, including the Monetary `digits` warning on the Poisha model. The final selected suites completed successfully. This change adds no field, group, per-shop setup, or historical data migration.

## Module Upgrade Instructions and Deployment Readiness

The implementation is ready for deployment review. The production database has
not been upgraded. After approval, deploy the addon to the verified active
checkout, use the intended database and configuration with the existing Odoo
module upgrade procedure, then restart Odoo and reload terminal assets:

```bash
odoo-bin -c <odoo-config> -d <approved-database> -u kio_pos_product_exchange --stop-after-init
```

For deployment verification, use an authorized branch login and a non-branch
manager on a test terminal. Check the closing amounts and the version loaded
by the POS before enabling the change on live terminals.
