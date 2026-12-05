# -*- coding: utf-8 -*-
"""Recover stale/missing cash journals on open POS sessions.

Background: ``pos.session.cash_journal_id`` is a stored computed field.
Sessions created before a cash payment method was linked to their POS
configuration kept an empty journal forever, while the live configuration
later reported cash control — POS closing then failed with "There is no
cash register in this session".

This post-migration only *recomputes* that stored field through the ORM
(core ``_compute_cash_journal``, extended by this module) for non-closed
sessions, and only when the recovery candidate is unambiguous and
consistent with the session's existing cash payments (see
``pos.session._recover_missing_cash_journals``).  Closed sessions, POS
orders, payments, journal entries and cash denomination records are not
modified.  The operation is idempotent: sessions recovered by a first run
are not candidates on a second run, and skipped sessions are simply
reported again with their reason.
"""

import logging

from odoo import SUPERUSER_ID, api


_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    report = env["pos.session"]._recover_missing_cash_journals()
    _logger.info(
        "POS cash journal post-migration (from %s): recovered=%s skipped=%s",
        version,
        report["recovered"],
        report["skipped"],
    )
