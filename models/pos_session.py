
from decimal import Decimal, InvalidOperation
from email.utils import parseaddr

from odoo import models, _
from odoo.exceptions import UserError


BRANCH_INVENTORY_USER_GROUP = "kio_branch_inventory.group_branch_inventory_user"
CASH_DENOMINATION_REQUIRED_MESSAGE = _(
    "Please enter cash denomination details before closing the POS session."
)


class PosSession(models.Model):
    _inherit = "pos.session"

    def load_pos_data(self):
        # The module data hook corrects this product during install/upgrade.
        # Repeat the idempotent correction before every POS bootstrap so an
        # existing record cannot reappear after a reload or server restart.
        self.env["pos.order"]._ensure_exchange_adjustment_product()
        return super().load_pos_data()

    def _get_cash_denomination_requirement(self):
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
            and len(orders) > 0
            and self.currency_id.compare_amounts(total_amount, 0) > 0
        )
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
            denomination_value = str(line_vals.get("denomination", ""))
            if denomination_value not in allowed_denominations:
                raise UserError(_("Invalid cash denomination."))
            quantity = int(line_vals.get("note_qty", 0))
            if quantity < 0:
                raise UserError(_("Note Quantity cannot be negative."))
            note_total += quantity
            line_amount = Decimal(denomination_value) * quantity
            notes_amount += line_amount
            line_values.append((0, 0, {
                "denomination": denomination_value,
                "note_qty": quantity,
                "amount": float(line_amount),
            }))
        total_amount = notes_amount + poisha_amount
        denomination_model = self.env["pos.cash.denomination"].sudo()
        denomination = denomination_model.search([("pos_session_id", "=", self.id)], limit=1)
        vals = {
            "pos_session_id": self.id,
            "pos_config_id": self.config_id.id,
            "user_id": self.env.user.id,
            "closing_date": values.get("closing_date"),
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
        return bool(
            denomination.poisha_amount > 0
            or denomination.line_ids.filtered(lambda line: line.note_qty > 0)
        )

    def _check_cash_denomination_requirement(self):
        for session in self:
            if (
                session._get_cash_denomination_requirement()["required"]
                and not session._has_valid_cash_denomination()
            ):
                raise UserError(CASH_DENOMINATION_REQUIRED_MESSAGE)
            denomination = self.env["pos.cash.denomination"].sudo().search(
                [("pos_session_id", "=", session.id)], limit=1
            )
            if denomination:
                orders = session._get_closed_orders()
                cash_pms = session.payment_method_ids.filtered(lambda pm: pm.type == "cash")
                if cash_pms:
                    cash_amount = sum(
                        orders.payment_ids.filtered(lambda p: p.payment_method_id == cash_pms[0]).mapped("amount")
                    )
                    if session.currency_id.compare_amounts(denomination.total_amount, cash_amount) > 0:
                        raise UserError(_("Total cash denomination amount cannot exceed the cash amount."))

    def _cannot_close_session(self, bank_payment_method_diffs=None):
        result = super()._cannot_close_session(bank_payment_method_diffs)
        if result:
            return result
        try:
            self._check_cash_denomination_requirement()
        except UserError as error:
            return {"successful": False, "message": error.args[0], "redirect": False}

    def _validate_session(self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        # Keep this final server-side check for backend/RPC closing paths that
        # do not call close_session_from_ui().
        self._check_cash_denomination_requirement()
        return super()._validate_session(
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
