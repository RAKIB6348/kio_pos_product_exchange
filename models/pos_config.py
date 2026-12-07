# -*- coding: utf-8 -*-

from odoo import _, fields, models
from odoo.exceptions import AccessError


class PosConfig(models.Model):
    _inherit = "pos.config"

    show_cash_denominations = fields.Boolean(
        string="Show Cash Denominations on Closing",
        default=False,
    )

    def _check_branch_cash_setup_write(self):
        if (
            self.env["pos.session"]._is_opening_cash_restricted()
            and self.sudo().filtered("cash_control").session_ids.filtered(
                lambda session: not session.rescue and session.state != "closed"
            )
        ):
            raise AccessError(_("Close the active POS session before changing its cash setup."))

    def write(self, vals):
        if {"payment_method_ids", "show_cash_denominations", "journal_id", "company_id"} & vals.keys():
            self._check_branch_cash_setup_write()
        return super().write(vals)
