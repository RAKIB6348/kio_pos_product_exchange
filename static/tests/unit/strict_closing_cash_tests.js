/** @odoo-module */

import "@kio_pos_product_exchange/js/closing_cash_denominations";
import { ClosePosPopup } from "@point_of_sale/app/navbar/closing_popup/closing_popup";
import { localization } from "@web/core/l10n/localization";
import { Deferred } from "@web/core/utils/concurrency";
import { patch } from "@web/core/utils/patch";

QUnit.module("POS Strict Cash Closing", (hooks) => {
    let unpatchLocalization;
    hooks.beforeEach(() => {
        unpatchLocalization = patch(localization, { decimalPoint: ".", thousandsSep: "," });
    });
    hooks.afterEach(() => unpatchLocalization());

    function makePopup(expected, counted) {
        const popup = Object.create(ClosePosPopup.prototype);
        popup.props = { default_cash_details: { id: 1, amount: expected }, other_payment_methods: [] };
        popup.pos = {
            config: { cash_control: true },
            pos_session: { id: 42 },
            _resetConnectedCashier() {},
        };
        popup.state = popup.getInitialState();
        popup.state.closingCashPolicy = {
            restricted: true, expected, rounding: 0.01, legacy_shortage: false,
        };
        popup.state.payments[1].counted = String(counted);
        popup.env = { utils: { isValidFloat: (amount) => Number.isFinite(Number(amount)) } };
        return popup;
    }

    QUnit.test("cash balance rules include zero and a single Poisha", (assert) => {
        for (const [expected, counted, matches] of [
            [4600, 0, false], [4600, 4500, false], [4600, 4700, false], [4600, 4600, true],
            [4672.51, 4672.50, false], [4672.51, 4672.52, false], [4672.51, 4672.51, true],
            [0, 0, true], [0, 10, true], [-10, 0, true],
        ]) {
            assert.strictEqual(Boolean(makePopup(expected, counted).canConfirm()), matches, `${expected} / ${counted}`);
        }
        const popup = makePopup(-10, -10.01);
        popup.state.closingCashPolicy.legacy_shortage = true;
        assert.ok(popup.hasCashBalanceMismatch());
    });

    QUnit.test("closing stays blocked if the permission request fails", async (assert) => {
        const popup = makePopup(4600, 4600);
        popup.orm = { call: async () => { throw new Error("Unavailable"); } };
        await popup.loadClosingCashPolicy();
        assert.ok(popup.state.closingCashPolicyError);
        assert.notOk(popup.canConfirm());
        popup.closeSessionWithDenominations = () => assert.step("unexpected close");
        await popup.closeSession();
        assert.verifySteps([]);
    });

    QUnit.test("a native or manually entered amount cannot substitute for required evidence", (assert) => {
        const popup = makePopup(4672.51, 4672.51);
        popup.state.closingCashPolicy.denominations_required = true;
        assert.ok(popup.hasClosingDenominationMismatch());
        for (const [denomination, quantity] of [[1000, 4], [500, 1], [100, 1], [50, 1], [20, 1], [2, 1]]) {
            popup.state.cashDenominations.find((line) => line.value === denomination).quantity = quantity;
        }
        popup.state.poishaAmount = "0.51";
        assert.strictEqual(popup.getDenominationTotalAmount(), 4672.51);
        assert.ok(popup.canConfirm());
        popup.state.payments[1].counted = "4672.50";
        assert.notOk(popup.canConfirm());
        assert.strictEqual(popup.state.poishaAmount, "0.51");
    });

    QUnit.test("two confirmation requests share one in-flight close", async (assert) => {
        const popup = makePopup(4600, 4600);
        const closing = new Deferred();
        popup.closeSessionWithDenominations = () => {
            assert.step("close");
            return closing;
        };
        const first = popup.closeSession();
        await popup.closeSession();
        assert.notOk(popup.canConfirm());
        closing.resolve();
        await first;
        await closing;
        assert.verifySteps(["close"]);
        assert.ok(popup.canConfirm());
    });

    QUnit.test("order sync refreshes expected cash before sending the closing request", async (assert) => {
        const popup = makePopup(4600, 4600);
        popup.pos.push_orders_with_closing_popup = async () => {
            assert.step("sync");
            return true;
        };
        popup.loadClosingCashPolicy = async () => {
            assert.step("refresh");
            popup.state.closingCashPolicy.expected = 4600.01;
        };
        popup.orm = { call: () => assert.step("unexpected close") };
        await popup.closeBranchCashSession();
        assert.verifySteps(["sync", "refresh"]);
        assert.ok(popup.hasCashBalanceMismatch());
        assert.strictEqual(popup.getCountedCash(), 4600);
    });
});
