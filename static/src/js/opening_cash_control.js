/** @odoo-module */

import { AbstractAwaitablePopup } from "@point_of_sale/app/popup/abstract_awaitable_popup";
import { CashOpeningPopup } from "@point_of_sale/app/store/cash_opening_popup/cash_opening_popup";
import { patch } from "@web/core/utils/patch";

patch(CashOpeningPopup.prototype, {
    get openingCashLocked() {
        return this.pos.pos_session.opening_cash_restricted !== false;
    },
    async openDetailsPopup() {
        if (!this.openingCashLocked) {
            return super.openDetailsPopup(...arguments);
        }
    },
    async confirm() {
        if (!this.openingCashLocked) {
            return super.confirm(...arguments);
        }
        if (this.state.openingCashSubmitting) {
            return;
        }
        this.state.openingCashSubmitting = true;
        const session = this.pos.pos_session;
        try {
            await this.orm.call("pos.session", "set_cashbox_pos", [
                session.id,
                session.cash_register_balance_start,
                this.state.notes,
            ]);
            session.state = "opened";
            await AbstractAwaitablePopup.prototype.confirm.call(this);
        } finally {
            this.state.openingCashSubmitting = false;
        }
    },
});
