
import logging
from decimal import Decimal, InvalidOperation
from email.utils import parseaddr
from math import isfinite

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.tools.misc import format_amount


_logger = logging.getLogger(__name__)

BRANCH_INVENTORY_USER_GROUP = "kio_branch_inventory.group_branch_inventory_user"
_OPENING_CASH_CONTEXT_KEY = "_kio_opening_cash_operation"
_INITIALIZE_OPENING_CASH = object()
_CONFIRM_OPENING_CASH = object()
_CREATE_RESCUE_SESSION = object()
_CLOSING_CASH_CONTEXT_KEY = "_kio_closing_cash_operation"
_RECORD_CLOSING_COUNT = object()
_FINALIZE_CLOSING = object()
_SAVE_CLOSING_DENOMINATIONS = object()
_STORED_CLOSING_COUNT = object()
CASH_DENOMINATION_REQUIRED_MESSAGE = _(
    "Please enter cash denomination details before closing the POS session."
)

# Human readable explanations for every reason a cash journal recovery can be
# refused.  The keys are stable machine codes returned by the helpers below;
# they are also used in log/report output, so they must never be reused for a
# different meaning.
CASH_JOURNAL_RECOVERY_REASONS = {
    "already_valid": _("the session already has a valid cash journal"),
    "recovered": _("the cash journal was recomputed from the POS configuration"),
    "no_cash_control": _(
        "the POS configuration does not require cash control"
    ),
    "no_cash_payment_method": _(
        "no cash payment method is configured on this Point of Sale"
    ),
    "multiple_cash_payment_methods": _(
        "multiple cash payment methods are configured on this Point of Sale, "
        "so the cash register journal is ambiguous"
    ),
    "cash_journal_not_configured": _(
        "the cash payment method has no journal configured"
    ),
    "journal_type_not_cash": _(
        "the configured journal is not a cash journal"
    ),
    "company_mismatch": _(
        "the cash journal belongs to a different company than this POS session"
    ),
    "payment_journal_mismatch": _(
        "existing cash payments of this session were recorded in a different "
        "cash journal"
    ),
    "multiple_payment_journals": _(
        "existing cash payments of this session span multiple cash journals"
    ),
    "recompute_mismatch": _(
        "the cash journal could not be recomputed safely from the POS "
        "configuration"
    ),
}


class PosSession(models.Model):
    _inherit = "pos.session"

    def _is_opening_cash_restricted(self):
        return self.env.user.has_group(BRANCH_INVENTORY_USER_GROUP)

    def _get_pos_ui_pos_session(self, params):
        data = super()._get_pos_ui_pos_session(params)
        data["opening_cash_restricted"] = self._is_opening_cash_restricted()
        return data

    @api.model_create_multi
    def create(self, vals_list):
        if (
            not self._is_opening_cash_restricted()
            or self.env.context.get(_OPENING_CASH_CONTEXT_KEY) is _CREATE_RESCUE_SESSION
        ):
            return super().create(vals_list)

        clean_vals = []
        for vals in vals_list:
            config_id = vals.get("config_id") or self.env.context.get("default_config_id")
            if config_id:
                config = self.env["pos.config"].sudo(False).browse(config_id)
                config.check_access_rights("read")
                config.check_access_rule("read")
            if (
                {"cash_register_balance_start", "cash_register_balance_end_real"} & vals.keys()
                or vals.get("rescue")
                or vals.get("state", "opening_control") != "opening_control"
                or vals.get("user_id", self.env.uid) != self.env.uid
            ):
                raise AccessError(_("Opening cash is set by the point of sale."))
            clean_vals.append({
                **vals,
                "state": "opening_control",
                "rescue": False,
                "user_id": self.env.uid,
            })

        # Core's elevated create calls action_pos_session_open to seed the
        # previous closing balance. Keep that calculation and ignore RPC defaults
        # that could supply cash or bypass the normal session creation rules.
        context = dict(self.env.context)
        for key in (
            "default_cash_register_balance_start",
            "default_cash_register_balance_end_real",
            "onboarding_creation",
        ):
            context.pop(key, None)
        context[_OPENING_CASH_CONTEXT_KEY] = _INITIALIZE_OPENING_CASH
        sessions = super(PosSession, self.with_context(context)).create(clean_vals)
        return sessions.with_context(self.env.context)

    def action_pos_session_open(self):
        if (
            self._is_opening_cash_restricted()
            and self.env.context.get(_OPENING_CASH_CONTEXT_KEY)
            not in (_INITIALIZE_OPENING_CASH, _CREATE_RESCUE_SESSION)
        ):
            raise AccessError(_("Open the session through Opening Cash Control."))
        return super().action_pos_session_open()

    def write(self, vals):
        protected_fields = {
            "cash_register_balance_start", "cash_register_balance_end_real",
            "config_id", "user_id", "rescue", "state",
        }
        if (
            protected_fields & vals.keys()
            and self.env.context.get(_OPENING_CASH_CONTEXT_KEY)
            not in (_INITIALIZE_OPENING_CASH, _CONFIRM_OPENING_CASH, _CREATE_RESCUE_SESSION)
            and self._is_opening_cash_restricted()
        ):
            closing_operation = self.env.context.get(_CLOSING_CASH_CONTEXT_KEY)
            if {"cash_register_balance_start", "config_id", "user_id", "rescue"} & vals.keys():
                raise AccessError(_("Opening cash and its session cannot be changed."))
            if "state" in vals and any(
                session.state != vals["state"]
                and (session.state in ("opening_control", "closed") or vals["state"] == "opening_control")
                for session in self
            ):
                raise AccessError(_("Use the normal point of sale session workflow."))
            if "cash_register_balance_end_real" in vals and any(
                session.state in ("opening_control", "closed")
                or (session._has_branch_cash_closing() and closing_operation is not _RECORD_CLOSING_COUNT)
                for session in self
            ):
                raise AccessError(_("Record counted cash through the POS closing workflow."))
            if "state" in vals and closing_operation is not _FINALIZE_CLOSING and any(
                session.state != vals["state"]
                and session.state in ("opened", "closing_control")
                and session._has_branch_cash_closing()
                for session in self
            ):
                raise AccessError(_("Close the session through the POS closing workflow."))
        return super().write(vals)

    def set_cashbox_pos(self, cashbox_value, notes):
        if not self._is_opening_cash_restricted():
            return super().set_cashbox_pos(cashbox_value, notes)

        self.ensure_one()
        self = self.sudo(False)
        self.check_access_rights("write")
        self.check_access_rule("write")
        self.config_id.check_access_rights("read")
        self.config_id.check_access_rule("read")

        # Concurrent confirmations must observe the first committed opening.
        self.env.cr.execute("SELECT id FROM pos_session WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset(["state", "cash_register_balance_start"])
        if self.rescue or not self.config_id.cash_control:
            raise UserError(_("This session does not require Opening Cash Control."))
        if self.state == "opened":
            return
        if self.state != "opening_control":
            raise UserError(_("This session is no longer awaiting Opening Cash Control."))

        session = self.with_context(**{_OPENING_CASH_CONTEXT_KEY: _CONFIRM_OPENING_CASH})
        return super(PosSession, session).set_cashbox_pos(self.cash_register_balance_start, notes)

    def load_pos_data(self):
        # The module data hook corrects this product during install/upgrade.
        # Repeat the idempotent correction before every POS bootstrap so an
        # existing record cannot reappear after a reload or server restart.
        self.env["pos.order"]._ensure_exchange_adjustment_product()
        return super().load_pos_data()

    # ------------------------------------------------------------------
    # Cash journal consistency (fix for "There is no cash register in
    # this session" on sessions whose stored cash_journal_id is stale)
    # ------------------------------------------------------------------
    @api.depends(
        "config_id",
        "payment_method_ids",
        # The core depends above do not reliably retrigger the stored
        # compute when the configuration itself changes after the session
        # was created: payment_method_ids is a related m2m, and the cash
        # journal / cash-count flag live behind it.  Spelling out the full
        # paths makes payment-method link changes, journal changes on a
        # payment method, and journal type changes recompute the journal
        # of existing (open) sessions as well as new ones.
        "config_id.payment_method_ids",
        "config_id.payment_method_ids.journal_id",
        "config_id.payment_method_ids.journal_id.type",
        "config_id.payment_method_ids.is_cash_count",
    )
    def _compute_cash_journal(self):
        # Remember the stored journals before the core compute overwrites
        # them.  The cache may already have been invalidated by the
        # recompute trigger, so read the authoritative stored values for
        # rows that already exist in the database (read-only SELECT; new
        # records simply have no row yet and keep the cached value).
        stored_before = {}
        existing_ids = [session.id for session in self if isinstance(session.id, int)]
        if existing_ids:
            self.env.cr.execute(
                "SELECT id, cash_journal_id FROM pos_session WHERE id IN %s",
                [tuple(existing_ids)],
            )
            stored_before = {row[0]: row[1] for row in self.env.cr.fetchall()}
        for session in self:
            if session.id not in stored_before and isinstance(session.id, int):
                stored_before[session.id] = (
                    session.cash_journal_id.id if session.cash_journal_id else False
                )

        # Original Odoo logic: journal of the first cash-count payment
        # method of the session configuration.
        super()._compute_cash_journal()

        for session in self:
            # Never rewrite history: a closed session keeps the journal it
            # was closed with, whatever the configuration does later.
            if session.state == "closed" and stored_before.get(session.id):
                session.cash_journal_id = stored_before[session.id]
                continue
            payment_journals = session._get_cash_payment_journals()
            if not payment_journals or session.cash_journal_id in payment_journals:
                continue
            # The configuration now points to a different journal than the
            # one existing cash payments were recorded in.  Reassigning the
            # register silently would post the closing difference (and the
            # cash statement) to the wrong journal, so keep the journal
            # the payments actually used when it is unambiguous; otherwise
            # keep the stored value and let the closing guard refuse with
            # a clear configuration error.
            if len(payment_journals) == 1:
                session.cash_journal_id = payment_journals[0]
            else:
                session.cash_journal_id = stored_before.get(session.id) or False

    def _get_cash_payment_journals(self):
        """Journals of the cash-count payment methods used by this session.

        Only cash payments of non-draft/non-cancelled orders count, i.e.
        the same orders Odoo closes the session with
        (``_get_closed_orders``).
        """
        self.ensure_one()
        journals = self.env["account.journal"]
        payments = self._get_closed_orders().mapped("payment_ids").filtered(
            lambda payment: payment.payment_method_id.is_cash_count
        )
        for payment_method in payments.mapped("payment_method_id"):
            if payment_method.journal_id:
                journals |= payment_method.journal_id
        return journals

    def _validate_cash_journal_record(self, journal):
        """Return '' if *journal* is a safe register for this session.

        Otherwise return a stable reason code (see
        ``CASH_JOURNAL_RECOVERY_REASONS``).
        """
        self.ensure_one()
        if not journal:
            return "cash_journal_not_configured"
        if journal.type != "cash":
            return "journal_type_not_cash"
        if journal.company_id and self.company_id and journal.company_id != self.company_id:
            return "company_mismatch"
        payment_journals = self._get_cash_payment_journals()
        if payment_journals and journal not in payment_journals:
            return "payment_journal_mismatch"
        return ""

    def _get_cash_journal_recovery_candidate(self):
        """Return ``(journal, reason)`` for a safe recomputation.

        The candidate is only returned when it is *unambiguous*: exactly
        one cash-count payment method, a cash-type journal in the session
        company, and existing cash payments (if any) recorded in that same
        journal.  In every other case the journal recordset is empty and
        *reason* explains why recovery must be refused.
        """
        self.ensure_one()
        empty_journal = self.env["account.journal"]
        if not self.config_id.cash_control:
            return empty_journal, "no_cash_control"
        cash_payment_methods = self.payment_method_ids.filtered("is_cash_count")
        if not cash_payment_methods:
            return empty_journal, "no_cash_payment_method"
        if len(cash_payment_methods) > 1:
            return empty_journal, "multiple_cash_payment_methods"
        payment_method = cash_payment_methods[0]
        journal = payment_method.journal_id
        if not journal:
            return empty_journal, "cash_journal_not_configured"
        if payment_method.company_id and self.company_id and payment_method.company_id != self.company_id:
            return empty_journal, "company_mismatch"
        payment_journals = self._get_cash_payment_journals()
        if len(payment_journals) > 1:
            return empty_journal, "multiple_payment_journals"
        reason = self._validate_cash_journal_record(journal)
        if reason:
            return empty_journal, reason
        return journal, ""

    def _recover_cash_journal(self):
        """Recompute a missing/stale cash journal through the ORM compute.

        Returns ``(success, reason_code)``.  The journal is never assigned
        manually from a guessed record: the stored compute (core logic,
        extended above) is invalidated and recomputed, then flushed, and
        the result is checked against the validated candidate.  Sessions
        whose configuration or payment history makes the recovery unsafe
        are left untouched.
        """
        self.ensure_one()
        if self.cash_journal_id:
            reason = self._validate_cash_journal_record(self.cash_journal_id)
            if not reason:
                return True, "already_valid"
            # A present but invalid journal (e.g. payments recorded in a
            # different journal) may still be recoverable when the live
            # configuration unambiguously points to the journal actually
            # used by the payments; fall through to the candidate check.
        journal, reason = self._get_cash_journal_recovery_candidate()
        if not journal:
            return False, reason
        self.invalidate_recordset(["cash_journal_id"])
        self._compute_cash_journal()
        self.flush_recordset(["cash_journal_id"])
        if self.cash_journal_id != journal:
            return False, "recompute_mismatch"
        return True, "recovered"

    @api.model
    def _recover_missing_cash_journals(self):
        """Recover missing cash journals on non-closed sessions.

        Controlled, idempotent recovery used by the 17.0.1.1.0 migration
        and available to administrators.  Historical closed sessions,
        POS orders, payments, journal entries and cash denomination
        records are never modified: only the stored computed
        ``cash_journal_id`` of open sessions is recomputed, and only
        when ``_get_cash_journal_recovery_candidate`` finds a single
        unambiguous candidate consistent with the payment history.

        Returns a report dict with ``recovered`` session ids and
        ``skipped`` ``(session_id, session_name, reason_code)`` tuples,
        and logs both lists.
        """
        recovered = []
        skipped = []
        sessions = self.search(
            [("state", "!=", "closed"), ("cash_journal_id", "=", False)]
        )
        for session in sessions:
            success, reason = session._recover_cash_journal()
            if success:
                recovered.append(session.id)
                _logger.info(
                    "Recovered cash journal %s for POS session %s (%s)",
                    session.cash_journal_id.display_name,
                    session.name,
                    reason,
                )
            else:
                skipped.append((session.id, session.name, reason))
                _logger.warning(
                    "Skipped cash journal recovery for POS session %s: %s",
                    session.name,
                    CASH_JOURNAL_RECOVERY_REASONS.get(reason, reason),
                )
        _logger.info(
            "Cash journal recovery finished: %s recovered, %s skipped",
            len(recovered),
            len(skipped),
        )
        return {"recovered": recovered, "skipped": skipped}

    def post_closing_cash_details(self, counted_cash):
        """Self-heal a stale/missing cash journal before core validation.

        Core raises "There is no cash register in this session" when the
        *stored* ``cash_journal_id`` is empty while the live POS
        configuration requires cash control.  Recompute it safely (see
        ``_recover_cash_journal``); when no valid journal can be derived,
        refuse with a clear configuration error instead of the generic
        core message.  Configurations without cash control keep the exact
        standard Odoo behaviour, and every other standard validation
        (draft orders, denomination checks, accounting) still runs in
        ``super()`` — nothing is force-closed or bypassed here.
        """
        self.ensure_one()
        if self._has_branch_cash_closing():
            self._lock_branch_closing()
            self._check_branch_closing_state()
            self._check_cash_shortage_restriction(counted_cash)
            self._check_cash_denomination_requirement(counted_cash)
        if self.config_id.cash_control:
            recovered, reason = self._recover_cash_journal()
            if not recovered:
                raise UserError(_(
                    "Cannot close POS session %(session)s: %(reason)s. "
                    "Please fix the payment method configuration of this "
                    "Point of Sale (a cash payment method linked to a cash "
                    "journal of this company) and try again. The session "
                    "was not closed and no accounting entry was posted."
                ) % {
                    "session": self.name,
                    "reason": CASH_JOURNAL_RECOVERY_REASONS.get(reason, reason),
                })
        session = self.with_context(**{_CLOSING_CASH_CONTEXT_KEY: _RECORD_CLOSING_COUNT})
        return super(PosSession, session).post_closing_cash_details(counted_cash)

    def _get_cash_denomination_requirement(self, counted_cash=_STORED_CLOSING_COUNT):
        """Return the denomination requirement from the session closing data.

        `_get_closed_orders()` and `amount_total` are intentionally the same
        values used by Odoo's closing popup.  Do not base this on frontend
        text or on cash-control/payment-method amounts.
        """
        self.ensure_one()
        orders = self._get_closed_orders()
        total_amount = sum(orders.mapped("amount_total"))
        is_branch_user = self.env.user.has_group(BRANCH_INVENTORY_USER_GROUP)
        required = bool(
            self.config_id.show_cash_denominations
            and is_branch_user
            and not self.rescue
            and len(orders) > 0
            and self.currency_id.compare_amounts(total_amount, 0) > 0
        )
        if required and self._has_branch_cash_closing():
            if counted_cash is _STORED_CLOSING_COUNT:
                counted_cash = self.cash_register_balance_end_real
            if self.currency_id.is_zero(counted_cash) and self.currency_id.is_zero(self._get_expected_cash_amount()):
                required = False
        return {
            "required": required,
            "total_orders": len(orders),
            "total_amount": total_amount,
        }

    def get_cash_denomination_validation_status(self):
        """RPC endpoint used by the closing popup before it saves data."""
        self.ensure_one()
        return self._get_cash_denomination_requirement()

    def get_cash_denomination_data(self):
        """Return saved denomination quantities and Poisha for this session."""
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        if not self.env.user.has_group("point_of_sale.group_pos_user"):
            raise UserError(_("You do not have access to cash denomination details."))
        denomination = self.env["pos.cash.denomination"].sudo().search(
            [("pos_session_id", "=", self.id)], limit=1
        )
        if not denomination:
            return {"id": False, "poisha_amount": 0.0, "denominations": []}
        return {
            "id": denomination.id,
            "poisha_amount": denomination.poisha_amount,
            "denominations": [
                {"value": int(line.denomination), "quantity": line.note_qty}
                for line in denomination.line_ids
            ],
        }

    def save_cash_denomination_data(self, values):
        """Create or refresh denomination evidence for the active POS session."""
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        if not self.env.user.has_group("point_of_sale.group_pos_user"):
            raise UserError(_("You do not have access to cash denomination details."))
        if self._has_branch_cash_closing():
            self._lock_branch_closing()
            self._lock_cash_sessions(balances_changed=True)
        if self.state not in ("opened", "closing_control"):
            raise UserError(_("Cash denomination details can only be saved while closing an open session."))
        if not self.config_id.show_cash_denominations:
            return False

        line_values = []
        note_total = 0
        notes_amount = Decimal("0.00")
        try:
            poisha_amount = Decimal(str(values.get("poisha_amount", 0.0) or 0.0))
        except (InvalidOperation, TypeError, ValueError):
            raise UserError(_("Poisha must be a valid amount from 0.00 to 0.99."))
        if (
            not poisha_amount.is_finite()
            or poisha_amount < 0
            or poisha_amount > Decimal("0.99")
            or poisha_amount != poisha_amount.quantize(Decimal("0.01"))
        ):
            raise UserError(_("Poisha must be from 0.00 to 0.99 with at most two decimal places."))
        allowed_denominations = {"1000", "500", "200", "100", "50", "20", "10", "5", "2", "1"}
        for command in values.get("line_ids", []):
            line_vals = command[2] if isinstance(command, (list, tuple)) and len(command) > 2 else command
            if not isinstance(line_vals, dict):
                raise UserError(_("Invalid cash denomination."))
            denomination_value = str(line_vals.get("denomination", ""))
            if denomination_value not in allowed_denominations:
                raise UserError(_("Invalid cash denomination."))
            try:
                quantity = Decimal(str(line_vals.get("note_qty", 0)))
            except (InvalidOperation, TypeError, ValueError):
                raise UserError(_("Note quantity must be a nonnegative whole number.")) from None
            if not quantity.is_finite() or quantity < 0 or quantity != quantity.to_integral_value():
                raise UserError(_("Note quantity must be a nonnegative whole number."))
            quantity = int(quantity)
            note_total += quantity
            line_amount = Decimal(denomination_value) * quantity
            notes_amount += line_amount
            line_values.append((0, 0, {
                "denomination": denomination_value,
                "note_qty": quantity,
                "amount": float(line_amount),
            }))
        total_amount = notes_amount + poisha_amount
        denomination_model = self.env["pos.cash.denomination"].sudo().with_context(
            **{_CLOSING_CASH_CONTEXT_KEY: _SAVE_CLOSING_DENOMINATIONS}
        )
        denomination = denomination_model.search([("pos_session_id", "=", self.id)], limit=1)
        if not denomination and not total_amount:
            return False
        vals = {
            "pos_session_id": self.id,
            "pos_config_id": self.config_id.id,
            "user_id": self.env.user.id,
            "closing_date": values.get("closing_date") or fields.Datetime.now(),
            "total_notes": note_total,
            "total_amount": float(total_amount),
            "poisha_amount": float(poisha_amount),
            "line_ids": [(5, 0, 0), *line_values],
        }
        if denomination:
            denomination.write(vals)
        else:
            denomination = denomination_model.create(vals)
        return denomination.id

    def _has_valid_cash_denomination(self):
        self.ensure_one()
        denomination = self.env["pos.cash.denomination"].sudo().search(
            [("pos_session_id", "=", self.id)], limit=1
        )
        return denomination._has_counted_cash()

    def _get_expected_cash_amount(self):
        """Return the session's expected cash amount using fresh cash balance fields."""
        self.ensure_one()
        session = self
        if self._has_branch_cash_closing():
            session = self.sudo(False)
            session.check_access_rule("read")
            session.config_id.check_access_rule("read")
            session = session.with_context(**{_CLOSING_CASH_CONTEXT_KEY: _FINALIZE_CLOSING})
        session.invalidate_recordset([
            "cash_register_total_entry_encoding",
            "cash_register_balance_end",
            "cash_register_difference",
            "statement_line_ids",
        ])
        return session.cash_register_balance_end

    @api.depends_context("uid", _CLOSING_CASH_CONTEXT_KEY)
    def _compute_cash_balance(self):
        if (
            self.env.su
            or self.env.context.get(_CLOSING_CASH_CONTEXT_KEY) is not _FINALIZE_CLOSING
        ):
            return super()._compute_cash_balance()

        covered = self.filtered(lambda session: session._has_branch_cash_closing())
        super(PosSession, self - covered)._compute_cash_balance()
        if covered:
            covered.check_access_rule("read")
            covered.config_id.check_access_rule("read")
            # Read only the core totals for each authorized drawer. Statement
            # and cashier record rules still apply to normal document access.
            # Use these same totals during finalization to avoid false gain/loss
            # lines where the cashier cannot read one of the source records.
            ledger = covered.sudo()
            super(PosSession, ledger)._compute_cash_balance()
            for session, source in zip(covered, ledger):
                session.cash_register_total_entry_encoding = source.cash_register_total_entry_encoding
                session.cash_register_balance_end = source.cash_register_balance_end
                session.cash_register_difference = source.cash_register_difference

    def _check_cash_denomination_requirement(self, counted_cash=_STORED_CLOSING_COUNT):
        for session in self:
            required = session._get_cash_denomination_requirement(counted_cash)["required"]
            denomination = self.env["pos.cash.denomination"].sudo().search(
                [("pos_session_id", "=", session.id)], limit=1
            )
            has_count = denomination._has_counted_cash()
            if required and not has_count:
                raise UserError(CASH_DENOMINATION_REQUIRED_MESSAGE)
            if denomination:
                cash_pms = session.payment_method_ids.filtered(
                    lambda pm: pm.type == "cash" or pm.is_cash_count
                )
                if cash_pms:
                    expected_cash = session._get_expected_cash_amount()
                    currency = session.currency_id or session.company_id.currency_id
                    if currency.compare_amounts(denomination.total_amount, expected_cash) > 0:
                        raise UserError(_("Total cash denomination amount cannot exceed the cash amount."))
                    if (
                        session._has_branch_cash_closing()
                        and currency.compare_amounts(expected_cash, 0) > 0
                        and (required or has_count)
                    ):
                        count = (
                            session.cash_register_balance_end_real
                            if counted_cash is _STORED_CLOSING_COUNT else counted_cash
                        )
                        evidence = sum(
                            Decimal(line.denomination) * line.note_qty for line in denomination.line_ids
                        ) + Decimal(str(denomination.poisha_amount))
                        if (
                            currency.compare_amounts(float(evidence), count)
                            or currency.compare_amounts(float(evidence), denomination.total_amount)
                        ):
                            raise UserError(_("Cash denominations and Poisha must total the counted cash."))

    def _has_branch_cash_closing(self):
        self.ensure_one()
        return (
            self._is_opening_cash_restricted()
            and not self.rescue
            and self.config_id.cash_control
            and bool(self.payment_method_ids.filtered("is_cash_count"))
        )

    def _uses_legacy_cash_shortage_check(self):
        """Keep the existing policy at zero and negative expected cash."""
        user = self.env.user
        return bool(
            not user.has_group("point_of_sale.group_pos_manager")
            and not user.has_group("base.group_system")
            and not user.has_group("kio_branch_inventory.group_branch_inventory_admin")
        )

    def get_cash_shortage_restriction_status(self):
        """Return the authenticated user's close policy and current expected cash."""
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        if not self.env.user.has_group("point_of_sale.group_pos_user"):
            raise UserError(_("You do not have access to POS session closing."))
        if not self._has_branch_cash_closing():
            return {"restricted": False}
        return {
            "restricted": True,
            "expected": self._get_expected_cash_amount(),
            "rounding": self.currency_id.rounding,
            "legacy_shortage": self._uses_legacy_cash_shortage_check(),
            "denominations_required": self._get_cash_denomination_requirement()["required"],
        }

    def get_closing_control_data(self):
        data = super().get_closing_control_data()
        if self._has_branch_cash_closing() and data["default_cash_details"]:
            # Keep core's document visibility for the breakdown and display
            # the same authorized-drawer total as the closing validation.
            data["default_cash_details"]["amount"] = self._get_expected_cash_amount()
        return data

    def _check_cash_shortage_restriction(self, counted_cash=_STORED_CLOSING_COUNT):
        for session in self:
            if not session._has_branch_cash_closing():
                continue
            expected_cash = session._get_expected_cash_amount()
            actual_counted = (
                session.cash_register_balance_end_real
                if counted_cash is _STORED_CLOSING_COUNT
                else counted_cash
            )
            if (
                isinstance(actual_counted, bool)
                or not isinstance(actual_counted, (int, float))
                or not isfinite(actual_counted)
            ):
                raise UserError(_("Enter a valid counted cash amount."))
            currency = session.currency_id or session.company_id.currency_id
            comparison = currency.compare_amounts(actual_counted, expected_cash)
            positive_expected = currency.compare_amounts(expected_cash, 0) > 0
            if (positive_expected and comparison) or (
                not positive_expected and comparison < 0 and session._uses_legacy_cash_shortage_check()
            ):
                difference = currency.round(actual_counted) - currency.round(expected_cash)
                raise UserError(_(
                    "Cash Balance Mismatch\n\n"
                    "Counted cash must match the expected cash before closing the session.\n\n"
                    "Expected Cash: %(expected)s\n"
                    "Counted Cash: %(counted)s\n"
                    "Difference: %(difference)s"
                ) % {
                    "expected": format_amount(session.env, expected_cash, currency),
                    "counted": format_amount(session.env, actual_counted, currency),
                    "difference": format_amount(session.env, difference, currency),
                })

    def _lock_branch_closing(self):
        target = self.sudo(False)
        target.check_access_rights("write")
        target.check_access_rule("write")
        target.config_id.check_access_rule("read")
        self._lock_cash_sessions()

    def _lock_cash_sessions(self, balances_changed=False):
        if self:
            # Lock in one order when a payment or movement affects several
            # sessions. Touch the row for cash writers so repeatable-read
            # closing transactions retry if their snapshot predates the cash.
            self.env.cr.execute(
                "SELECT id FROM pos_session WHERE id IN %s ORDER BY id FOR UPDATE",
                [tuple(self.ids)],
            )
            if balances_changed:
                self.env.cr.execute(
                    "UPDATE pos_session SET write_date = write_date WHERE id IN %s AND state != 'closed'",
                    [tuple(self.ids)],
                )
            self.invalidate_recordset(["state", "cash_register_balance_end_real"])

    def _check_branch_closing_state(self):
        if self.state not in ("opened", "closing_control"):
            raise UserError(_("Only an open POS session can be closed."))

    def close_session_with_cash(self, counted_cash, notes, bank_payment_method_diff_pairs=None, denominations=None):
        """Validate and close branch cash sessions in one RPC transaction."""
        self.ensure_one()
        if not self._has_branch_cash_closing():
            raise AccessError(_("Refresh the POS before closing this session."))
        self._lock_branch_closing()
        if self.state == "closed":
            return {"successful": True}
        self._check_branch_closing_state()
        self._check_cash_shortage_restriction(counted_cash)
        if denominations is not None:
            self.save_cash_denomination_data(denominations)
        result = self.post_closing_cash_details(counted_cash)
        if not result["successful"]:
            raise UserError(result["message"])
        self.update_closing_control_state_session(notes)
        result = self.close_session_from_ui(bank_payment_method_diff_pairs)
        if not result["successful"] and not result.get("redirect"):
            raise UserError(result["message"])
        return result

    def update_closing_control_state_session(self, notes):
        if not self._has_branch_cash_closing():
            return super().update_closing_control_state_session(notes)
        self._lock_branch_closing()
        self._check_branch_closing_state()
        self._check_cash_shortage_restriction()
        self._check_cash_denomination_requirement()
        session = self.with_context(**{_CLOSING_CASH_CONTEXT_KEY: _FINALIZE_CLOSING})
        return super(PosSession, session).update_closing_control_state_session(notes)

    def close_session_from_ui(self, bank_payment_method_diff_pairs=None):
        if self._has_branch_cash_closing():
            self._lock_branch_closing()
        return super().close_session_from_ui(bank_payment_method_diff_pairs)

    def _cannot_close_session(self, bank_payment_method_diffs=None):
        result = super()._cannot_close_session(bank_payment_method_diffs)
        if result:
            return result
        try:
            if self.env.context.get(_CLOSING_CASH_CONTEXT_KEY) is not _RECORD_CLOSING_COUNT:
                self._check_cash_shortage_restriction()
                self._check_cash_denomination_requirement()
            elif not self._has_branch_cash_closing():
                self._check_cash_denomination_requirement()
        except UserError as error:
            return {"successful": False, "message": error.args[0], "redirect": False}

    def action_pos_session_closing_control(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        branch_sessions = self.filtered(lambda session: session._has_branch_cash_closing())
        if branch_sessions:
            branch_sessions._lock_branch_closing()
        for session in branch_sessions:
            session._check_branch_closing_state()
            session._check_cash_shortage_restriction()
            session._check_cash_denomination_requirement()
        sessions = self.with_context(**{_CLOSING_CASH_CONTEXT_KEY: _FINALIZE_CLOSING})
        return super(PosSession, sessions).action_pos_session_closing_control(
            balancing_account, amount_to_balance, bank_payment_method_diffs
        )

    def _validate_session(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        # Keep this final server-side check for backend/RPC closing paths that
        # do not call close_session_from_ui().
        if self._has_branch_cash_closing():
            self._lock_branch_closing()
            self._check_branch_closing_state()
            self._check_cash_shortage_restriction()
        self._check_cash_denomination_requirement()
        session = self.with_context(**{_CLOSING_CASH_CONTEXT_KEY: _FINALIZE_CLOSING})
        return super(PosSession, session)._validate_session(
            balancing_account, amount_to_balance, bank_payment_method_diffs
        )

    def message_post(self, **kwargs):
        self.ensure_one()

        is_closing_message = (
            kwargs.get("body") == "Point of Sale Session ended"
        )

        if is_closing_message and not kwargs.get("email_from"):

            company = self.company_id

            company_email = (
                company.email
                or company.partner_id.email
                or ""
            ).strip()

            parsed_email = parseaddr(company_email)[1]

            if (
                not parsed_email
                or "@" not in parsed_email
                or "." not in parsed_email.split("@")[-1]
            ):
                raise UserError(_(
                    "A valid company email address is required "
                    "to post the POS session closing message."
                ))

            # Actual logged-in Odoo user who closes the session.
            closing_user = self.env.user

            # Keep the closing user as the chatter author.
            kwargs["author_id"] = closing_user.partner_id.id

            # Use company email only as the sender fallback.
            kwargs["email_from"] = company_email

        return super().message_post(**kwargs)
