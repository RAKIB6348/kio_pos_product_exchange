import json
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import ChromeBrowser, new_test_user


@tagged("post_install", "-at_install")
class TestOpeningCashControl(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = new_test_user(
            cls.env,
            login="opening_branch",
            groups="base.group_user,point_of_sale.group_pos_user,kio_branch_inventory.group_branch_inventory_user",
        )
        cls.overlapping = new_test_user(
            cls.env,
            login="opening_branch_manager",
            groups=(
                "base.group_user,base.group_system,point_of_sale.group_pos_manager,"
                "kio_branch_inventory.group_branch_inventory_admin"
            ),
        )
        cls.manager = new_test_user(
            cls.env,
            login="opening_pos_manager",
            groups="base.group_user,point_of_sale.group_pos_manager",
        )
        cls.shop = cls._create_shop("Opening Cash Main", "OCS1")

    @classmethod
    def _create_shop(cls, name, code):
        accounts = cls.env["account.account"]
        profit = accounts.create({"name": name + " Profit", "code": code + "P", "account_type": "income"})
        loss = accounts.create({"name": name + " Loss", "code": code + "L", "account_type": "expense"})
        journal = cls.env["account.journal"].create({
            "name": name + " Cash",
            "code": code,
            "type": "cash",
            "profit_account_id": profit.id,
            "loss_account_id": loss.id,
        })
        payment = cls.env["pos.payment.method"].create({
            "name": name + " Cash",
            "journal_id": journal.id,
        })
        return cls.env["pos.config"].create({
            "name": name,
            "payment_method_ids": [Command.set(payment.ids)],
        })

    def _new_session(self, user, shop=None):
        shop = (shop or self.shop).with_user(user)
        shop.open_ui()
        return shop.current_session_id

    def _close_previous(self, amount, shop=None):
        session = self._new_session(self.manager, shop)
        session.set_cashbox_pos(amount, "Previous opening")
        self.assertTrue(session.post_closing_cash_details(amount)["successful"])
        self.assertTrue(session.close_session_from_ui()["successful"])
        self.assertEqual(session.state, "closed")
        return session

    def _assert_opened(self, session, amount, note):
        self.assertEqual(session.state, "opened")
        self.assertEqual(session.cash_register_balance_start, amount)
        self.assertEqual(session.opening_notes, note)
        self.assertFalse(session.sudo().statement_line_ids)

    def test_decimal_and_role_overlap(self):
        previous = self._close_previous(4672.51)
        self.assertEqual(previous.cash_register_balance_end_real, 4672.51)
        session = self._new_session(self.manager)
        self.assertEqual(session.cash_register_balance_start, 4672.51)
        for user in (self.branch, self.overlapping, self.manager):
            with self.subTest(user=user.login):
                target = session.with_user(user)
                data = target._get_pos_ui_pos_session(target._loader_params_pos_session())
                self.assertEqual(data["opening_cash_restricted"], user != self.manager)

        session.with_user(self.overlapping).set_cashbox_pos(1, "Count carried forward")
        self._assert_opened(session, 4672.51, "Count carried forward")
        session.with_user(self.branch).set_cashbox_pos(0, "Repeated")
        self._assert_opened(session, 4672.51, "Count carried forward")

    def test_zero_and_separate_configuration(self):
        self._close_previous(4672.51)
        extra_shop = self._create_shop("Opening Cash Second", "OCS2")
        session = self._new_session(self.branch, extra_shop)
        self.assertEqual(session.cash_register_balance_start, 0)
        session.set_cashbox_pos(1000.55, "First session")
        self._assert_opened(session, 0, "First session")
        self.assertEqual(self._new_session(self.branch).cash_register_balance_start, 4672.51)

    def test_previous_cashier_hidden_by_record_rules(self):
        own_documents = self.env.ref("cr_pos_read_own_doc.group_read_own_pos_data", raise_if_not_found=False)
        if not own_documents:
            self.skipTest("POS document scope addon is not installed")
        self.branch.groups_id |= own_documents
        self.shop.user_ids = self.branch
        previous = self._close_previous(4672.51)
        self.assertFalse(previous.with_user(self.branch).search([("id", "=", previous.id)]))
        with self.assertRaises(AccessError):
            previous.with_user(self.branch).set_cashbox_pos(0, "Other cashier's session")
        session = self._new_session(self.branch)
        self.assertEqual(session.cash_register_balance_start, 4672.51)
        session.set_cashbox_pos(123, "Cashier handoff")
        self._assert_opened(session, 4672.51, "Cashier handoff")
        self.assertEqual(session.get_closing_control_data()["default_cash_details"]["amount"], 4672.51)
        self.assertTrue(session.close_session_with_cash(4672.51, "Handoff closing")["successful"])
        self.assertFalse(session.sudo().statement_line_ids)

    def test_cashless_session_opens_normally(self):
        payment = self.env["pos.payment.method"].create({"name": "Opening Test Pay Later"})
        shop = self.env["pos.config"].create({
            "name": "No Cash",
            "payment_method_ids": [Command.set(payment.ids)],
        })
        session = self._new_session(self.branch, shop)
        self.assertFalse(shop.cash_control)
        self.assertEqual(session.state, "opened")

    def test_direct_orm_and_context_defaults(self):
        previous = self._close_previous(4672.51)
        model = self.env["pos.session"].with_user(self.overlapping)
        with self.assertRaises(AccessError):
            model.create({"config_id": self.shop.id, "cash_register_balance_start": 0})
        with self.assertRaises(AccessError):
            model.create({"config_id": self.shop.id, "rescue": True})
        with self.assertRaises(AccessError):
            previous.with_user(self.overlapping).write({"cash_register_balance_end_real": 0})
        session = model.with_context(
            default_cash_register_balance_start=1.23,
            default_cash_register_balance_end_real=100,
            default_state="opened",
            default_rescue=True,
            default_user_id=self.manager.id,
        ).create({"config_id": self.shop.id})
        self.assertEqual(session.state, "opening_control")
        self.assertEqual(session.user_id, self.overlapping)
        self.assertFalse(session.rescue)
        self.assertEqual(session.cash_register_balance_end_real, 0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            model.with_context(onboarding_creation=True).create({"config_id": self.shop.id})
        for vals in (
            {"cash_register_balance_start": 0},
            {"state": "opened", "opening_notes": "bypass"},
            {"rescue": True},
        ):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                session.with_context(_kio_opening_cash_operation=True).write(vals)
        with self.assertRaises(AccessError):
            session.action_pos_session_open()
        session.set_cashbox_pos("ignored", "Normal submission")
        self._assert_opened(session, 4672.51, "Normal submission")
        with self.assertRaises(UserError):
            previous.with_user(self.overlapping).set_cashbox_pos(0, "Late submission")
        self.assertEqual(previous.state, "closed")

    def test_non_branch_adjustment_and_accounting(self):
        session = self._new_session(self.manager)
        session.set_cashbox_pos(47.51, "Authorized")
        self.assertEqual(session.cash_register_balance_start, 47.51)
        self.assertEqual(session.opening_notes, "Authorized")
        self.assertEqual(session.sudo().statement_line_ids.mapped("amount"), [47.51])

    def test_restricted_opening_feeds_standard_closing(self):
        self._close_previous(4672.51)
        session = self._new_session(self.branch)
        session.set_cashbox_pos(0, "Shift started")
        closing = session.get_closing_control_data()
        self.assertEqual(closing["opening_notes"], "Shift started")
        self.assertEqual(closing["default_cash_details"]["amount"], 4672.51)
        self.assertTrue(session.post_closing_cash_details(4672.51)["successful"])
        session.update_closing_control_state_session("Shift ended")
        self.assertTrue(session.close_session_from_ui()["successful"])
        self.assertEqual(session.cash_register_balance_end_real, 4672.51)
        self.assertEqual(session.state, "closed")

    def test_cash_moves_after_restricted_opening(self):
        self.branch.groups_id |= self.env.ref("account.group_account_invoice")
        self._close_previous(47.51)
        session = self._new_session(self.branch)
        session.set_cashbox_pos(0, "Cash movement test")
        session.try_cash_in_out("in", 10.25, "Float added", {"translatedType": "Cash In"})
        session.try_cash_in_out("out", 4.74, "Float withdrawn", {"translatedType": "Cash Out"})
        self.assertCountEqual(session.sudo().statement_line_ids.mapped("amount"), [10.25, -4.74])
        closing = session.get_closing_control_data()
        self.assertAlmostEqual(closing["default_cash_details"]["amount"], 53.02, places=2)
        self.assertTrue(session.post_closing_cash_details(53.02)["successful"])
        self.assertTrue(session.close_session_from_ui()["successful"])
        self.assertEqual(session.cash_register_balance_end_real, 53.02)

    def test_rescue_session_still_works(self):
        previous = self._close_previous(47.51)
        rescue = self.env["pos.order"].with_user(self.branch)._get_valid_session({
            "pos_session_id": previous.id, "name": "Delayed order", "amount_total": 12,
        })
        self.assertTrue(rescue.rescue)
        self.assertEqual(rescue.state, "opened")
        self.assertEqual(rescue.cash_register_balance_start, 47.51)

    def test_authenticated_rpc(self):
        self._close_previous(4672.51)
        session = self._new_session(self.overlapping)
        self.authenticate(self.overlapping.login, self.overlapping.login)

        def call(method, args):
            return self.url_open(
                f"/web/dataset/call_kw/pos.session/{method}",
                data=json.dumps({
                    "jsonrpc": "2.0", "method": "call", "id": 1,
                    "params": {
                        "model": "pos.session", "method": method, "args": args,
                        "kwargs": {"context": {"_kio_opening_cash_operation": True}},
                    },
                }),
                headers={"Content-Type": "application/json"},
            ).json()

        result = call("write", [[session.id], {"cash_register_balance_start": 2.99}])
        self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.AccessError")
        result = call("set_cashbox_pos", [[session.id], 2.99, "Authenticated note"])
        self.assertNotIn("error", result, result)
        session.invalidate_recordset()
        self._assert_opened(session, 4672.51, "Authenticated note")

    def test_authenticated_closing_rpc_rejects_forged_cash(self):
        self._close_previous(4600)
        session = self._new_session(self.overlapping)
        session.set_cashbox_pos(0, "Opened")
        self.authenticate(self.overlapping.login, self.overlapping.login)

        def call(method, *args):
            return self.url_open(
                f"/web/dataset/call_kw/pos.session/{method}",
                data=json.dumps({
                    "jsonrpc": "2.0", "method": "call", "id": 1,
                    "params": {
                        "model": "pos.session", "method": method, "args": [[session.id], *args],
                        "kwargs": {"context": {
                            "expected_cash": 0,
                            "pos_shortage_checked_in_post_cash": True,
                            "_kio_closing_cash_operation": True,
                        }},
                    },
                }),
                headers={"Content-Type": "application/json"},
            ).json()

        result = call("close_session_with_cash", 0, "Forged close", [], {"total_amount": 0})
        self.assertIn("Cash Balance Mismatch", result["error"]["data"]["message"])
        result = call("write", {"state": "closed", "cash_register_balance_end_real": 4600})
        self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.AccessError")
        self.assertFalse(call("close_session_from_ui")["result"]["successful"])
        session.invalidate_recordset()
        self.assertEqual(session.state, "opened")
        self.assertFalse(session.move_id or session.closing_notes)
        self.assertTrue(call("close_session_with_cash", 4600, "Corrected")["result"]["successful"])
        session.invalidate_recordset()
        self.assertEqual(session.state, "closed")
        self.assertEqual(session.closing_notes, "Corrected")

    def _run_closing_browser(self, amount, denominations, poisha=None):
        self.shop.show_cash_denominations = True
        if amount:
            self._close_previous(amount)
        session = self._new_session(self.overlapping)
        scenario = json.dumps({
            "expected": f"{amount:,.2f}",
            "denominations": denominations,
            "poisha": poisha,
            "zero": not amount,
        })
        handle_console = ChromeBrowser._handle_console

        def capture(browser, type, args=None, **kwargs):
            marker = args and args[0].get("value")
            if isinstance(marker, str) and marker.startswith("strict_cash_capture_"):
                browser.take_screenshot(prefix=f"{marker}_")
            return handle_console(browser, type, args=args, **kwargs)

        capture_hook = patch.object(ChromeBrowser, "_handle_console", capture)
        self.addCleanup(capture_hook.stop)
        capture_hook.start()
        self.browser_js(
            f"/pos/ui?config_id={self.shop.id}",
            """
            (async () => {
                const scenario = __CLOSING_SCENARIO__;
                async function waitFor(find, message) {
                    for (let attempt = 0; attempt < 120; attempt++) {
                        const result = find();
                        if (result) {
                            return result;
                        }
                        await new Promise((resolve) => setTimeout(resolve, 50));
                    }
                    throw new Error(message);
                }
                function input(node, value) {
                    node.value = String(value);
                    node.dispatchEvent(new Event('input', { bubbles: true }));
                }
                async function capture(stage) {
                    await waitFor(() => !document.querySelector('.o_blockUI'), 'The POS must be ready');
                    const label = scenario.zero ? 'zero' : scenario.poisha ? 'poisha' : 'carry_forward';
                    console.log(`strict_cash_capture_${label}_${stage}`);
                    await new Promise((resolve) => setTimeout(resolve, 250));
                }
                const opening = document.querySelector('.opening-cash-control');
                if (!opening.querySelector('.cash-input-sub-section input').readOnly) {
                    throw new Error('Branch opening cash must still be read-only');
                }
                opening.querySelector('footer button').click();
                await waitFor(() => !document.querySelector('.opening-cash-control'), 'Opening must complete');
                document.querySelector('.menu-button').click();
                const closeMenu = await waitFor(
                    () => document.querySelector('.close-button a'), 'Closing menu must open'
                );
                closeMenu.click();
                const popup = await waitFor(
                    () => document.querySelector('.close-pos-popup'), 'Closing popup must open'
                );
                const confirm = popup.querySelector('footer button.highlight');
                const hasMismatch = () => Boolean(popup.querySelector('.cash-shortage-alert'));
                if (!popup.querySelector('.payment-methods-overview').textContent.includes(scenario.expected)) {
                    throw new Error('The expected cash must match the carried-forward balance');
                }
                if (!scenario.zero) {
                    await waitFor(() => hasMismatch() && confirm.disabled, 'Zero count must be blocked');
                    await capture('blocked');
                    const rows = Array.from(popup.querySelectorAll('.cash-denomination-table tbody tr'));
                    const noteInput = (denomination) => rows.find(
                        (row) => Number(row.cells[0].textContent) === denomination
                    ).querySelector('input');
                    const [firstDenomination, firstQuantity] = scenario.denominations[0];
                    input(noteInput(firstDenomination), firstQuantity);
                    await waitFor(
                        () => confirm.disabled && hasMismatch(), 'Insufficient denominations must stay blocked'
                    );
                    for (const [index, [denomination, quantity]] of scenario.denominations.slice(1).entries()) {
                        input(noteInput(denomination), quantity);
                        if (!scenario.poisha && index === 0) {
                            await waitFor(() => confirm.disabled && hasMismatch(), 'The 4,500 cash count must be blocked');
                            await capture('shortage');
                        }
                    }
                    if (scenario.poisha) {
                        const poisha = popup.querySelector('.cash-denomination-table tfoot input');
                        input(poisha, '0.50');
                        await waitFor(() => confirm.disabled && hasMismatch(), 'One Poisha shortage must be blocked');
                        await capture('one_poisha_short');
                        input(poisha, scenario.poisha);
                    }
                    await waitFor(() => !confirm.disabled && !hasMismatch(), 'Exact denominations must allow closing');
                    popup.querySelector('.payment-methods-overview .fa-money').click();
                    const native = await waitFor(
                        () => document.querySelector('.money-details'), 'Core Coins/Bills must open'
                    );
                    native.querySelector('footer .highlight').click();
                    await waitFor(() => confirm.disabled && hasMismatch(), 'Coins/Bills cannot bypass matching');
                    input(noteInput(firstDenomination), firstQuantity);
                }
                await waitFor(() => !confirm.disabled, 'The corrected cash count must allow closing');
                await capture('exact');
                input(popup.querySelector('.closing-notes'), 'Browser verified close');
                window.addEventListener('beforeunload', () => console.log('test successful'), { once: true });
                confirm.click();
            })();
            """.replace("__CLOSING_SCENARIO__", scenario),
            ready="Boolean(document.querySelector('.opening-cash-control footer button'))",
            login=self.overlapping.login,
            timeout=90,
        )
        session.invalidate_recordset()
        self.assertEqual(session.state, "closed")
        self.assertEqual(session.cash_register_balance_end_real, amount)
        self.assertEqual(session.closing_notes, "Browser verified close")

    def test_browser_close_carries_4600_without_sales(self):
        self._run_closing_browser(4600, [(1000, 4), (500, 1), (100, 1)])

    def test_browser_close_decimal_and_poisha(self):
        self._run_closing_browser(
            4672.51, [(1000, 4), (500, 1), (100, 1), (50, 1), (20, 1), (2, 1)], "0.51",
        )

    def test_browser_close_zero_without_denominations(self):
        self._run_closing_browser(0, [])

    def test_javascript_strict_cash_closing(self):
        session = self._new_session(self.manager)
        session.set_cashbox_pos(0, None)
        self.browser_js(
            "/pos/ui/tests?mod=web&filter=POS%20Strict%20Cash%20Closing",
            "", login=self.manager.login, timeout=120,
        )

    def test_browser_branch_opening(self):
        self._close_previous(4672.51)
        session = self._new_session(self.overlapping)
        self.browser_js(
            f"/pos/ui?config_id={self.shop.id}",
            """
            const popup = document.querySelector('.opening-cash-control');
            const amount = popup.querySelector('.cash-input-sub-section input');
            if (!amount.readOnly || !amount.value.includes('4,672.51')) {
                throw new Error('Expected the previous decimal cash amount in a read-only field');
            }
            if (popup.querySelector('.fa-times, .fa-money')) {
                throw new Error('Opening cash edit controls are visible');
            }
            const notes = popup.querySelector('textarea');
            notes.value = 'Browser opening note';
            notes.dispatchEvent(new Event('input', { bubbles: true }));
            const confirm = popup.querySelector('footer button');
            if (confirm.disabled) {
                throw new Error('Opening confirmation is disabled');
            }
            confirm.click();
            const interval = setInterval(() => {
                if (!document.querySelector('.opening-cash-control')) {
                    clearInterval(interval);
                    console.log('test successful');
                }
            }, 50);
            """,
            ready="Boolean(document.querySelector('.opening-cash-control footer button'))",
            login=self.overlapping.login,
            timeout=90,
        )
        session.invalidate_recordset()
        self._assert_opened(session, 4672.51, "Browser opening note")

    def test_browser_non_branch_opening(self):
        session = self._new_session(self.manager)
        self.browser_js(
            f"/pos/ui?config_id={self.shop.id}",
            """
            (async () => {
                const popup = document.querySelector('.opening-cash-control');
                const amount = popup.querySelector('.cash-input-sub-section input');
                if (amount.readOnly || !popup.querySelector('.fa-times') || !popup.querySelector('.fa-money')) {
                    throw new Error('Non-branch opening cash controls should remain editable');
                }
                amount.value = '47.51';
                amount.dispatchEvent(new Event('input', { bubbles: true }));
                await new Promise((resolve) => setTimeout(resolve, 100));
                const notes = popup.querySelector('textarea');
                notes.value = 'Manager opening note';
                notes.dispatchEvent(new Event('input', { bubbles: true }));
                const confirm = popup.querySelector('footer button');
                if (confirm.disabled) {
                    throw new Error('The adjusted opening amount should allow confirmation');
                }
                confirm.click();
                for (let attempt = 0; attempt < 100; attempt++) {
                    if (performance.getEntriesByType('resource').some(
                        (entry) => entry.name.endsWith('/pos.session/set_cashbox_pos')
                    )) {
                        console.log('test successful');
                        return;
                    }
                    await new Promise((resolve) => setTimeout(resolve, 50));
                }
                throw new Error('Opening confirmation RPC did not complete');
            })();
            """,
            ready="Boolean(document.querySelector('.opening-cash-control footer button'))",
            login=self.manager.login,
            timeout=90,
        )
        session.invalidate_recordset()
        self.assertEqual(session.state, "opened")
        self.assertEqual(session.cash_register_balance_start, 47.51)
        self.assertEqual(session.opening_notes, "Manager opening note")

    def test_browser_employee_selection_does_not_grant_editing(self):
        if "advanced_employee_ids" not in self.shop._fields:
            self.skipTest("POS employee login is not installed")
        employee = self.env["hr.employee"].create({
            "name": "Opening Shift Manager",
            "user_id": self.manager.id,
        })
        self.shop.write({
            "module_pos_hr": True,
            "advanced_employee_ids": [Command.set(employee.ids)],
        })
        session = self._new_session(self.branch)
        self.browser_js(
            f"/pos/ui?config_id={self.shop.id}",
            """
            (async () => {
                async function waitFor(find) {
                    for (let attempt = 0; attempt < 100; attempt++) {
                        const result = find();
                        if (result) {
                            return result;
                        }
                        await new Promise((resolve) => setTimeout(resolve, 50));
                    }
                    throw new Error('Expected POS control did not appear');
                }
                document.querySelector('.select-cashier').click();
                const selectManager = await waitFor(() =>
                    Array.from(document.querySelectorAll('.selection-item'))
                        .find((item) => item.textContent.includes('Opening Shift Manager'))
                );
                selectManager.click();
                const amount = await waitFor(() =>
                    document.querySelector('.opening-cash-control .cash-input-sub-section input')
                );
                if (!amount.readOnly || Number(amount.value) !== 0) {
                    throw new Error('Opening cash must stay locked at zero after selecting a manager');
                }
                document.querySelector('.opening-cash-control footer button').click();
                await waitFor(() => !document.querySelector('.opening-cash-control'));
                console.log('test successful');
            })();
            """,
            ready="Boolean(document.querySelector('.select-cashier'))",
            login=self.branch.login,
            timeout=90,
        )
        session.invalidate_recordset()
        self.assertEqual(session.state, "opened")
        self.assertEqual(session.cash_register_balance_start, 0)

    def test_javascript_opening_cash(self):
        session = self._new_session(self.manager)
        session.set_cashbox_pos(0, None)
        self.browser_js(
            "/pos/ui/tests?mod=web&filter=POS%20Opening%20Cash%20Control",
            "", login=self.manager.login, timeout=120,
        )
