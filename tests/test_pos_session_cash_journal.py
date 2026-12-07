# -*- coding: utf-8 -*-
"""Tests for the stale ``pos.session.cash_journal_id`` permanent fix.

Covers the reported production scenario ("There is no cash register in
this session" on an open session whose stored cash journal is missing
although the POS configuration has a valid cash payment method), the
dependency extension of ``_compute_cash_journal``, the safe recovery
mechanism and migration, denomination/Poisha closing behaviour, and
exchange/refund regressions.

All fixtures are created from scratch; nothing references production
record IDs.  The "stale journal" state of legacy sessions is reproduced
through the ORM (writing the stored computed field to False), exactly
the state a session created before its cash payment method was linked
ends up in.
"""

from random import randint

from odoo import api, fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPosSessionCashJournal(TransactionCase):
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
    def _get_payment_method(cls, name, journal):
        method = cls.env["pos.payment.method"].search([("name", "=", name)], limit=1)
        if not method:
            method = cls.env["pos.payment.method"].create(
                {"name": name, "journal_id": journal.id}
            )
        return method

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        # The module's message_post override requires a valid company
        # email when a session closes; give the test company one.
        cls.company.email = "pos-test@example.com"

        cls.income_account = cls._get_account("TINC01", "Test Income", "income")
        cls.profit_account = cls._get_account("TPRO01", "Test Cash Profit", "income")
        cls.loss_account = cls._get_account("TLOS01", "Test Cash Loss", "expense")

        cls.bank_journal = cls._get_journal("TBK01", "Test Bank Journal", "bank")
        cls.sale_journal = cls._get_journal("TPOS01", "Test POS Sales", "sale")
        cls.bank_pm = cls._get_payment_method("Test Bank PM", cls.bank_journal)
        # NOTE: Odoo forbids reusing a cash payment method in more than
        # one POS configuration (and a cash journal on more than one
        # payment method), so every test builds its own cash journal +
        # payment method through _new_cash_journal_pm() below.

        cls.product = cls.env["product.product"].create(
            {
                "name": "Cash Journal Test Product",
                "type": "service",
                "available_in_pos": True,
                "list_price": 100.0,
                "taxes_id": [(5, 0, 0)],
            }
        )
        cls.product.property_account_income_id = cls.income_account
        cls.product_b = cls.env["product.product"].create(
            {
                "name": "Exchange Replacement Product",
                "type": "service",
                "available_in_pos": True,
                "list_price": 100.0,
                "taxes_id": [(5, 0, 0)],
            }
        )
        cls.product_b.property_account_income_id = cls.income_account

        cls.branch_group = cls.env.ref("kio_branch_inventory.group_branch_inventory_user")
        cls.pos_user_group = cls.env.ref("point_of_sale.group_pos_user")

    @classmethod
    def _new_cash_journal_pm(cls):
        """Create a fresh (cash journal, cash payment method) pair."""
        cls._cash_seq = getattr(cls, "_cash_seq", 0) + 1
        journal = cls.env["account.journal"].create(
            {
                "name": "Test Cash Journal %s" % cls._cash_seq,
                "code": "TC%03d" % cls._cash_seq,
                "type": "cash",
                "loss_account_id": cls.loss_account.id,
                "profit_account_id": cls.profit_account.id,
            }
        )
        payment_method = cls.env["pos.payment.method"].create(
            {"name": "Test Cash PM %s" % cls._cash_seq, "journal_id": journal.id}
        )
        return journal, payment_method

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _make_config(self, name, payment_methods, show_denominations=False):
        config = self.env["pos.config"].create(
            {
                "name": name,
                "journal_id": self.sale_journal.id,
                "payment_method_ids": [(6, 0, payment_methods.ids)],
                "show_cash_denominations": show_denominations,
            }
        )
        return config

    def _open_session(self, config, opening_cash=0.0):
        config.open_ui()
        session = config.current_session_id
        self.assertTrue(session, "POS session was not opened")
        if session.state == "opening_control":
            session.set_cashbox_pos(opening_cash, None)
        return session

    def _create_order(self, session, amount, payment_method, product=None, qty=1):
        product = product or self.product
        unit_price = amount / qty if qty else amount
        uid = "test-%s-%s" % (session.id, randint(1, 10 ** 9))
        line = (
            0,
            0,
            {
                "id": randint(1, 10 ** 9),
                "pack_lot_ids": [],
                "price_unit": unit_price,
                "product_id": product.id,
                "price_subtotal": amount,
                "price_subtotal_incl": amount,
                "qty": qty,
                "tax_ids": [(6, 0, [])],
            },
        )
        payments = (
            [(0, 0, {
                "amount": amount,
                "name": fields.Datetime.to_string(fields.Datetime.now()),
                "payment_method_id": payment_method.id,
            })]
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

    def _create_denomination(self, session, lines, poisha_amount=0.0):
        """Create a denomination record; *lines* is [(value, qty), ...]."""
        notes_amount = sum(value * qty for value, qty in lines)
        # Seed evidence through the existing non-branch accounting access.
        return self.env["pos.cash.denomination"].with_user(self.env.ref("base.user_admin")).sudo().create(
            {
                "pos_session_id": session.id,
                "pos_config_id": session.config_id.id,
                "user_id": self.env.user.id,
                "closing_date": fields.Datetime.now(),
                "total_notes": sum(qty for _value, qty in lines),
                "total_amount": notes_amount + poisha_amount,
                "poisha_amount": poisha_amount,
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "denomination": str(value),
                            "note_qty": qty,
                            "amount": float(value * qty),
                        },
                    )
                    for value, qty in lines
                ],
            }
        )

    def _make_journal_stale(self, session):
        """Reproduce a legacy session whose stored journal is missing."""
        session.write({"cash_journal_id": False})
        session.flush_recordset(["cash_journal_id"])
        session.invalidate_recordset(["cash_journal_id"])
        self.assertFalse(session.cash_journal_id)

    def _close_session(self, session, counted_cash=None):
        if counted_cash is None:
            counted_cash = session.cash_register_balance_end
        result = session.post_closing_cash_details(counted_cash)
        self.assertTrue(
            result.get("successful", True),
            "post_closing_cash_details failed: %s" % (result,),
        )
        session.close_session_from_ui()
        session.invalidate_recordset(["state", "cash_register_balance_end_real"])
        return session

    def _set_branch_group(self, member):
        if member:
            self.env.user.groups_id |= self.branch_group
        else:
            self.env.user.groups_id = self.env.user.groups_id - self.branch_group
        self.env.user.invalidate_recordset(["groups_id"])

    # ------------------------------------------------------------------
    # 1. New session with a valid cash payment method
    # ------------------------------------------------------------------
    def test_new_session_with_cash_payment_method(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("New Session POS", cash_pm | self.bank_pm)
        self.assertTrue(config.cash_control)
        session = self._open_session(config)
        self.assertEqual(session.cash_journal_id, cash_journal)
        self.assertTrue(session.cash_control)

    # ------------------------------------------------------------------
    # 2 + 3. Existing open session with missing/stale journal: safe
    # recomputation through the ORM compute, persisted.
    # ------------------------------------------------------------------
    def test_missing_journal_open_session_safe_recomputation(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Stale Journal POS", cash_pm)
        session = self._open_session(config)
        order = self._create_order(session, 100.0, cash_pm)
        self._make_journal_stale(session)

        success, reason = session._recover_cash_journal()
        self.assertTrue(success, reason)
        self.assertEqual(reason, "recovered")
        self.assertEqual(session.cash_journal_id, cash_journal)
        # The recomputed value was flushed, not only cached.
        session.invalidate_recordset(["cash_journal_id"])
        self.assertEqual(session.cash_journal_id, cash_journal)
        self.assertEqual(len(order.payment_ids), 1)

    def test_recovery_without_any_payment_yet(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Stale No Payment POS", cash_pm)
        session = self._open_session(config)
        self._make_journal_stale(session)
        success, reason = session._recover_cash_journal()
        self.assertTrue(success, reason)
        self.assertEqual(session.cash_journal_id, cash_journal)

    # ------------------------------------------------------------------
    # 4. Session closing after successful journal recovery
    # ------------------------------------------------------------------
    def test_closing_after_journal_recovery(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Recover Close POS", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        order = self._create_order(session, 250.0, cash_pm)
        self._make_journal_stale(session)

        session = self._close_session(session, counted_cash=250.0)
        self.assertEqual(session.state, "closed")
        self.assertEqual(session.cash_journal_id, cash_journal)
        self.assertEqual(session.cash_register_balance_end_real, 250.0)
        self.assertTrue(session.move_id)
        self.assertEqual(session.move_id.state, "posted")
        self.assertEqual(order.state, "done")

    # ------------------------------------------------------------------
    # 5. Configuration without a cash payment method: standard Odoo
    # behaviour preserved (no cash register, but closing still works
    # through the non-cash-control path).
    # ------------------------------------------------------------------
    def test_no_cash_method_standard_behaviour(self):
        config = self._make_config("No Cash POS", self.bank_pm)
        self.assertFalse(config.cash_control)
        session = self._open_session(config)
        self.assertFalse(session.cash_journal_id)
        self._create_order(session, 100.0, self.bank_pm)

        with self.assertRaises(UserError) as ctx:
            session.post_closing_cash_details(0.0)
        self.assertIn("no cash register", str(ctx.exception).lower())

        session.close_session_from_ui()
        self.assertEqual(session.state, "closed")
        self.assertTrue(session.move_id)
        self.assertEqual(session.move_id.state, "posted")
        self.assertFalse(session.cash_journal_id)

    # ------------------------------------------------------------------
    # 6 + 8. Invalid cash journal configuration / company mismatch
    # ------------------------------------------------------------------
    def test_invalid_journal_type_and_company_mismatch(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Invalid Journal POS", cash_pm)
        session = self._open_session(config)

        # A bank journal can never be a cash register.
        self.assertEqual(
            session._validate_cash_journal_record(self.bank_journal),
            "journal_type_not_cash",
        )

        other_company = self.env["res.company"].sudo().create(
            {"name": "Other Test Company"}
        )
        other_journal = self.env["account.journal"].sudo().create(
            {
                "name": "Other Company Cash",
                "type": "cash",
                "code": "OTHR01",
                "company_id": other_company.id,
            }
        )
        other_loss = self.env["account.account"].sudo().create(
            {
                "name": "Other Company Loss",
                "code": "OTLO01",
                "account_type": "expense",
                "company_id": other_company.id,
            }
        )
        other_profit = self.env["account.account"].sudo().create(
            {
                "name": "Other Company Profit",
                "code": "OTPR01",
                "account_type": "income",
                "company_id": other_company.id,
            }
        )
        other_journal.sudo().write(
            {"loss_account_id": other_loss.id, "profit_account_id": other_profit.id}
        )
        self.assertEqual(
            session._validate_cash_journal_record(other_journal),
            "company_mismatch",
        )

        # A cash payment method pointing at another company's journal must
        # be refused at closing time with a clear configuration error.
        bad_pm = self.env["pos.payment.method"].sudo().create(
            {"name": "Wrong Company Cash PM", "journal_id": other_journal.id}
        )
        bad_config = self._make_config("Wrong Company POS", bad_pm)
        bad_session = self._open_session(bad_config)
        self._create_order(bad_session, 50.0, bad_pm)
        self._make_journal_stale(bad_session)
        with self.assertRaises(UserError) as ctx:
            bad_session.post_closing_cash_details(50.0)
        self.assertIn("different company", str(ctx.exception))
        self.assertEqual(bad_session.state, "opened")

    # ------------------------------------------------------------------
    # 7. Multiple cash payment methods: recovery is ambiguous, refused
    # ------------------------------------------------------------------
    def test_multiple_cash_payment_methods_recovery_refused(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        cash_journal2, cash_pm2 = self._new_cash_journal_pm()
        config = self._make_config(
            "Multi Cash POS", cash_pm | cash_pm2
        )
        session = self._open_session(config)
        # Core compute still picks the first cash method's journal...
        self.assertIn(session.cash_journal_id, cash_journal | cash_journal2)
        self._create_order(session, 100.0, cash_pm)
        self._make_journal_stale(session)
        # ...but automated recovery refuses to guess.
        success, reason = session._recover_cash_journal()
        self.assertFalse(success)
        self.assertEqual(reason, "multiple_cash_payment_methods")
        with self.assertRaises(UserError) as ctx:
            session.post_closing_cash_details(100.0)
        self.assertIn("ambiguous", str(ctx.exception))
        self.assertEqual(session.state, "opened")

    # ------------------------------------------------------------------
    # 9. Existing payments in a different journal block recovery and
    # block silent reassignment by the compute.
    # ------------------------------------------------------------------
    def test_existing_payments_different_journal(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        cash_journal2, cash_pm2 = self._new_cash_journal_pm()
        config = self._make_config("Mismatch POS", cash_pm | cash_pm2)
        session = self._open_session(config)
        # Payment recorded with cash_pm2 (journal 2) while it was still
        # configured; afterwards cash_pm2 is unlinked from the config, so
        # the register candidate becomes journal 1 while the existing
        # payment belongs to journal 2 (the legacy mismatch state).
        self._create_order(session, 100.0, cash_pm2)
        config.with_context(
            bypass_payment_method_ids_forbidden_change=True
        ).write({"payment_method_ids": [(6, 0, [cash_pm.id])]})
        session.flush_recordset(["cash_journal_id"])
        self._make_journal_stale(session)

        success, reason = session._recover_cash_journal()
        self.assertFalse(success)
        self.assertEqual(reason, "payment_journal_mismatch")
        self.assertFalse(session.cash_journal_id)

        # Compute guard: with payments in journal 1, switching the config
        # to journal 2 must not silently reassign the register.
        cash_journal3, cash_pm3 = self._new_cash_journal_pm()
        config2 = self._make_config("Mismatch POS 2", cash_pm3)
        session2 = self._open_session(config2)
        self._create_order(session2, 100.0, cash_pm3)
        self.assertEqual(session2.cash_journal_id, cash_journal3)
        config2.with_context(
            bypass_payment_method_ids_forbidden_change=True
        ).write({"payment_method_ids": [(6, 0, [cash_pm2.id])]})
        session2.flush_recordset(["cash_journal_id"])
        session2.invalidate_recordset(["cash_journal_id"])
        self.assertEqual(session2.cash_journal_id, cash_journal3)

    # ------------------------------------------------------------------
    # 10. Payment method changes & computed-field dependency behaviour
    # (core restrictions preserved)
    # ------------------------------------------------------------------
    def test_payment_method_change_dependencies_and_restrictions(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        cash_journal2, cash_pm2 = self._new_cash_journal_pm()
        config = self._make_config("Dependency POS", self.bank_pm)
        session = self._open_session(config)
        self.assertFalse(session.cash_journal_id)

        # Linking a cash method afterwards now recomputes the journal of
        # the already-open session (expanded @api.depends paths).
        config.with_context(
            bypass_payment_method_ids_forbidden_change=True
        ).write({"payment_method_ids": [(6, 0, [self.bank_pm.id, cash_pm.id])]})
        session.flush_recordset(["cash_journal_id"])
        session.invalidate_recordset(["cash_journal_id"])
        self.assertEqual(session.cash_journal_id, cash_journal)

        # Core still forbids editing the payment method itself (e.g. its
        # journal) while a session using it is open.
        with self.assertRaises(UserError):
            cash_pm.write({"journal_id": cash_journal2.id})
        self.assertEqual(cash_pm.journal_id, cash_journal)

        # Core still forbids changing the config's payment methods while
        # a session is open (no bypass context here).
        with self.assertRaises(UserError):
            config.write({"payment_method_ids": [(6, 0, [self.bank_pm.id])]})

    # ------------------------------------------------------------------
    # 8 (scenario) + 11. Cash denomination with Poisha, zero difference
    # ------------------------------------------------------------------
    def test_scenario_3692_54_poisha_zero_difference(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        self._set_branch_group(True)
        config = self._make_config(
            "Scenario POS", cash_pm | self.bank_pm, show_denominations=True
        )
        session = self._open_session(config, opening_cash=0.0)
        first = self._create_order(session, 2995.0, cash_pm)
        second = self._create_order(session, 697.54, cash_pm)
        self._make_journal_stale(session)

        denomination = self._create_denomination(
            session,
            [(1000, 3), (500, 1), (100, 1), (50, 1), (20, 2), (2, 1)],
            poisha_amount=0.54,
        )
        self.assertEqual(denomination.total_amount, 3692.54)
        self.assertEqual(denomination.poisha_amount, 0.54)
        self.assertEqual(denomination.total_notes, 9)
        self.assertTrue(session._has_valid_cash_denomination())
        payments_before = session.order_ids.mapped("payment_ids")
        self.assertEqual(sum(payments_before.mapped("amount")), 3692.54)

        session = self._close_session(session, counted_cash=3692.54)
        self.assertEqual(session.state, "closed")
        self.assertEqual(session.cash_journal_id, cash_journal)
        self.assertEqual(session.cash_register_difference, 0.0)
        self.assertEqual(session.cash_register_balance_end_real, 3692.54)
        self.assertEqual(first.state, "done")
        self.assertEqual(second.state, "done")
        self.assertTrue(session.move_id)
        self.assertEqual(session.move_id.state, "posted")
        self.assertAlmostEqual(
            sum(session.move_id.line_ids.mapped("balance")), 0.0, places=2
        )
        # No incorrect loss/gain entry anywhere in the closing moves.
        closing_lines = session.move_id.line_ids | session.statement_line_ids.mapped(
            "move_id.line_ids"
        )
        self.assertFalse(
            closing_lines.filtered(
                lambda line: line.account_id in (self.loss_account | self.profit_account)
            )
        )
        # No order/payment lost or duplicated.
        self.assertEqual(session.order_ids.mapped("payment_ids"), payments_before)

    # ------------------------------------------------------------------
    # 12. Denomination exceeding the cash amount is refused
    # ------------------------------------------------------------------
    def test_denomination_exceeding_cash_amount_refused(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        self._set_branch_group(True)
        config = self._make_config(
            "Exceed POS", cash_pm, show_denominations=True
        )
        session = self._open_session(config, opening_cash=0.0)
        order = self._create_order(session, 1000.0, cash_pm)

        # Model constraint refuses to even save a larger denomination.
        with self.assertRaises(ValidationError):
            self._create_denomination(session, [(1000, 1)], poisha_amount=0.01)

        # And if the cash amount later drops below the saved denomination
        # (e.g. a cash refund payment), closing is refused server-side.
        self._create_denomination(session, [(1000, 1)], poisha_amount=0.0)
        order.payment_ids.unlink()
        with self.assertRaises(UserError) as ctx:
            session._check_cash_denomination_requirement()
        self.assertIn("cannot exceed", str(ctx.exception))
        with self.assertRaisesRegex(UserError, "cannot exceed"):
            session.post_closing_cash_details(1000.0)
        self.assertEqual(session.state, "opened")

    # ------------------------------------------------------------------
    # 13 + 14. Zero-difference closing and standard profit/loss posting
    # ------------------------------------------------------------------
    def test_cash_loss_and_profit_accounting(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Loss Profit POS", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 1000.0, cash_pm)
        session = self._close_session(session, counted_cash=900.0)
        loss_move_lines = session.statement_line_ids.mapped(
            "move_id.line_ids"
        ).filtered(lambda line: line.account_id == self.loss_account)
        self.assertTrue(loss_move_lines, "Loss accounting line was not posted")
        self.assertEqual(sum(loss_move_lines.mapped("balance")), 100.0)

        # Next session opens on the counted 900.00 carried forward.
        session2 = self._open_session(config, opening_cash=900.0)
        self._create_order(session2, 1000.0, cash_pm)
        session2 = self._close_session(session2, counted_cash=2000.0)
        profit_move_lines = session2.statement_line_ids.mapped(
            "move_id.line_ids"
        ).filtered(lambda line: line.account_id == self.profit_account)
        self.assertTrue(profit_move_lines, "Profit accounting line was not posted")
        self.assertEqual(sum(profit_move_lines.mapped("balance")), -100.0)

    # ------------------------------------------------------------------
    # 15. Closed sessions are never modified by later config changes
    # or by the recovery batch.
    # ------------------------------------------------------------------
    def test_closed_sessions_unchanged(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        cash_journal2, cash_pm2 = self._new_cash_journal_pm()
        config = self._make_config("Closed History POS", cash_pm)
        session = self._open_session(config, opening_cash=0.0)
        self._create_order(session, 100.0, cash_pm)
        session = self._close_session(session, counted_cash=100.0)
        self.assertEqual(session.cash_journal_id, cash_journal)

        config.with_context(
            bypass_payment_method_ids_forbidden_change=True
        ).write({"payment_method_ids": [(6, 0, [cash_pm2.id])]})
        session.flush_recordset(["cash_journal_id"])
        session.invalidate_recordset(["cash_journal_id"])
        self.assertEqual(session.cash_journal_id, cash_journal)

        report = self.env["pos.session"]._recover_missing_cash_journals()
        self.assertNotIn(session.id, report["recovered"])
        self.assertNotIn(session.id, [item[0] for item in report["skipped"]])
        self.assertEqual(session.cash_journal_id, cash_journal)

    # ------------------------------------------------------------------
    # 16. Recovery/migration is idempotent when run repeatedly
    # ------------------------------------------------------------------
    def test_recovery_idempotent_multiple_runs(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config("Idempotent POS", cash_pm)
        session = self._open_session(config)
        self._create_order(session, 100.0, cash_pm)
        self._make_journal_stale(session)

        first = self.env["pos.session"]._recover_missing_cash_journals()
        self.assertIn(session.id, first["recovered"])
        self.assertEqual(session.cash_journal_id, cash_journal)

        second = self.env["pos.session"]._recover_missing_cash_journals()
        self.assertNotIn(session.id, second["recovered"])
        self.assertNotIn(session.id, [item[0] for item in second["skipped"]])
        self.assertEqual(session.cash_journal_id, cash_journal)

        success, reason = session._recover_cash_journal()
        self.assertTrue(success)
        self.assertEqual(reason, "already_valid")
        self.assertEqual(session.cash_journal_id, cash_journal)

    # ------------------------------------------------------------------
    # 17. Product exchange and standard refund regressions
    # ------------------------------------------------------------------
    def test_product_exchange_and_refund_regressions(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config(
            "Exchange Regression POS", cash_pm | self.bank_pm
        )
        # --- source paid order -------------------------------------
        session1 = self._open_session(config, opening_cash=0.0)
        source_order = self._create_order(
            session1, 100.0, cash_pm, product=self.product
        )
        source_line = source_order.lines[0]
        session1 = self._close_session(session1, counted_cash=100.0)

        # --- exchange order (same product, net zero) ----------------
        session2 = self._open_session(config, opening_cash=100.0)
        uid = "exchange-%s" % randint(1, 10 ** 9)
        exchange_data = {
            "is_exchange_order": True,
            "exchange_type": "same_product",
            "source_order_id": source_order.id,
            "source_order_line_id": source_line.id,
            "old_lines": [
                {
                    "original_order_line_id": source_line.id,
                    "old_product_id": self.product.id,
                    "old_qty": 1.0,
                    "old_unit_price": 100.0,
                    "old_total": 100.0,
                }
            ],
            "replacement_lines": [
                {
                    "replacement_product_id": self.product.id,
                    "replacement_qty": 1.0,
                    "replacement_unit_price": 100.0,
                    "replacement_total": 100.0,
                }
            ],
            "lines": [
                {
                    "original_order_line_id": source_line.id,
                    "old_product_id": self.product.id,
                    "old_qty": 1.0,
                    "old_unit_price": 100.0,
                    "old_total": 100.0,
                    "replacement_product_id": self.product.id,
                    "replacement_qty": 1.0,
                    "replacement_unit_price": 100.0,
                    "replacement_total": 100.0,
                    "difference_amount": 0.0,
                }
            ],
        }
        data = {
            "data": {
                "amount_paid": 0.0,
                "amount_return": 0.0,
                "amount_tax": 0.0,
                "amount_total": 0.0,
                "date_order": fields.Datetime.to_string(fields.Datetime.now()),
                "fiscal_position_id": False,
                "pricelist_id": config.pricelist_id.id,
                "lines": [
                    (0, 0, {
                        "id": randint(1, 10 ** 9),
                        "pack_lot_ids": [],
                        "price_unit": 100.0,
                        "product_id": self.product.id,
                        "price_subtotal": -100.0,
                        "price_subtotal_incl": -100.0,
                        "qty": -1.0,
                        "tax_ids": [(6, 0, [])],
                    }),
                    (0, 0, {
                        "id": randint(1, 10 ** 9),
                        "pack_lot_ids": [],
                        "price_unit": 100.0,
                        "product_id": self.product.id,
                        "price_subtotal": 100.0,
                        "price_subtotal_incl": 100.0,
                        "qty": 1.0,
                        "tax_ids": [(6, 0, [])],
                    }),
                ],
                "name": uid,
                "partner_id": False,
                "pos_session_id": session2.id,
                "sequence_number": 1,
                "statement_ids": [],
                "uid": uid,
                "user_id": self.env.user.id,
                "to_invoice": False,
                "exchange_data": exchange_data,
            },
            "id": uid,
            "to_invoice": False,
        }
        exchange_order_id = self.env["pos.order"].create_from_ui([data])[0]["id"]
        exchange_order = self.env["pos.order"].browse(exchange_order_id)
        self.assertTrue(exchange_order.is_exchange_order)
        record = self.env["pos.exchange.record"].search(
            [("exchange_order_id", "=", exchange_order.id)], limit=1
        )
        self.assertTrue(record, "Exchange record was not created")
        self.assertEqual(record.old_total, 100.0)
        self.assertEqual(record.replacement_total, 100.0)
        self.assertEqual(record.customer_payable, 0.0)
        session2 = self._close_session(session2)

        # --- standard core refund -----------------------------------
        session3 = self._open_session(config)
        refund_uid = "refund-%s" % randint(1, 10 ** 9)
        refund_data = {
            "data": {
                "amount_paid": -100.0,
                "amount_return": 0.0,
                "amount_tax": 0.0,
                "amount_total": -100.0,
                "date_order": fields.Datetime.to_string(fields.Datetime.now()),
                "fiscal_position_id": False,
                "pricelist_id": config.pricelist_id.id,
                "lines": [
                    (0, 0, {
                        "id": randint(1, 10 ** 9),
                        "pack_lot_ids": [],
                        "price_unit": 100.0,
                        "product_id": self.product.id,
                        "price_subtotal": -100.0,
                        "price_subtotal_incl": -100.0,
                        "qty": -1.0,
                        "tax_ids": [(6, 0, [])],
                        "refunded_orderline_id": source_line.id,
                    })
                ],
                "name": refund_uid,
                "partner_id": False,
                "pos_session_id": session3.id,
                "sequence_number": len(session3.order_ids) + 1,
                "statement_ids": [
                    (0, 0, {
                        "amount": -100.0,
                        "name": fields.Datetime.to_string(fields.Datetime.now()),
                        "payment_method_id": cash_pm.id,
                    })
                ],
                "uid": refund_uid,
                "user_id": self.env.user.id,
                "to_invoice": False,
            },
            "id": refund_uid,
            "to_invoice": False,
        }
        refund_order_id = self.env["pos.order"].create_from_ui([refund_data])[0]["id"]
        refund_line = self.env["pos.order"].browse(refund_order_id).lines[0]
        self.assertEqual(refund_line.refunded_orderline_id, source_line)
        session3 = self._close_session(session3)

    # ------------------------------------------------------------------
    # 18. Branch isolation & denomination requirement gating
    # ------------------------------------------------------------------
    def test_branch_isolation_and_requirement_gating(self):
        cash_journal, cash_pm = self._new_cash_journal_pm()
        config = self._make_config(
            "Branch POS", cash_pm, show_denominations=True
        )
        session = self._open_session(config)
        self._create_order(session, 100.0, cash_pm)
        denomination = self._create_denomination(session, [(100, 1)])

        # Without the branch-inventory group the denomination is not
        # required (unchanged existing behaviour).
        self._set_branch_group(False)
        self.assertFalse(
            session._get_cash_denomination_requirement()["required"]
        )
        self._set_branch_group(True)
        self.assertTrue(
            session._get_cash_denomination_requirement()["required"]
        )

        # A branch user assigned to no warehouse/location fails closed:
        # branch record rules hide denominations of other branches.
        branch_user = self.env["res.users"].create(
            {
                "name": "Branchless User",
                "login": "branchless-%s@test.invalid" % randint(1, 10 ** 9),
                "groups_id": [
                    (6, 0, [self.pos_user_group.id, self.branch_group.id])
                ],
            }
        )
        other_env = api.Environment(self.env.cr, branch_user.id, {})
        visible = other_env["pos.cash.denomination"].search(
            [("id", "=", denomination.id)]
        )
        self.assertFalse(visible, "Branchless user must not see denominations")
