# POS Opening Cash Control Test Report

## Implementation

`kio_pos_product_exchange` 17.0.1.3.0 locks the opening cash amount for any authenticated Odoo login in `kio_branch_inventory.group_branch_inventory_user`. POS Manager, Branch Inventory Admin and Settings membership leave the opening lock in effect. Non-Branch Users keep the core controls and the existing accounting treatment of opening adjustments.

The normal Odoo session creation path still seeds `cash_register_balance_start`. The frontend renders that amount as read-only for a restricted login and omits the clear and opening denomination controls. It waits for the server before closing the popup. The backend locks the session row and uses the stored amount for confirmation, ignoring the amount sent by a restricted client. It keeps the normal note and chatter handling. Retry after a successful restricted opening leaves the original confirmation intact. The ORM guard protects the starting amount, session identity, relevant state changes and the recorded closing cash of an already closed session. An internal server context keeps core session creation and offline rescue creation working.

## Active checkout and isolation

- Active checkout `/home/rakib/odoo17_env/odoo-17.0/custom_addons/westeen/custom-addons/kio_pos_product_exchange`, based on commit `48fde1b`. This is the checkout in the running Odoo configuration's `addons_path`.
- Isolated database `kio_opening_cash_isolated_20261207`, initialized from Odoo modules and demo data. The test instance used its own filestore and listened on loopback port 8107. No production records or filestore data were copied into the fixture.
- The test environment included `pos_hr`, `cr_pos_read_own_doc`, `kio_cash_deposit`, and the Westeen Cash In / Cash Out, balance and history addons. Authenticated browser tests used headless Chrome through Odoo `HttpCase`.

## Modified files

| File | Change |
| --- | --- |
| `models/pos_session.py` | Login group check and POS loader flag. Backend restricted confirmation and ORM protection using Odoo's existing starting balance. |
| `models/pos_order.py` | Carries server-only authorization through Odoo's standard rescue session factory. |
| `static/src/js/opening_cash_control.js` | OWL popup patch for restricted controls and awaited confirmation. |
| `static/src/xml/opening_cash_control.xml` | Opening popup inheritance for the read-only display and conditional edit controls. |
| `__manifest__.py` | Version 17.0.1.3.0 and asset registration. |
| `tests/__init__.py`, `tests/test_opening_cash_control.py` | Python, authenticated JSON-RPC and browser coverage. |
| `static/tests/unit/opening_cash_control_tests.js` | POS QUnit coverage for restricted confirmation, failure/retry and the denomination handler. |
| `README.md`, `POS_OPENING_CASH_CONTROL_TEST_REPORT.md` | Opening policy, behavior and validation. |

The previous investigation report remains the record of the pre-implementation source and database findings.

## Final test results

The final isolated run completed on 7 December 2026 with **46 Odoo post-install tests passed, 0 failed, 0 errors, and 0 skipped**. The QUnit runner is one of the 46 Odoo tests and ran **3 JavaScript cases with 14 passing assertions**.

| Suite | Passed | Failed | Errors | Verified behavior |
| --- | ---: | ---: | ---: | --- |
| Opening cash Python and authenticated RPC | 10 | 0 | 0 | Branch and privilege overlap, decimal carry-forward, zero and cashless sessions, two configurations, owner-only cashier handoff and denial outside scope, direct writes and create defaults, forged context and duplicate creation, retry, offline rescue, non-branch accounting, normal closing, Cash In and Cash Out. |
| Opening cash browser integration | 3 | 0 | 0 | Branch popup shows 4,672.51 read-only, with no clear or denomination controls, accepts the note and opens. A regular POS Manager can edit and confirm. Selecting a manager employee on a Branch User login keeps opening cash locked and allows confirmation at zero. |
| Opening cash QUnit wrapper | 1 | 0 | 0 | Three cases cover using the loaded decimal amount, awaiting one confirmation, preserving zero and the note on a failed request, retrying, and guarding the denomination/drawer action. |
| Existing closing cash shortage suite | 8 | 0 | 0 | Existing closing policy, exact cash including Poisha, shortage and excess handling, authorization, and recovery after rejection. |
| Existing cash journal suite | 16 | 0 | 0 | Journal consistency and recovery, denomination and Poisha, cash payment methods, loss/profit accounting, closing and exchange/refund flows. |
| Existing exchange visibility suite | 1 | 0 | 0 | Exchange adjustment product remains hidden in ordinary POS use. |
| Existing Cash Deposit suite | 7 | 0 | 0 | Available balance, branch and session validation, approved deposits, journal entries, and approval after the session starts closing. |

Python syntax, XML parsing, JavaScript syntax, and whitespace checks also passed.

The first combined install-and-test attempt stopped during discovery when the unrelated `kio_account_reports` tests tried to import the unavailable Enterprise `account_reports` package. Installing dependencies separately and targeting the two requested suites resolved that discovery issue. Earlier runs exposed test harness issues with Odoo's RPC success envelope, browser readiness and request timing, the installed QUnit assertions, and the Cash In / Cash Out fixture's accounting permission. The final run used the corrected harness and tested all three browser flows and both existing regression modules.

### Reproduce the final suite

Run from `/home/rakib/odoo17_env/odoo-17.0` after initializing an isolated Odoo database and installing the tested addons described above.

```bash
/home/rakib/odoo17_env/bin/python3 odoo-bin -c odoo.conf \
  -d kio_opening_cash_isolated_20261207 \
  --db-filter='^kio_opening_cash_isolated_20261207$' \
  --data-dir=/tmp/kio-opening-cash.bIW3Kv \
  --http-interface=127.0.0.1 --http-port=8107 \
  -u kio_pos_product_exchange,kio_cash_deposit \
  --test-enable --test-tags /kio_pos_product_exchange,/kio_cash_deposit \
  --stop-after-init
```

## Remaining limits

- The implementation uses the starting balance Odoo already stored, including for sessions that were pending before deployment. The feature does not reconcile legacy balances or change Odoo's prior-session selection.
- Confirmation replay is covered. The suite did not simulate simultaneous requests from multiple browser tabs or run on physical POS and cash-drawer hardware.
- Cash In / Cash Out was exercised through the authenticated user's model path with the existing Accounting/Billing permission. Cash Deposit, Poisha and journal recovery ran through the existing regression suites.
- Production module upgrade and asset deployment were outside this run. During testing the checkout and `origin/main` advanced independently of the implementation session. The implementation session issued no commit or push.
