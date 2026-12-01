# POS Session Closing Cash Discrepancy Investigation

**Project:** Westeen Odoo 17  
**Database:** `westeen` (read-only SQL inspection)  
**POS:** W-01 B.C.D.L Shop No. 73  
**Investigated case:** POS/00151, closed 2026-11-30 13:03:50 (database local time)

## Executive conclusion

The reported credit to the POS cash account is the standard Odoo 17 accounting entry for a cash shortage. POS/00151 opened with ৳547.00, had no recorded POS orders, and was closed with counted cash ৳0.00. Odoo calculated a closing difference of `counted - expected = 0 - 547 = -৳547.00`. It posted a ৳547 debit to the cash journal's Loss Account (Cash Difference Loss) and a ৳547 credit to the BCDL-73 Cash asset account. That credit reduces the cash asset on the Balance Sheet by the missing amount; the offsetting expense recognizes the shortage.

The accounting entry is correct **if the count of zero is true**. If cash was physically present and zero was entered by mistake, the accounting result is factually wrong because the input is wrong, not because Odoo reversed the sign or chose the wrong account. The database contains no evidence that proves the physical count.

The configured maximum authorized difference is unset. In Odoo's close popup, a null limit makes the current user pass the `hasUserAuthority()` check, so the current flow permits the user to confirm posting even a large difference. The custom cash denomination feature does not require a denomination record for POS/00151 because the session had no closed orders; it also does not require a nonzero amount when no denomination detail exists.

## Database evidence

Read-only queries inspected `pos_config`, `pos_session`, `pos_order`, `pos_cash_denomination`, `account_bank_statement_line`, `account_move`, `account_move_line`, journals, accounts, and POS payment method relations.

| Session | Opening cash | Counted close cash | POS orders | Denomination total | Result |
|---|---:|---:|---:|---:|---|
| POS/00150 | ৳0.00 | ৳547.00 | 1 | ৳547.00 | Cash statement ৳547.51, loss ৳0.51; ending cash carry-forward ৳547.00 |
| **POS/00151** | **৳547.00** | **৳0.00** | **0** | **No denomination row** | **Loss adjustment ৳547.00; ending cash carry-forward ৳0.00** |
| POS/00152 | ৳0.00 | ৳747.00 | 1 | ৳747.00 | Cash statement ৳747.51, loss ৳0.51; session closed |

For POS/00151, statement line 105 is `-547.00`, labeled “Cash difference observed during the counting (Loss) - closing”; it is linked to posted move `BCDL/2026/00006` (move id 927) in journal **BCDL-73 Cash** (journal id 11). Its posted lines are:

| Account | Code | Type | Debit | Credit | Balance effect |
|---|---:|---|---:|---:|---:|
| BCDL-73 Cash | 100109 | `asset_cash` | ৳0.00 | **৳547.00** | Cash asset decreases ৳547.00 |
| Cash Difference Loss | 500909 | `expense` | **৳547.00** | ৳0.00 | Loss expense increases ৳547.00 |

Journal 11 has default account 138 (100109 BCDL-73 Cash), Profit Account 79 (400302 Cash Difference Gain), and Loss Account 128 (500909 Cash Difference Loss). The Profit Account was not used in this shortage entry. Odoo created the offsetting loss in the separate statement move; the POS session itself has no `move_id` for this session because there were no orders to book in a POS session move.

The directly preceding POS/00150 entry posted the same direction for its ৳0.51 shortage, and POS/00152 did likewise for ৳0.51. The later session's `cash_register_balance_start = 0.00` verifies that the counted close value of POS/00151 became the next session's opening carry-forward.

For account 100109 through 2026-11-30, database ledger totals were debit ৳31,890.02, credit ৳14,722.51, net debit ৳17,167.51 across all related activity. These totals include other dates and transactions; POS/00151's attributable effect is the credit of ৳547.00 above. The cash deposit dashboard implementation computes its `current_balance` from the configured branch cash journal's default account ledger (`_get_cash_journal_balance`), so this posted credit lowers that displayed account balance by ৳547. The cash deposit module does not create or suppress the POS shortage entry.

The cash denomination module has records for POS/00150 (৳547) and POS/00152 (৳747), but none for POS/00151. In custom server method `_get_cash_denomination_requirement`, denomination is required only when denomination display is enabled, the user is in the branch inventory group, there is at least one closed order, and the closed orders' total is positive. POS/00151 has zero orders, so this requirement evaluates false regardless of its carried opening cash. No cash denomination evidence was saved for that session.

### Read-only query summary

Key findings were obtained with selects equivalent to:

```sql
SELECT id,name,state,start_at,stop_at,cash_register_balance_start,
       cash_register_balance_end_real,move_id,cash_journal_id
FROM pos_session WHERE config_id = 2 ORDER BY id DESC;

SELECT id,amount,payment_ref,pos_session_id,move_id
FROM account_bank_statement_line WHERE pos_session_id IN (150,151,152);

SELECT ml.move_id,ml.date,ml.account_id,a.code,a.name,a.account_type,
       ml.debit,ml.credit,ml.balance,ml.parent_state
FROM account_move_line ml JOIN account_account a ON a.id=ml.account_id
WHERE ml.move_id=927;
```

No records or configuration were modified.

## Current closing workflow

1. The standard POS frontend `ClosePosPopup.confirm()` computes the difference using counted cash minus expected cash. If it needs approval, it shows the “Payments Difference” prompt. `hasUserAuthority()` returns true for POS managers, users within a configured difference cap, **or when `amount_authorized_diff` is null**.
2. `ClosePosPopup.closeSession()` syncs queued orders, calls `pos.session.post_closing_cash_details(counted_cash)`, then `update_closing_control_state_session(notes)`, and finally `close_session_from_ui(...)`.
3. `post_closing_cash_details()` stores `cash_register_balance_end_real = counted_cash`. `cash_register_difference` is computed from the ending real count and the expected end cash (previous session's actual ending cash plus this session's cash movements).
4. `close_session_from_ui()` delegates to session validation. During `_validate_session()`, Odoo creates and posts the POS sales move (when needed), then calls `_post_statement_difference(cash_difference_before_statements, False)`.
5. `_post_statement_difference()` creates a cash statement line in the cash journal. For a negative amount, it sets the counterpart account to `cash_journal_id.loss_account_id`; for a positive amount, it uses `profit_account_id`. The statement move credits/debits the journal's default cash account and offsets it to the configured P&L account.
6. The ending counted cash becomes the next session's opening cash. Consequently POS/00152 correctly starts with zero after POS/00151 was recorded as ending at zero.

## Exact methods and modules

### Standard Odoo 17

- `addons/point_of_sale/static/src/app/navbar/closing_popup/closing_popup.js`
  - `ClosePosPopup.confirm()` — prompts/authorizes acceptance of differences.
  - `getDifference(paymentId)` and `getMaxDifference()` — compute counted minus expected.
  - `hasUserAuthority()` — checks manager/limit; null limit allows the popup to treat the user as authorized.
  - `closeSession()` — sends counted cash to server, moves session to closing control, then calls final close RPC.
- `addons/point_of_sale/models/pos_session.py`
  - `post_closing_cash_details()` — stores the actual count.
  - computed `cash_register_difference` — actual ending balance less expected ending balance.
  - `close_session_from_ui()` — closing RPC and error handling.
  - `_validate_session()` — creates/posts session accounting and records cash difference.
  - `_post_statement_difference()` — creates shortage/surplus statement line and selects Loss/Profit account.
  - `get_closing_control_data()` — calculates expected amount from previous actual closing balance, cash payments, and cash in/out lines.

### Westeen custom code affecting the flow

- `kio_pos_product_exchange/static/src/js/closing_cash_denominations.js`
  - `updateCashCountedFromDenominations()` sets the popup's counted value to the denomination total.
  - `saveCashDenominationData()` persists only denominations with quantity > 0 and returns without creating a row when all are zero.
  - patched `closeSession()` validates denomination limits and required fields, saves denominations, then delegates to Odoo `super.closeSession()`.
- `kio_pos_product_exchange/models/pos_session.py`
  - `_get_cash_denomination_requirement()` / `_check_cash_denomination_requirement()` — denomination controls; no override of the accounting difference logic.
  - `_cannot_close_session()` — adds denomination validation to standard close checks.
  - `_validate_session()` — repeats denomination validation, then delegates to standard accounting close.
- `kio_pos_session_balance/models/pos_session.py` only adds `cash_register_balance_end` to POS-loaded session fields; it does not alter accounting.
- `kio_cash_deposit/models/cash_deposit.py` computes dashboard balances from the cash journal account ledger. It does not override POS close accounting.
- `kio_pos_realtime_cash` is **uninstalled** in the database and is not the live POS cash dashboard path here.

## Root cause and accounting interpretation

The exact trigger is the recorded ending count of zero against expected cash of ৳547.00. Odoo faithfully computed a negative ৳547.00 variance and posted it as a cash loss. A credit balance effect on a cash asset account is normal when cash is missing: credit cash to remove the asset no longer on hand, debit the loss expense as the balancing side.

Therefore:

- **If zero was counted correctly:** the posted credit and loss are the expected accounting adjustment.
- **If cash was present and zero was entered accidentally:** the accounting is inconsistent with physical cash, but the discrepancy originates in the count/approval workflow. Removing the credit or bypassing variance posting would leave the ledger overstated or unbalanced relative to actual cash.

## Actual versus expected entries

For an expected balance of ৳547 and an actual count of ৳0:

```text
Dr Cash Difference Loss (500909)      ৳547
    Cr BCDL-73 Cash (100109)                    ৳547
```

That is both the actual posted entry and the correct entry **conditional on a verified zero physical count**. If a recount establishes actual cash of ৳547, the correct close difference would instead be zero and there should be no shortage adjustment. The system cannot infer that a zero count is wrong based only on the cash amount.

## Effects observed

- **Cash account / Balance Sheet:** cash asset reduced by ৳547 through a posted credit. This is the expected effect of removing missing cash from assets.
- **Profit and Loss:** Cash Difference Loss expense increased by ৳547, reducing profit/equity accordingly.
- **Cash Deposit dashboard:** its account-ledger total includes posted cash journal lines, so the balance falls by ৳547. The dashboard is reflecting the ledger entry, not initiating it.
- **Next session opening:** POS/00152 opening cash is ৳0.00, exactly matching POS/00151's stored actual ending count.
- **Cash denominations:** no record for POS/00151. The custom rule depends on positive closed-order total and did not require a count record for this no-order session, despite positive carried opening cash.

## Recommended solution

Do not suppress or reverse the cash difference accounting entry as a way to permit zero cash. That would conceal a real shortage and leave the Balance Sheet inconsistent with cash on hand.

The safest process/design change is to distinguish a legitimate empty till from a suspicious zero count against a positive expected amount:

1. Keep zero counted cash valid when expected cash is also zero.
2. When counted cash is zero and expected cash is materially positive, require a recount and an explicit reason; require POS manager approval before posting the variance. Preserve the variance posting if the manager confirms the shortage.
3. Configure a finite `amount_authorized_diff` for this POS (and retain manager override) so a null limit does not authorize any cashier to accept any amount. A cap alone is not sufficient if managers can approve; pair it with the zero-versus-positive check and a recorded reason.
4. Make cash denomination validation account for carried opening cash, not only current closed order totals. For a zero count, persist an explicit zero-count attestation/reason or route to manager review, since the current UI omits all-zero denomination rows.
5. If the investigation of physical cash confirms the historical count was wrong, handle that prior period through the approved accounting correction/reconciliation process after review. Do not silently alter this posted move as part of the application fix.

## Potential side effects of a future fix

- A hard prohibition on zero would block legitimate sessions where the till is genuinely empty; do not use that as the guard.
- Approval/reason prompts add close time, particularly on no-sale sessions that carry an opening float.
- Restricting the authorized difference may block operational closures that managers currently accept; select the cap with finance/operations.
- Requiring denomination records for sessions with opening float may affect older workflows and sessions that use cash in/out instead of sales.
- Any change to the cash count must continue to feed `cash_register_balance_end_real`; otherwise the next session opening, cash journal ledger, Cash Deposit dashboard, and Balance Sheet would diverge.
- Keep legitimate shortage/surplus postings on the configured Loss/Profit accounts so the accounting remains auditable.
