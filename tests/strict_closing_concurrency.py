"""Run with odoo-bin shell on the dedicated strict closing test database.

Unlike TransactionCase, this test commits the fixture so two independent
repeatable-read transactions can contend on the same POS session.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

from odoo import api, Command
from odoo.service.model import retrying
from odoo.tests.common import new_test_user


def test_concurrent_close(env):
    assert env.cr.dbname.startswith("kio_strict_closing_isolated_"), "Use an isolated strict closing test database"
    suffix = uuid4().hex[:5]
    actor = new_test_user(
        env, login=f"closing_concurrency_{suffix}",
        groups="base.group_user,point_of_sale.group_pos_manager,kio_branch_inventory.group_branch_inventory_user",
        context={"no_reset_password": True},
    )
    accounts = env["account.account"]
    profit = accounts.create({"name": "Closing race profit", "code": f"RC{suffix}P", "account_type": "income"})
    loss = accounts.create({"name": "Closing race loss", "code": f"RC{suffix}L", "account_type": "expense"})
    journal = env["account.journal"].create({
        "name": "Closing race cash", "code": suffix, "type": "cash",
        "profit_account_id": profit.id, "loss_account_id": loss.id,
    })
    payment = env["pos.payment.method"].create({"name": "Closing race cash", "journal_id": journal.id})
    config = env["pos.config"].create({
        "name": "Closing race POS", "payment_method_ids": [Command.set(payment.ids)],
        "show_cash_denominations": True,
    })
    previous = env["pos.session"].create({"config_id": config.id})
    previous.set_cashbox_pos(4600, "Establish the opening balance")
    assert previous.post_closing_cash_details(4600)["successful"]
    assert previous.close_session_from_ui()["successful"]
    session = env["pos.session"].with_user(actor).create({"config_id": config.id})
    session.set_cashbox_pos(0, "Carried forward")
    session_id, actor_id = session.id, actor.id
    registry = env.registry
    env.cr.commit()

    denominations = {
        "line_ids": [
            {"denomination": str(value), "note_qty": count}
            for value, count in ((1000, 4), (500, 1), (100, 1))
        ],
    }
    request_started = Event()
    contender_pid = []

    def second_request():
        with registry.cursor() as cr:
            contender = api.Environment(cr, actor_id, {})["pos.session"].browse(session_id)
            cr.execute("SELECT pg_backend_pid()")
            contender_pid.append(cr.fetchone()[0])
            assert contender.state == "opened"
            request_started.set()
            return retrying(
                lambda: contender.close_session_with_cash(4600, "Second concurrent close", [], denominations),
                contender.env,
            )

    with ThreadPoolExecutor(max_workers=1) as executor:
        with registry.cursor() as cr, registry.cursor() as observer:
            first = api.Environment(cr, actor_id, {})["pos.session"].browse(session_id)
            first._lock_branch_closing()
            second = executor.submit(second_request)
            assert request_started.wait(10), "The competing closing request did not start"
            deadline = monotonic() + 10
            while monotonic() < deadline:
                observer.execute("SELECT pg_stat_clear_snapshot()")
                observer.execute(
                    "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s",
                    [contender_pid[0]],
                )
                if observer.fetchone() == ("Lock",):
                    break
                sleep(0.05)
            else:
                raise AssertionError("The second request did not wait on the session lock")
            assert first.close_session_with_cash(4600, "First concurrent close", [], denominations)["successful"]
            cr.commit()
        assert second.result(timeout=15)["successful"]

    with registry.cursor() as cr:
        result_env = api.Environment(cr, actor_id, {})
        session = result_env["pos.session"].browse(session_id)
        evidence = result_env["pos.cash.denomination"].sudo().search([("pos_session_id", "=", session_id)])
        assert session.state == "closed"
        assert session.cash_register_balance_end_real == 4600
        assert session.closing_notes == "First concurrent close"
        assert len(evidence) == 1 and evidence.total_amount == 4600
        assert not session.sudo().statement_line_ids
        assert result_env["mail.message"].sudo().search_count([
            ("model", "=", "pos.session"), ("res_id", "=", session_id),
            ("body", "ilike", "First concurrent close"),
        ]) == 1
    print("PASS concurrent closing: both requests succeeded, one closing and one denomination record persisted")
