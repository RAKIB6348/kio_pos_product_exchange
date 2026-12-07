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
