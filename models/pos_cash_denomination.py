# -*- coding: utf-8 -*-

from decimal import Decimal, InvalidOperation

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

from .pos_session import (
    BRANCH_INVENTORY_USER_GROUP,
    _CLOSING_CASH_CONTEXT_KEY,
    _SAVE_CLOSING_DENOMINATIONS,
)


def _check_denomination_update(env):
    if (
        env.context.get(_CLOSING_CASH_CONTEXT_KEY) is not _SAVE_CLOSING_DENOMINATIONS
        and env.user.has_group(BRANCH_INVENTORY_USER_GROUP)
    ):
        raise AccessError(_("Record denominations through the POS closing workflow."))

class PosCashDenomination(models.Model):
    _name = "pos.cash.denomination"
    _description = "POS Cash Denomination"
    _order = "closing_date desc, id desc"

    name = fields.Char(
        string="Reference",
        required=True,
        readonly=True,
        copy=False,
        default="New",
        index=True,
    )
    pos_session_id = fields.Many2one(
        "pos.session", string="POS Session", readonly=True, required=True, index=True
    )
    pos_config_id = fields.Many2one(
        "pos.config", string="Point of Sale", readonly=True, index=True
    )
    user_id = fields.Many2one(
        "res.users", string="Closing User", readonly=True, required=True
    )
    closing_date = fields.Datetime(
        string="Closing Date", readonly=True, required=True
    )
    total_notes = fields.Integer(
        string="Total Notes", readonly=True, index=True
    )
    total_amount = fields.Monetary(
        string="Total Amount", readonly=True, currency_field="currency_id"
    )
    poisha_amount = fields.Monetary(
        string="Poisha", default=0.0, readonly=True, currency_field="currency_id", digits=(16, 2)
    )
    currency_id = fields.Many2one(
        "res.currency", string="Currency", related="pos_session_id.currency_id", store=True, readonly=True
    )
    line_ids = fields.One2many(
        "pos.cash.denomination.line", "header_id", string="Denomination Lines", readonly=True
    )

    _sql_constraints = [
        ("pos_session_unique", "unique(pos_session_id)", "A cash denomination record already exists for this POS session."),
    ]

    def _has_counted_cash(self):
        return bool(self.poisha_amount > 0 or any(self.line_ids.mapped("note_qty")))

    @api.constrains("total_amount", "pos_session_id")
    def _check_total_amount_does_not_exceed_cash_amount(self):
        for record in self:
            session = record.pos_session_id
            if not session:
                continue
            cash_pms = session.payment_method_ids.filtered(
                lambda pm: pm.type == "cash" or pm.is_cash_count
            )
            if cash_pms:
                expected_cash = session._get_expected_cash_amount()
                currency = session.currency_id or session.company_id.currency_id
                if currency.compare_amounts(record.total_amount, expected_cash) > 0:
                    raise ValidationError(_("Total cash denomination amount cannot exceed the cash amount."))

    @api.constrains("poisha_amount")
    def _check_poisha_amount(self):
        for record in self:
            try:
                amount = Decimal(str(record.poisha_amount or 0))
            except (InvalidOperation, TypeError, ValueError):
                raise ValidationError(_("Poisha must be a valid amount from 0.00 to 0.99."))
            if (
                not amount.is_finite()
                or amount < 0
                or amount > Decimal("0.99")
                or amount != amount.quantize(Decimal("0.01"))
            ):
                raise ValidationError(_("Poisha must be from 0.00 to 0.99 with at most two decimal places."))

    def init(self):
        # Historical placeholder references may repeat; real references must not.
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS pos_cash_denomination_reference_unique
            ON pos_cash_denomination (name)
            WHERE name IS NOT NULL AND name NOT IN ('', 'New')
        """)

    @api.model
    def _ensure_reference_sequence(self):
        sequence_model = self.env["ir.sequence"].sudo()
        if not sequence_model.search_count([
            ("code", "=", "pos.cash.denomination"),
            ("company_id", "=", False),
        ]):
            sequence_model.create({
                "name": "Cash Denomination Reference",
                "code": "pos.cash.denomination",
                "prefix": "CD/",
                "padding": 5,
                "number_increment": 1,
                "company_id": False,
            })

    @api.model_create_multi
    def create(self, vals_list):
        _check_denomination_update(self.env)
        for vals in vals_list:
            if not vals.get("name") or vals["name"].strip() in ("", "New"):
                reference = self.env["ir.sequence"].next_by_code("pos.cash.denomination")
                if not reference:
                    raise ValidationError(_("The cash denomination reference sequence is not configured."))
                vals["name"] = reference
        return super().create(vals_list)

    def write(self, vals):
        _check_denomination_update(self.env)
        return super().write(vals)

    def unlink(self):
        _check_denomination_update(self.env)
        return super().unlink()


class PosCashDenominationLine(models.Model):
    _name = "pos.cash.denomination.line"
    _description = "POS Cash Denomination Line"
    _order = "id"

    @api.model_create_multi
    def create(self, vals_list):
        _check_denomination_update(self.env)
        return super().create(vals_list)

    def write(self, vals):
        _check_denomination_update(self.env)
        return super().write(vals)

    def unlink(self):
        _check_denomination_update(self.env)
        return super().unlink()

    denomination = fields.Selection(
        [
            ("1000", "1000 BDT"),
            ("500", "500 BDT"),
            ("200", "200 BDT"),
            ("100", "100 BDT"),
            ("50", "50 BDT"),
            ("20", "20 BDT"),
            ("10", "10 BDT"),
            ("5", "5 BDT"),
            ("2", "2 BDT"),
            ("1", "1 BDT"),
        ],
        string="Denomination",
        required=True,
    )
    note_qty = fields.Integer(
        string="Note Qty", readonly=False, default=0
    )
    amount = fields.Monetary(
        string="Amount", readonly=True, currency_field="currency_id"
    )
    header_id = fields.Many2one(
        "pos.cash.denomination", string="Header", required=True, ondelete="cascade", index=True
    )
    currency_id = fields.Many2one(
        "res.currency", related="header_id.currency_id", store=True, readonly=True
    )

    @api.constrains("note_qty")
    def _check_note_qty_is_not_negative(self):
        for line in self:
            if line.note_qty < 0:
                raise ValidationError(_("Note Quantity cannot be negative."))

    @api.onchange("denomination", "note_qty")
    def _onchange_compute_amount(self):
        if self.denomination and self.note_qty:
            rates = {
                "1000": 1000,
                "500": 500,
                "200": 200,
                "100": 100,
                "50": 50,
                "20": 20,
                "10": 10,
                "5": 5,
                "2": 2,
                "1": 1,
            }
            rate = rates.get(self.denomination, 0)
            self.amount = rate * self.note_qty
