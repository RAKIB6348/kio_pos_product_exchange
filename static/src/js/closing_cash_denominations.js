/** @odoo-module */

import { ClosePosPopup } from "@point_of_sale/app/navbar/closing_popup/closing_popup";
import { ErrorPopup } from "@point_of_sale/app/errors/popups/error_popup";
import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { serializeDateTime } from "@web/core/l10n/dates";

const CASH_DENOMINATIONS = [1000, 500, 200, 100, 50, 20, 10, 5, 2, 1];

patch(ClosePosPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.savedCashDenominationId = false;
        this.cashDenominationInputDirty = false;
        this._cashShortageStatusPromise = this.loadCashShortageRestrictionStatus();
        this.loadCashDenominationData();
    },

    getInitialState() {
        const state = super.getInitialState(...arguments);
        state.isCashShortageRestricted = false;
        state.poishaAmount = "0.00";
        state.cashDenominations = CASH_DENOMINATIONS.map((value) => ({
            value,
            quantity: "",
        }));
        return state;
    },

    async loadCashShortageRestrictionStatus() {
        try {
            const result = await this.orm.call(
                "pos.session",
                "get_cash_shortage_restriction_status",
                [[this.pos.pos_session.id]]
            );
            this.state.isCashShortageRestricted = Boolean(result?.restricted);
        } catch (error) {
            console.warn("Unable to load cash shortage restriction status", error);
            this.state.isCashShortageRestricted = false;
        }
    },

    getCashShortageAmount() {
        if (!this.pos.config.cash_control || !this.props.default_cash_details) {
            return 0;
        }
        const diff = this.getDifference(this.props.default_cash_details.id);
        if (Number.isNaN(diff)) {
            return 0;
        }
        const round = (val) =>
            typeof this.env.utils?.roundCurrency === "function"
                ? this.env.utils.roundCurrency(val)
                : Number(Number(val || 0).toFixed(2));
        const roundedDiff = round(diff);
        const isZero =
            typeof this.env.utils?.floatIsZero === "function"
                ? this.env.utils.floatIsZero(roundedDiff)
                : Math.abs(roundedDiff) < 0.005;
        if (isZero || roundedDiff >= 0) {
            return 0;
        }
        return round(Math.abs(roundedDiff));
    },

    hasCashShortageRestriction() {
        return Boolean(this.state.isCashShortageRestricted) && this.getCashShortageAmount() > 0;
    },

    canConfirm() {
        return super.canConfirm(...arguments) && !this.hasCashShortageRestriction();
    },

    async confirm() {
        await this._cashShortageStatusPromise;
        if (this.hasCashShortageRestriction()) {
            await this.popup.add(ErrorPopup, {
                title: _t("Insufficient Cash Amount"),
                body: _t(
                    "You cannot close this session because the counted cash is less than the expected cash. Please enter the correct cash amount."
                ),
            });
            return;
        }
        return super.confirm(...arguments);
    },

    getMaxCashAmount() {
        return (
            this.props.default_cash_details?.amount ??
            this.props.default_cash_details?.payment_amount ??
            0
        );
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

    async saveCashDenominationData() {
        if (!this.pos.config.show_cash_denominations) {
            return;
        }

        if (this.isDenominationTotalExceeded()) {
            throw new Error(
                _t("Total cash denomination amount cannot exceed the cash amount.")
            );
        }

        const denominations = this.state.cashDenominations.filter(
            (d) => (d.quantity || 0) > 0
        );

        const poishaAmount = Number(this.state.poishaAmount) || 0;
        if (!denominations.length && !poishaAmount && !this.savedCashDenominationId) {
            return;
        }

        const totalNotes = denominations.reduce(
            (total, d) => total + (Number(d.quantity) || 0),
            0
        );
        const totalAmount = this.getDenominationTotalAmount();

        const sessionId = this.pos.pos_session.id;
        const userId = this.env.services.user.userId;

        const lineIds = denominations.map((d) => {
            return [0, 0, {
                denomination: String(d.value),
                note_qty: Number(d.quantity) || 0,
                amount: this.getDenominationAmount(d),
            }];
        });

        const values = {
            pos_config_id: this.pos.config.id,
            user_id: userId,
            closing_date: serializeDateTime(luxon.DateTime.now()),
            total_notes: totalNotes,
            total_amount: totalAmount,
            poisha_amount: poishaAmount,
            line_ids: lineIds,
        };
        this.savedCashDenominationId = await this.orm.call(
            "pos.session",
            "save_cash_denomination_data",
            [[sessionId], values]
        );
    },

    async closeSession() {
        await this._cashShortageStatusPromise;
        if (this.hasCashShortageRestriction()) {
            await this.popup.add(ErrorPopup, {
                title: _t("Insufficient Cash Amount"),
                body: _t(
                    "You cannot close this session because the counted cash is less than the expected cash. Please enter the correct cash amount."
                ),
            });
            return;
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
