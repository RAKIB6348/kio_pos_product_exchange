# POS Cash Shortage Restriction Test Report

## 1. Previous Behavior

Previously, Odoo 17's standard POS session closing flow allowed any POS user (including branch users in `kio_branch_inventory.group_branch_inventory_user`) to close a POS session with a counted cash amount lower than the expected cash amount (`cash_register_balance_end`), either directly (when within `amount_authorized_diff` or when `set_maximum_difference` was disabled) or via the **Payments Difference** confirmation popup, posting a cash difference loss statement line.

## 2. Implemented Solution

A strict cash shortage restriction was implemented in `kio_pos_product_exchange` for branch users (`kio_branch_inventory.group_branch_inventory_user`) while preserving existing behavior for Admins (`base.group_system`), Branch Inventory Admins (`kio_branch_inventory.group_branch_inventory_admin`), POS Managers (`point_of_sale.group_pos_manager`), exact cash, and excess cash.

### Modified File Paths

- `models/pos_session.py`
- `static/src/js/closing_cash_denominations.js`
- `static/src/xml/closing_cash_denominations.xml`
- `tests/__init__.py`
- `tests/test_cash_shortage_restriction.py` (new)
- `__manifest__.py` (version bumped to `17.0.1.2.0`)
- `README.md`

### Modified Classes and Methods

- **`models/pos_session.py` — `PosSession` (`_inherit = "pos.session"`)**:
  - `_is_cash_shortage_restricted_user()`
  - `get_cash_shortage_restriction_status()`
  - `_check_cash_shortage_restriction(counted_cash=None)`
  - `post_closing_cash_details(counted_cash)`
  - `_cannot_close_session(bank_payment_method_diffs=None)`
  - `action_pos_session_closing_control(balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None)`
  - `_validate_session(balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None)`
- **`static/src/js/closing_cash_denominations.js` — `ClosePosPopup` (`patch(ClosePosPopup.prototype, ...)`)**:
  - `setup()`
  - `getInitialState()`
  - `loadCashShortageRestrictionStatus()`
  - `getCashShortageAmount()`
  - `hasCashShortageRestriction()`
  - `canConfirm()`
  - `confirm()`
  - `closeSession()`
- **`static/src/xml/closing_cash_denominations.xml` — `kio_pos_product_exchange.ClosePosPopupCashDenominations`**:
  - Added conditional `.cash-shortage-alert` (`alert-danger`) inside `//main[hasclass('modal-body')]`.

## 3. Frontend Validation Details

- `ClosePosPopup.setup()` fetches the user's restriction status from `pos.session.get_cash_shortage_restriction_status`.
- `getCashShortageAmount()` uses `this.getDifference(this.props.default_cash_details.id)`, `this.env.utils.roundCurrency()`, and `this.env.utils.floatIsZero()` to avoid floating-point comparison errors (detecting shortages down to `0.01`).
- `canConfirm()` returns `super.canConfirm(...arguments) && !this.hasCashShortageRestriction()`, disabling the **Close Session** button whenever a restricted branch user has a cash shortage.
- `confirm()` and `closeSession()` await `_cashShortageStatusPromise` and block with an `ErrorPopup` (`Insufficient Cash Amount`) before `super.confirm()` (preventing the **Payments Difference** confirmation popup from opening).
- The `.cash-shortage-alert` banner displays **Insufficient Cash Amount**, the required instruction text, and `Shortage Amount:` formatted via `env.utils.formatCurrency(getCashShortageAmount())`.
- Existing Cash Denomination and Poisha inputs continue to update `state.payments[cashId].counted` via `updateCashCountedFromDenominations()`, automatically clearing the alert and re-enabling **Close Session** once counted cash >= expected cash.

## 4. Backend Validation Details

- `_check_cash_shortage_restriction(counted_cash=None)` invalidates and reads authoritative `cash_register_balance_end`, compares `counted_cash` (or `cash_register_balance_end_real` when `counted_cash is None`) against `expected_cash` using `currency.compare_amounts(actual_counted, expected_cash) < 0`, and raises `UserError` with expected, counted, and shortage amounts.
- Enforced across all closing entry points:
  - `post_closing_cash_details()` validates `counted_cash` before `super()` writes `cash_register_balance_end_real` (passing `pos_shortage_checked_in_post_cash=True` in context so `super()`'s `_cannot_close_session()` does not compare against the pre-write `0.0` balance).
  - `_cannot_close_session()` enforces `_check_cash_shortage_restriction()` for `close_session_from_ui()`.
  - `action_pos_session_closing_control()` enforces `_check_cash_shortage_restriction()` for non-rescue sessions before transitioning to `closing_control`.
  - `_validate_session()` enforces `_check_cash_shortage_restriction()` before stock picking creation, account move generation, or statement difference posting.

## 5. Branch User Permission Verification

- `_is_cash_shortage_restricted_user()` restricts users in `kio_branch_inventory.group_branch_inventory_user` who are NOT in `kio_branch_inventory.group_branch_inventory_admin`, `point_of_sale.group_pos_manager`, or `base.group_system`.
- Verified via `test_05_admin_and_pos_manager_preserved_with_shortage` and `test_08_restriction_status_rpc` that Admins and POS Managers retain existing behavior.

## 6. Accounting Impact Verification

- Verified in `test_02_branch_user_shortages_blocked_and_accounting_untouched`: blocked closing attempts (0.01, 0.02, 45.02 shortages) leave `session.state == "opened"`, `order.state == "paid"`, `session.move_id == False`, zero new `account.move` records, and zero new `statement_line_ids`.
- Verified in `test_01_branch_user_exact_cash_and_poisha_allowed`: exact cash closing (including Poisha) posts `session.move_id` normally without creating any cash difference statement line.

## 7. Automated & Regression Test Results

Executed on isolated test database `kio_cash_shortage_isolated_test` using:

```bash
/home/rakib/odoo17_env/bin/python3 /home/rakib/odoo17_env/odoo-17.0/odoo-bin \
  -c /home/rakib/odoo17_env/odoo-17.0/odoo.conf \
  -d kio_cash_shortage_isolated_test --http-port=8099 \
  -u kio_pos_product_exchange --test-enable \
  --test-tags /kio_pos_product_exchange --stop-after-init --log-level=test
```

### New Automated Tests (`TestPosCashShortageRestriction`)

| Test Method | Coverage | Result |
|---|---|---|
| `test_01_branch_user_exact_cash_and_poisha_allowed` | Branch user exact cash + Poisha (1695.02), accounting preserved | Passed |
| `test_02_branch_user_shortages_blocked_and_accounting_untouched` | Shortages of 0.01, 0.02, 45.02 blocked; no accounting entries | Passed |
| `test_03_branch_user_corrected_after_rejection_allowed` | Rejected session remains recoverable and closes after correction | Passed |
| `test_04_branch_user_excess_cash_preserves_existing_behavior` | Excess cash (+4.98) preserves existing behavior | Passed |
| `test_05_admin_and_pos_manager_preserved_with_shortage` | Admin and POS Manager can close with shortage | Passed |
| `test_06_rpc_and_backend_bypass_attempts_blocked` | `close_session_from_ui`, `action_pos_session_closing_control`, `action_pos_session_validate`, `action_pos_session_close`, `_validate_session` blocked | Passed |
| `test_07_multiple_branches_and_newly_created_shop` | Multiple branches and newly created POS shops enforced | Passed |
| `test_08_restriction_status_rpc` | `get_cash_shortage_restriction_status` role verification | Passed |

### Regression Tests

- `TestExchangeAdjustmentVisibility` (1 test): Passed
- `TestPosSessionCashJournal` (16 tests, covering cash denomination, Poisha calculation, cash journal recovery, payment methods, exchange/refund regressions): Passed

### Test Counts

- **Total post-tests executed**: 25 (31 test cases including subtests)
- **Passed**: 25 (31/31)
- **Failed**: 0
- **Errors**: 0

## 8. Untested Scenarios or Limitations

- Frontend OWL UI interactions in `ClosePosPopup` (button disabled state, alert banner rendering, and `ErrorPopup` interception) were verified by code inspection and backend RPC contract; no headless-browser QUnit/tour test was executed for `ClosePosPopup`.

## 9. Final Implementation Status

**Complete** — All backend and frontend cash shortage validations are implemented, documented, and verified with 25/25 passing automated and regression tests on an isolated test database.
