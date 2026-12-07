/** @odoo-module */

import { ClosePosPopup } from "@point_of_sale/app/navbar/closing_popup/closing_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { serializeDateTime } from "@web/core/l10n/dates";
import { roundPrecision } from "@web/core/utils/numbers";
import { parseFloat } from "@web/views/fields/parsers";

const CASH_DENOMINATIONS = [1000, 500, 200, 100, 50, 20, 10, 5, 2, 1];

patch(ClosePosPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.savedCashDenominationId = false;
        this.cashDenominationInputDirty = false;
        this.loadClosingCashPolicy();
        this.loadCashDenominationData();
    },

    getInitialState() {
        const state = super.getInitialState(...arguments);
        state.closingCashPolicy = null;
        state.closingCashPolicyError = false;
        state.closingCashSubmitting = false;
        state.poishaAmount = "0.00";
        state.cashDenominations = CASH_DENOMINATIONS.map((value) => ({
            value,
            quantity: "",
        }));
        return state;
    },

    async loadClosingCashPolicy() {
        if (!this.pos.config.cash_control) {
            return;
        }
        this.state.closingCashPolicyError = false;
        try {
            const policy = await this.orm.call(
                "pos.session",
                "get_cash_shortage_restriction_status",
                [[this.pos.pos_session.id]]
            );
            if (typeof policy?.restricted !== "boolean" || (
                policy.restricted && (!Number.isFinite(policy.expected) || !(policy.rounding > 0))
            )) {
                throw new Error("Invalid closing cash policy");
            }
            this.state.closingCashPolicy = policy;
        } catch {
            this.state.closingCashPolicy = null;
            this.state.closingCashPolicyError = true;
        }
    },

    getMaxCashAmount() {
        return (
            this.state.closingCashPolicy?.expected ??
            this.props.default_cash_details?.amount ??
            this.props.default_cash_details?.payment_amount ??
            0
        );
    },

    getCountedCash() {
        const input = this.state.payments[this.props.default_cash_details?.id]?.counted;
        if (input === undefined || !this.env.utils.isValidFloat(input)) {
            return NaN;
        }
        try {
            return parseFloat(input);
        } catch {
            return NaN;
        }
    },

    getDifference(paymentId) {
        const policy = this.state.closingCashPolicy;
        if (policy?.restricted && paymentId === this.props.default_cash_details?.id) {
            const counted = this.getCountedCash();
            return Number.isFinite(counted)
                ? roundPrecision(counted, policy.rounding) - roundPrecision(policy.expected, policy.rounding)
                : NaN;
        }
        return super.getDifference(...arguments);
    },

    hasCashBalanceMismatch() {
        const policy = this.state.closingCashPolicy;
        if (!policy?.restricted) {
            return false;
        }
        const difference = this.getDifference(this.props.default_cash_details.id);
        if (!Number.isFinite(difference)) {
            return false;
        }
        return roundPrecision(policy.expected, policy.rounding) > 0
            ? roundPrecision(difference, policy.rounding) !== 0
            : policy.legacy_shortage && roundPrecision(difference, policy.rounding) < 0;
    },

    hasClosingDenominationMismatch() {
        const policy = this.state.closingCashPolicy;
        if (!policy?.restricted || roundPrecision(policy.expected, policy.rounding) <= 0) {
            return false;
        }
        const counted = this.getCountedCash();
        const total = this.getDenominationTotalAmount();
        return Number.isFinite(counted) && (policy.denominations_required || this.hasValidCashDenomination())
            && roundPrecision(counted, policy.rounding) !== roundPrecision(total, policy.rounding);
    },

    canConfirm() {
        return super.canConfirm(...arguments) && !this.state.closingCashSubmitting
            && (!this.pos.config.cash_control || (
                this.state.closingCashPolicy && Number.isFinite(this.getCountedCash())
            ))
            && !this.hasCashBalanceMismatch() && !this.hasClosingDenominationMismatch();
    },

    async confirm() {
        if (this.canConfirm()) {
            return super.confirm(...arguments);
        }
    },

    isDenominationTotalExceeded(total) {
        const totalAmount = total !== undefined ? total : this.getDenominationTotalAmount();
        const maxCashAmount = this.getMaxCashAmount();
        const round = (val) =>
            typeof this.env.utils?.roundCurrency === "function"
                ? this.env.utils.roundCurrency(val)
                : Number(Number(val || 0).toFixed(2));
        const diff = round(round(totalAmount) - round(maxCashAmount));
        return diff > 0;
    },

    async setDenominationQuantity(denomination, event) {
        const previousQuantity = denomination.quantity;
        const inputValue = event.target.value;
        let newQuantity = "";
        if (inputValue !== "") {
            newQuantity = Math.max(0, Math.trunc(Number(inputValue) || 0));
        }

        denomination.quantity = newQuantity;

        if (this.isDenominationTotalExceeded()) {
            denomination.quantity = previousQuantity;
            event.target.value = previousQuantity;
            await this.popup.add(ErrorPopup, {
                title: _t("Warning"),
                body: _t(
                    "Total cash denomination amount cannot exceed the cash amount."
                ),
            });
            return;
        }

        this.cashDenominationInputDirty = true;
        event.target.value = newQuantity;
        this.updateCashCountedFromDenominations();
    },

    getDenominationAmount(denomination) {
        return denomination.value * (Number(denomination.quantity) || 0);
    },

    getTotalNoteQuantity() {
        return this.state.cashDenominations.reduce(
            (total, denomination) => total + (Number(denomination.quantity) || 0),
            0
        );
    },

    getDenominationTotalAmount() {
        const notesInPoisha = this.state.cashDenominations.reduce(
            (total, denomination) => total + this.getDenominationAmount(denomination) * 100,
            0
        );
        const poisha = Math.round((Number(this.state.poishaAmount) || 0) * 100);
        return (notesInPoisha + poisha) / 100;
    },

    async setPoishaAmount(event) {
        const previousAmount = this.state.poishaAmount;
        const inputValue = event.target.value;
        if (inputValue !== "" && !/^\d{0,1}(?:\.\d{0,2})?$/.test(inputValue)) {
            event.target.value = previousAmount;
            return;
        }
        const value = inputValue === "" || inputValue === "." ? 0 : Number(inputValue);
        if (!Number.isFinite(value) || value < 0 || value > 0.99) {
            event.target.value = previousAmount;
            await this.popup.add(ErrorPopup, {
                title: _t("Warning"),
                body: _t("Poisha must be from 0.00 to 0.99 with at most two decimal places."),
            });
            return;
        }
        this.state.poishaAmount = inputValue;
        if (this.isDenominationTotalExceeded()) {
            this.state.poishaAmount = previousAmount;
            event.target.value = previousAmount;
            await this.popup.add(ErrorPopup, {
                title: _t("Warning"),
                body: _t(
                    "Total cash denomination amount cannot exceed the cash amount."
                ),
            });
            return;
        }
        this.cashDenominationInputDirty = true;
        this.updateCashCountedFromDenominations();
    },

    async loadCashDenominationData() {
        if (!this.pos.config.show_cash_denominations) {
            return;
        }
        try {
            const data = await this.orm.call(
                "pos.session",
                "get_cash_denomination_data",
                [[this.pos.pos_session.id]]
            );
            if (this.cashDenominationInputDirty) {
                return;
            }
            this.savedCashDenominationId = data.id || false;
            this.state.poishaAmount = Number(data.poisha_amount || 0).toFixed(2);
            for (const saved of data.denominations || []) {
                const denomination = this.state.cashDenominations.find(
                    (item) => item.value === Number(saved.value)
                );
                if (denomination) {
                    denomination.quantity = Number(saved.quantity) || "";
                }
            }
            if (data.id) {
                this.updateCashCountedFromDenominations();
            }
        } catch (error) {
            console.warn("Unable to load saved cash denomination details", error);
        }
    },

    hasValidCashDenomination() {
        return (
            Number(this.state.poishaAmount) > 0 ||
            this.state.cashDenominations.some(
                (denomination) => Number(denomination.quantity) > 0
            )
        );
    },

    async getCashDenominationValidationStatus() {
        return this.orm.call(
            "pos.session",
            "get_cash_denomination_validation_status",
            [[this.pos.pos_session.id]]
        );
    },

    updateCashCountedFromDenominations() {
        if (!this.pos.config.show_cash_denominations) {
            return;
        }

        const totalAmount = this.getDenominationTotalAmount();

        // ১. ওডুর ডিফল্ট মেথডে ফ্লোট ভ্যালু পাঠানো
        if (typeof this.setManualCashInput === "function") {
            this.setManualCashInput(totalAmount);
        }

        // ২. ক্র্যাশ এড়াতে সেফটি চেক (optional chaining) দিয়ে স্টেট আপডেট
        const cashId = this.props.default_cash_details?.id;
        if (cashId && this.state.payments && this.state.payments[cashId]) {
            this.state.payments[cashId].counted = this.env.utils.formatCurrency(totalAmount, false);
        }
    },

    getCashDenominationValues() {
        if (!this.pos.config.show_cash_denominations
            || (!this.hasValidCashDenomination() && !this.savedCashDenominationId)) {
            return null;
        }
        return {
            closing_date: serializeDateTime(luxon.DateTime.now()),
            poisha_amount: Number(this.state.poishaAmount) || 0,
            line_ids: this.state.cashDenominations
                .filter((denomination) => Number(denomination.quantity) > 0)
                .map((denomination) => [0, 0, {
                    denomination: String(denomination.value),
                    note_qty: Number(denomination.quantity),
                }]),
        };
    },

    async saveCashDenominationData() {
        const values = this.getCashDenominationValues();
        if (!values) {
            return;
        }
        this.savedCashDenominationId = await this.orm.call(
            "pos.session", "save_cash_denomination_data", [[this.pos.pos_session.id], values]
        );
    },

    async closeBranchCashSession() {
        if (!(await this.pos.push_orders_with_closing_popup())) {
            return;
        }
        // Order sync may have changed the ledger. Keep the entered figures
        // and use the freshly checked server amount for a retry.
        await this.loadClosingCashPolicy();
        if (!this.state.closingCashPolicy?.restricted
            || this.hasCashBalanceMismatch() || this.hasClosingDenominationMismatch()) {
            return;
        }
        const bankDifferences = this.props.other_payment_methods
            .filter((payment) => payment.type === "bank")
            .map((payment) => [payment.id, this.getDifference(payment.id)]);
        let result;
        try {
            result = await this.orm.call("pos.session", "close_session_with_cash", [
                this.pos.pos_session.id,
                this.getCountedCash(),
                this.state.notes,
                bankDifferences,
                this.getCashDenominationValues(),
            ]);
        } catch (error) {
            await this.loadClosingCashPolicy();
            await this.handleClosingError({
                title: _t("Closing session error"),
                message: error.data?.message || error.message,
            });
            return;
        }
        if (!result.successful) {
            return this.handleClosingError(result);
        }
        this.customerDisplay?.update({ closeUI: true });
        this.pos.redirectToBackend();
    },

    async closeSession() {
        if (!this.canConfirm()) {
            return;
        }
        this.state.closingCashSubmitting = true;
        try {
            return await this.closeSessionWithDenominations();
        } finally {
            this.state.closingCashSubmitting = false;
        }
    },

    async closeSessionWithDenominations() {
        if (this.state.closingCashPolicy?.restricted) {
            return this.closeBranchCashSession();
        }

        if (!this.pos.config.show_cash_denominations) {
            return super.closeSession(...arguments);
        }

        if (this.isDenominationTotalExceeded()) {
            await this.popup.add(ErrorPopup, {
                title: _t("Warning"),
                body: _t(
                    "Total cash denomination amount cannot exceed the cash amount."
                ),
            });
            return;
        }

        const validation = await this.getCashDenominationValidationStatus();
        if (validation.required && !this.hasValidCashDenomination()) {
            await this.popup.add(ErrorPopup, {
                title: _t("Cash Denomination Required"),
                body: _t(
                    "Please enter cash denomination details before closing the POS session."
                ),
            });
            return;
        }

        try {
            await this.saveCashDenominationData();
        } catch (error) {
            await this.popup.add(ErrorPopup, {
                title: _t("Error"),
                body: _t(
                    "Failed to save cash denomination data. Session closing aborted: %s",
                    error.data?.message || error.message
                ),
            });
            return;
        }

        return super.closeSession(...arguments);
    },
});
