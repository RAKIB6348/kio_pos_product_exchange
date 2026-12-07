# -*- coding: utf-8 -*-
"""Backend coverage for strict branch cash closing."""

from random import randint

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPosCashShortageRestriction(TransactionCase):
    @classmethod
    def _get_account(cls, code, name, account_type):
        account = cls.env["account.account"].search([("code", "=", code)], limit=1)
        if not account:
            account = cls.env["account.account"].create(
                {"name": name, "code": code, "account_type": account_type}
            )
        return account

    @classmethod
    def _get_journal(cls, code, name, journal_type):
        journal = cls.env["account.journal"].search([("code", "=", code)], limit=1)
        if not journal:
            journal = cls.env["account.journal"].create(
                {"name": name, "code": code, "type": journal_type}
            )
        return journal

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.email = "pos-shortage-test@example.com"

        cls.income_account = cls._get_account("SINC01", "Shortage Test Income", "income")
        cls.profit_account = cls._get_account("SPRO01", "Shortage Test Profit", "income")
        cls.loss_account = cls._get_account("SLOS01", "Shortage Test Loss", "expense")
        cls.sale_journal = cls._get_journal("SPOS01", "Shortage Test POS Sales", "sale")
        cls.bank_journal = cls._get_journal("SBK01", "Shortage Test Bank", "bank")
        cls.bank_pm = cls.env["pos.payment.method"].create(
            {"name": "Shortage Test Bank PM", "journal_id": cls.bank_journal.id}
        )

        cls.product = cls.env["product.product"].create(
            {
                "name": "Shortage Test Product",
                "type": "service",
                "available_in_pos": True,
                "list_price": 100.0,
                "taxes_id": [(5, 0, 0)],
            }
        )
        cls.product.property_account_income_id = cls.income_account

        cls.internal_user_group = cls.env.ref("base.group_user")
        cls.branch_user_group = cls.env.ref("kio_branch_inventory.group_branch_inventory_user")
        cls.branch_admin_group = cls.env.ref("kio_branch_inventory.group_branch_inventory_admin")
        cls.pos_user_group = cls.env.ref("point_of_sale.group_pos_user")
        cls.pos_manager_group = cls.env.ref("point_of_sale.group_pos_manager")

        cls.branch_user = cls.env["res.users"].create(
            {
                "name": "Branch Cashier",
                "login": "branch_cashier_shortage_test",
                "email": "branch_cashier_shortage_test@example.com",
                "groups_id": [(6, 0, [cls.internal_user_group.id, cls.pos_user_group.id, cls.branch_user_group.id])],
            }
        )
        cls.pos_manager_user = cls.env["res.users"].create(
            {
                "name": "POS Manager Shortage Test",
                "login": "pos_manager_shortage_test",
                "email": "pos_manager_shortage_test@example.com",
                "groups_id": [(6, 0, [cls.internal_user_group.id, cls.pos_manager_group.id, cls.branch_user_group.id])],
            }
        )
        cls.admin_user = cls.env.ref("base.user_admin")
        cls.branch_admin = cls.env["res.users"].create({
            "name": "Branch Closing Administrator",
            "login": "branch_closing_admin",
            "groups_id": [(6, 0, [
                cls.internal_user_group.id, cls.pos_manager_group.id,
                cls.branch_admin_group.id, cls.env.ref("base.group_system").id,
            ])],
        })

    @classmethod
    def _new_cash_journal_pm(cls):
        cls._cash_seq = getattr(cls, "_cash_seq", 0) + 1
        journal = cls.env["account.journal"].create(
            {
                "name": "Shortage Cash Journal %s" % cls._cash_seq,
                "code": "SC%03d" % cls._cash_seq,
                "type": "cash",
                "loss_account_id": cls.loss_account.id,
                "profit_account_id": cls.profit_account.id,
            }
        )
        payment_method = cls.env["pos.payment.method"].create(
            {"name": "Shortage Cash PM %s" % cls._cash_seq, "journal_id": journal.id}
        )
        return journal, payment_method

    def _make_config(self, name, payment_methods, show_denominations=False):
        return self.env["pos.config"].create(
            {
                "name": name,
                "journal_id": self.sale_journal.id,
                "payment_method_ids": [(6, 0, payment_methods.ids)],
                "show_cash_denominations": show_denominations,
            }
        )

    def _open_session(self, config, opening_cash=0.0):
        config.open_ui()
        session = config.current_session_id
        self.assertTrue(session, "POS session was not opened")
        if session.state == "opening_control":
            session.set_cashbox_pos(opening_cash, None)
        return session

    def _create_order(self, session, amount, payment_method):
        uid = "shortage-test-%s-%s" % (session.id, randint(1, 10 ** 9))
        line = (
            0,
            0,
            {
                "id": randint(1, 10 ** 9),
                "pack_lot_ids": [],
                "price_unit": amount,
                "product_id": self.product.id,
                "price_subtotal": amount,
                "price_subtotal_incl": amount,
                "qty": 1,
                "tax_ids": [(6, 0, [])],
            },
        )
        payments = (
            [
                (
                    0,
                    0,
                    {
                        "amount": amount,
                        "name": fields.Datetime.to_string(fields.Datetime.now()),
                        "payment_method_id": payment_method.id,
                    },
                )
            ]
            if payment_method
            else []
        )
        data = {
            "data": {
                "amount_paid": amount if payment_method else 0.0,
                "amount_return": 0.0,
                "amount_tax": 0.0,
                "amount_total": amount,
                "date_order": fields.Datetime.to_string(fields.Datetime.now()),
                "fiscal_position_id": False,
                "pricelist_id": session.config_id.pricelist_id.id,
                "lines": [line],
                "name": uid,
                "partner_id": False,
                "pos_session_id": session.id,
                "sequence_number": len(session.order_ids) + 1,
                "statement_ids": payments,
                "uid": uid,
                "user_id": self.env.user.id,
                "to_invoice": False,
            },
            "id": uid,
            "to_invoice": False,
        }
        order_id = self.env["pos.order"].create_from_ui([data])[0]["id"]
        return self.env["pos.order"].browse(order_id)

    def _save_denominations(self, session, user, notes, poisha=0.0):
        line_ids = [
            [
                0,
                0,
                {
                    "denomination": str(val),
                    "note_qty": qty,
                    "amount": float(val * qty),
                },
            ]
            for val, qty in notes
        ]
        return session.with_user(user).save_cash_denomination_data(
            {
                "closing_date": fields.Datetime.to_string(fields.Datetime.now()),
                "poisha_amount": poisha,
                "line_ids": line_ids,
            }
        )

    def test_01_branch_user_exact_cash_and_poisha_allowed(self):
        """Branch user with exact counted cash (including Poisha) can close normally."""
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Branch Exact Cash", cash_pm, show_denominations=True)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1695.02, cash_pm)

        self._save_denominations(
            session,
            self.branch_user,
            [(1000, 1), (500, 1), (100, 1), (50, 1), (20, 2), (5, 1)],
            poisha=0.02,
        )
        res = session.with_user(self.branch_user).post_closing_cash_details(1695.02)
        self.assertTrue(res.get("successful"))

        close_res = session.with_user(self.branch_user).close_session_from_ui()
        self.assertTrue(close_res.get("successful"))
        self.assertEqual(session.state, "closed")
        self.assertTrue(session.move_id)
        # No shortage/profit statement line should be created on exact match
        diff_lines = session.statement_line_ids.filtered(
            lambda l: "Cash difference observed" in (l.payment_ref or "")
        )
        self.assertFalse(diff_lines)

    def test_02_branch_user_shortages_blocked_and_accounting_untouched(self):
        """Shortages of 0.01, 0.02, and 45.02 must block branch users with no accounting impact."""
        for counted in (1695.01, 1695.00, 1650.00):
            with self.subTest(counted=counted):
                _journal, cash_pm = self._new_cash_journal_pm()
                config = self._make_config("Branch Shortage %s" % counted, cash_pm)
                session = self._open_session(config, opening_cash=0.0)
                order = self._create_order(session, 1695.02, cash_pm)

                before_moves = self.env["account.move"].search_count([])
                before_stmt_lines = len(session.statement_line_ids)

                with self.assertRaises(UserError):
                    session.with_user(self.branch_user).post_closing_cash_details(counted)

                self.assertEqual(session.state, "opened")
                self.assertEqual(order.state, "paid")
                self.assertFalse(session.move_id)
                self.assertEqual(self.env["account.move"].search_count([]), before_moves)
                self.assertEqual(len(session.statement_line_ids), before_stmt_lines)

    def test_03_branch_user_corrected_after_rejection_allowed(self):
        """After a blocked attempt, correcting counted cash allows closing."""
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Branch Retry Cash", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1695.02, cash_pm)

        with self.assertRaises(UserError):
            session.with_user(self.branch_user).post_closing_cash_details(1650.00)

        self.assertEqual(session.state, "opened")
        res = session.with_user(self.branch_user).post_closing_cash_details(1695.02)
        self.assertTrue(res.get("successful"))
        close_res = session.with_user(self.branch_user).close_session_from_ui()
        self.assertTrue(close_res.get("successful"))
        self.assertEqual(session.state, "closed")

    def test_04_branch_user_excess_cash_blocks_closing(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Branch Excess Cash", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1695.02, cash_pm)

        with self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
            session.with_user(self.branch_user).post_closing_cash_details(1700.00)
        self.assertEqual(session.state, "opened")
        self.assertFalse(session.move_id)

    def test_05_branch_managers_are_covered_and_non_branch_admin_is_exempt(self):
        for user in (self.admin_user, self.pos_manager_user, self.branch_admin):
            with self.subTest(user=user.login):
                _journal, cash_pm = self._new_cash_journal_pm()
                config = self._make_config("Manager Close %s" % user.login, cash_pm)
                session = self._open_session(config, opening_cash=0.0)
                self._create_order(session, 1695.02, cash_pm)

                if user == self.admin_user:
                    self.assertTrue(session.with_user(user).post_closing_cash_details(1650.00)["successful"])
                    self.assertTrue(session.with_user(user).close_session_from_ui()["successful"])
                    self.assertEqual(session.state, "closed")
                else:
                    with self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
                        session.with_user(user).post_closing_cash_details(1650.00)
                    self.assertEqual(session.state, "opened")

    def test_06_rpc_and_backend_bypass_attempts_blocked(self):
        """Direct RPC and backend closing methods block branch user with shortage."""
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Bypass Test Shop", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1695.02, cash_pm)

        # close_session_from_ui without post_closing_cash_details (counted=0 < 1695.02)
        ui_res = session.with_user(self.branch_user).close_session_from_ui()
        self.assertFalse(ui_res.get("successful"))
        self.assertIn("Cash Balance Mismatch", ui_res.get("message", ""))
        self.assertEqual(session.state, "opened")

        # Backend closing methods
        for method_name in (
            "action_pos_session_closing_control",
            "action_pos_session_validate",
            "action_pos_session_close",
            "_validate_session",
        ):
            with self.subTest(method=method_name):
                with self.assertRaises(UserError):
                    getattr(session.with_user(self.branch_user), method_name)()
                self.assertNotEqual(session.state, "closed")
                self.assertFalse(session.move_id)
        with self.assertRaises(UserError):
            session.with_user(self.branch_user).update_closing_control_state_session("Blocked")

    def test_07_multiple_branches_and_newly_created_shop(self):
        """Restriction applies to multiple branches and newly created POS shops."""
        for idx in range(2):
            _journal, cash_pm = self._new_cash_journal_pm()
            config = self._make_config("New Branch Shop %s" % idx, cash_pm)
            session = self._open_session(config, opening_cash=0.0)
            self._create_order(session, 500.00, cash_pm)
            with self.assertRaises(UserError):
                session.with_user(self.branch_user).post_closing_cash_details(499.99)
            self.assertEqual(session.state, "opened")

    def test_08_restriction_status_rpc(self):
        """get_cash_shortage_restriction_status reflects user role accurately."""
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Status RPC Shop", cash_pm)
        session = self._open_session(config, opening_cash=0.0)

        self.assertTrue(
            session.with_user(self.branch_user).get_cash_shortage_restriction_status()["restricted"]
        )
        self.assertTrue(
            session.with_user(self.pos_manager_user).get_cash_shortage_restriction_status()["restricted"]
        )
        self.assertFalse(
            session.with_user(self.admin_user).get_cash_shortage_restriction_status()["restricted"]
        )

    def test_zero_sales_carried_forward_cash_and_retry(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Carry forward", cash_pm, show_denominations=True)
        previous = self._open_session(config, opening_cash=4600)
        self.assertTrue(previous.post_closing_cash_details(4600)["successful"])
        self.assertTrue(previous.close_session_from_ui()["successful"])
        session = self._open_session(config, opening_cash=4600).with_user(self.pos_manager_user)
        self.assertEqual(
            session._get_expected_cash_amount(), 4600,
            (session.cash_register_balance_start, session.statement_line_ids.mapped("amount"),
             session.sudo().statement_line_ids.mapped("amount")),
        )
        self.assertFalse(session.order_ids)
        self.assertFalse(session.sudo().statement_line_ids)
        self.assertEqual(session.get_closing_control_data()["default_cash_details"]["amount"], 4600)
        for counted in (0, 4500, 4700):
            with self.subTest(counted=counted), self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
                session.close_session_with_cash(counted, "Rejected")
            self.assertEqual(session.state, "opened")
            self.assertFalse(session.move_id or session.closing_notes)
        self.assertTrue(session.close_session_with_cash(4600, "Exact")["successful"])
        self.assertTrue(session.close_session_with_cash(4700, "Replay")["successful"])
        self.assertEqual(session.closing_notes, "Exact")
        self.assertEqual(session.cash_register_balance_end_real, 4600)
        self.assertFalse(session.sudo().statement_line_ids)

    def test_decimal_count_and_evidence_must_match(self):
        bdt = self.env.ref("base.BDT")
        self.assertEqual(bdt.compare_amounts(4672.50, 4672.51), -1)
        self.assertEqual(bdt.compare_amounts(4672.52, 4672.51), 1)
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Decimal evidence", cash_pm, show_denominations=True)
        session = self._open_session(config)
        self._create_order(session, 4672.51, cash_pm)
        session = session.with_user(self.branch_admin)
        values = {
            "poisha_amount": 0.50,
            "line_ids": [
                {"denomination": str(value), "note_qty": count}
                for value, count in ((1000, 4), (500, 1), (100, 1), (50, 1), (20, 1), (2, 1))
            ],
        }
        for counted in (4672.50, 4672.52):
            with self.subTest(counted=counted), self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
                session.close_session_with_cash(counted, "", denominations=values)
        with self.assertRaisesRegex(UserError, "denominations and Poisha"), self.cr.savepoint():
            session.close_session_with_cash(4672.51, "", denominations=values)
        self.assertFalse(session.get_cash_denomination_data()["id"])
        self.assertFalse(session.cash_register_balance_end_real)
        self.assertFalse(session.move_id)
        self.assertEqual(session.state, "opened")
        values["poisha_amount"] = 0.51
        self.assertTrue(session.close_session_with_cash(4672.51, "", denominations=values)["successful"])
        self.assertEqual(session.cash_register_balance_end_real, 4672.51)
        self.assertEqual(session.get_cash_denomination_data()["poisha_amount"], 0.51)

    def test_zero_cash_with_bank_sales_requires_no_denominations(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Zero cash with bank sales", cash_pm | self.bank_pm, show_denominations=True)
        session = self._open_session(config)
        self._create_order(session, 500, self.bank_pm)
        session = session.with_user(self.branch_user)
        self.assertTrue(session.close_session_with_cash(0, "Bank payments")["successful"])
        self.assertFalse(session.get_cash_denomination_data()["id"])
        self.assertEqual(session.state, "closed")

    def test_direct_orm_and_client_context_are_guarded(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Guarded close", cash_pm, show_denominations=True)
        session = self._open_session(config, opening_cash=4600).with_user(self.pos_manager_user)
        session = session.with_context(
            pos_shortage_checked_in_post_cash=True,
            _kio_closing_cash_operation="finalize",
            expected_cash=0,
        )
        self.assertEqual(session._get_expected_cash_amount(), 4600)
        self.assertFalse(session.cash_register_balance_end_real)
        self.assertTrue(session._has_branch_cash_closing())
        for vals in (
            {"state": "closed"}, {"state": "closing_control"},
            {"cash_register_balance_end_real": 4600},
            {"state": "closed", "cash_register_balance_end_real": 4600},
        ):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                session.write(vals)
        self.assertEqual(session._get_expected_cash_amount(), 4600, "after attempted session writes")
        with self.assertRaises(AccessError):
            session.config_id.with_context(bypass_payment_method_ids_forbidden_change=True).write(
                {"payment_method_ids": [(5, 0, 0)]}
            )
        self.assertEqual(session._get_expected_cash_amount(), 4600, "after attempted configuration write")
        with self.assertRaises(AccessError):
            session.env["pos.cash.denomination"].create({"pos_session_id": session.id})
        self.assertEqual(session._get_expected_cash_amount(), 4600, "after attempted denomination create")
        with self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
            session._check_cash_shortage_restriction()
        self.assertFalse(session.close_session_from_ui()["successful"])
        self.assertEqual(session.state, "opened")

    def test_zero_positive_and_negative_expected_keep_legacy_policy(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Legacy zero expected", cash_pm)
        session = self._open_session(config).with_user(self.branch_user)
        self.assertTrue(session.close_session_with_cash(0.01, "Legacy positive count")["successful"])
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Legacy negative expected", cash_pm)
        session = self._open_session(config)
        session.try_cash_in_out("out", 10, "Cash out", {"translatedType": "Cash Out"})
        session = session.with_user(self.branch_user)
        self.assertEqual(session._get_expected_cash_amount(), -10)
        with self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
            session.post_closing_cash_details(-10.01)
        self.assertTrue(session.close_session_with_cash(0, "Legacy closing")["successful"])

    def test_rechecks_theoretical_cash_after_new_payment(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Payment after initial count", cash_pm)
        session = self._open_session(config, opening_cash=4600)
        branch_session = session.with_user(self.branch_user)
        self.assertTrue(branch_session.post_closing_cash_details(4600)["successful"])
        self._create_order(session, 0.01, cash_pm)
        with self.assertRaisesRegex(UserError, "Cash Balance Mismatch"):
            branch_session.update_closing_control_state_session("Old count")
        self.assertFalse(branch_session.close_session_from_ui()["successful"])
        self.assertEqual(session.state, "opened")
        self.assertTrue(branch_session.close_session_with_cash(4600.01, "New count")["successful"])

    def test_recovery_session_can_post_without_a_drawer_count(self):
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Recovery with denominations", cash_pm, show_denominations=True)
        previous = self._open_session(config)
        previous.post_closing_cash_details(0)
        self.assertTrue(previous.close_session_from_ui()["successful"])
        rescue = self.env["pos.order"].with_user(self.branch_user)._get_valid_session({
            "pos_session_id": previous.id, "name": "Delayed payment", "amount_total": 25,
        })
        self._create_order(rescue, 25, cash_pm)
        self.assertTrue(rescue.rescue)
        self.assertTrue(rescue.action_pos_session_closing_control())
        self.assertEqual(rescue.state, "closed")
        self.assertEqual(rescue.cash_register_balance_end_real, 25)

    def test_payment_method_correction_rechecks_cash(self):
        correction_group = self.env.ref(
            "kio_pos_payment_method_correction.group_update_pos_payment_method",
            raise_if_not_found=False,
        )
        if not correction_group:
            self.skipTest("Payment Method Correction addon is not installed")
        self.env.user.groups_id |= correction_group
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Cash moved to bank", cash_pm | self.bank_pm, show_denominations=True)
        session = self._open_session(config)
        order = self._create_order(session, 25, cash_pm)
        branch_session = session.with_user(self.pos_manager_user)
        self.assertEqual(branch_session.get_closing_control_data()["default_cash_details"]["amount"], 25)
        self.assertTrue(order.payment_ids.apply_payment_method_correction(self.bank_pm, "Paid by card"))
        self.assertEqual(branch_session.get_closing_control_data()["default_cash_details"]["amount"], 0)
        self.assertTrue(branch_session.close_session_with_cash(0, "Bank payment")["successful"])
        self.assertFalse(branch_session.get_cash_denomination_data()["id"])
