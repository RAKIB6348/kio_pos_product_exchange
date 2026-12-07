/** @odoo-module */

import "@kio_pos_product_exchange/js/opening_cash_control";
import { CashOpeningPopup } from "@point_of_sale/app/store/cash_opening_popup/cash_opening_popup";
import { Deferred } from "@web/core/utils/concurrency";

QUnit.module("POS Opening Cash Control", () => {
    function makePopup(amount, call) {
        const popup = Object.create(CashOpeningPopup.prototype);
        popup.pos = {
            pos_session: {
                id: 42,
                state: "opening_control",
                opening_cash_restricted: true,
                cash_register_balance_start: amount,
            },
        };
        popup.state = { openingCash: "changed in browser", notes: "Shift note" };
        popup.orm = { call };
        popup.props = { close: () => {} };
        return popup;
    }

    QUnit.test("restricted confirmation uses the loaded amount and waits for the server", async (assert) => {
        const response = new Deferred();
        const popup = makePopup(4672.51, (...args) => {
            assert.step("RPC");
            assert.deepEqual(args, ["pos.session", "set_cashbox_pos", [42, 4672.51, "Shift note"]]);
            return response;
        });
        popup.props.close = ({ confirmed }) => {
            assert.strictEqual(confirmed, true);
            assert.step("close");
        };
        const first = popup.confirm();
        await popup.confirm();
        assert.strictEqual(popup.pos.pos_session.state, "opening_control");
        response.resolve();
        await first;
        assert.strictEqual(popup.pos.pos_session.state, "opened");
        assert.verifySteps(["RPC", "close"]);
    });

    QUnit.test("zero cash and note are retained for retry after an RPC failure", async (assert) => {
        const popup = makePopup(0, (model, method, args) => {
            assert.deepEqual(args, [42, 0, "Shift note"]);
            throw new Error("Opening failed");
        });
        await assert.rejects(popup.confirm(), /Opening failed/);
        assert.strictEqual(popup.state.openingCashSubmitting, false);
        assert.strictEqual(popup.state.notes, "Shift note");
        assert.strictEqual(popup.pos.pos_session.state, "opening_control");
        popup.orm.call = async () => {};
        await popup.confirm();
        assert.strictEqual(popup.pos.pos_session.state, "opened");
    });

    QUnit.test("restricted denomination handler does not open the drawer or popup", async (assert) => {
        const popup = makePopup(0);
        popup.hardwareProxy = { openCashbox: () => assert.step("drawer") };
        popup.popup = { add: () => assert.step("denominations") };
        await popup.openDetailsPopup();
        assert.verifySteps([]);
    });
});
