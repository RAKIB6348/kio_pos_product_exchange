# -*- coding: utf-8 -*-
"""Automated tests for POS cash shortage restriction for branch users."""

from random import randint

from odoo import fields
from odoo.exceptions import UserError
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

    def test_04_branch_user_excess_cash_preserves_existing_behavior(self):
        """Excess cash (> expected) preserves existing behavior."""
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Branch Excess Cash", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1695.02, cash_pm)

        res = session.with_user(self.branch_user).post_closing_cash_details(1700.00)
        self.assertTrue(res.get("successful"))
        close_res = session.with_user(self.branch_user).close_session_from_ui()
        self.assertTrue(close_res.get("successful"))
        self.assertEqual(session.state, "closed")

    def test_05_admin_and_pos_manager_preserved_with_shortage(self):
        """Admin and POS Manager can still close with cash shortage."""
        for user in (self.admin_user, self.pos_manager_user):
            with self.subTest(user=user.login):
                _journal, cash_pm = self._new_cash_journal_pm()
                config = self._make_config("Manager Close %s" % user.login, cash_pm)
                session = self._open_session(config, opening_cash=0.0)
                self._create_order(session, 1695.02, cash_pm)

                res = session.with_user(user).post_closing_cash_details(1650.00)
                self.assertTrue(res.get("successful"))
                close_res = session.with_user(user).close_session_from_ui()
                self.assertTrue(close_res.get("successful"))
                self.assertEqual(session.state, "closed")

    def test_06_rpc_and_backend_bypass_attempts_blocked(self):
        """Direct RPC and backend closing methods block branch user with shortage."""
        _journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Bypass Test Shop", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1695.02, cash_pm)

        # close_session_from_ui without post_closing_cash_details (counted=0 < 1695.02)
        ui_res = session.with_user(self.branch_user).close_session_from_ui()
        self.assertFalse(ui_res.get("successful"))
        self.assertIn("Insufficient Cash Amount", ui_res.get("message", ""))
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
        self.assertFalse(
            session.with_user(self.pos_manager_user).get_cash_shortage_restriction_status()["restricted"]
        )
        self.assertFalse(
            session.with_user(self.admin_user).get_cash_shortage_restriction_status()["restricted"]
        )
