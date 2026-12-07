from odoo import api, models


class PosPaymentMethod(models.Model):
    _inherit = "pos.payment.method"

    def write(self, vals):
        if {"journal_id", "config_ids", "is_cash_count", "type"} & vals.keys():
            self.sudo().config_ids._check_branch_cash_setup_write()
        return super().write(vals)

    def unlink(self):
        self.sudo().config_ids._check_branch_cash_setup_write()
        return super().unlink()


class PosPayment(models.Model):
    _inherit = "pos.payment"

    @api.model_create_multi
    def create(self, vals_list):
        default_order = self.env.context.get("default_pos_order_id")
        orders = self.env["pos.order"].sudo().browse([
            vals.get("pos_order_id", default_order)
            for vals in vals_list if vals.get("pos_order_id", default_order)
        ])
        orders.exists().session_id._lock_cash_sessions(balances_changed=True)
        return super().create(vals_list)

    def write(self, vals):
        if {"pos_order_id", "amount", "payment_method_id"} & vals.keys():
            sessions = self.sudo().session_id
            if vals.get("pos_order_id"):
                sessions |= self.env["pos.order"].sudo().browse(vals["pos_order_id"]).exists().session_id
            sessions._lock_cash_sessions(balances_changed=True)
        return super().write(vals)

    def unlink(self):
        self.sudo().session_id._lock_cash_sessions(balances_changed=True)
        return super().unlink()


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    @api.model_create_multi
    def create(self, vals_list):
        default_session = self.env.context.get("default_pos_session_id")
        sessions = self.env["pos.session"].browse([
            vals.get("pos_session_id", default_session)
            for vals in vals_list if vals.get("pos_session_id", default_session)
        ])
        sessions._lock_cash_sessions(balances_changed=True)
        return super().create(vals_list)

    def write(self, vals):
        if {"pos_session_id", "amount"} & vals.keys():
            sessions = self.sudo().pos_session_id
            if vals.get("pos_session_id"):
                sessions |= self.env["pos.session"].sudo().browse(vals["pos_session_id"])
            sessions._lock_cash_sessions(balances_changed=True)
        return super().write(vals)

    def unlink(self):
        self.sudo().pos_session_id._lock_cash_sessions(balances_changed=True)
        return super().unlink()
