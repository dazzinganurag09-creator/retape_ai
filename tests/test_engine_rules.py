from __future__ import annotations

from datetime import date

from feasibility.engine import evaluate_offer
from feasibility.models import Client, CreditorRules, LedgerEntry, Offer, offer_total_cents


def _client() -> Client:
    return Client(
        draft_amount_cents=10_000, draft_day=1,
        first_draft_date=date(2026, 1, 1), last_draft_date=date(2026, 3, 1),
        as_of_date=date(2025, 12, 31), current_balance_cents=0,
        ledger=[LedgerEntry(date(2026, m, 1), 10_000, "credit") for m in range(1, 4)],
    )


def _rules(**changes) -> CreditorRules:
    values = dict(max_terms=3, max_payments=3, min_payment_cents=2_500,
                  max_token_pays=3, min_payment_tiers=[], even_pays=True,
                  is_ballooning_allowed=False, max_segments=1,
                  bank_fee_cents=0, program_fee_pct=.10)
    values.update(changes)
    return CreditorRules(**values)


def test_half_up_offer_rounding_and_latest_even_remainder():
    offer = Offer("Rounding", 10_001, 10_001, .5, date(2026, 1, 31))
    assert offer_total_cents(offer) == 5_001
    result = evaluate_offer(_client(), offer, _rules(program_fee_pct=0))
    assert result.feasible
    payments = [r.creditor_payment_cents for r in result.schedule]
    assert payments == sorted(payments)
    assert sum(payments) == 5_001


def test_program_fee_is_never_before_first_payment_and_balances_are_safe():
    offer = Offer("Fee", 18_000, 10_000, 1, date(2026, 1, 31))
    result = evaluate_offer(_client(), offer, _rules())
    assert result.feasible
    assert all(row.date >= date(2026, 1, 31) for row in result.schedule)
    assert all(row.balance_cents >= 0 for row in result.schedule)
    assert sum(row.program_fee_cents for row in result.schedule) == 1_000
    assert result.schedule[0].program_fee_cents == 1_000


def test_horizon_excludes_payment_dates_after_last_draft():
    offer = Offer("Late", 7_500, 7_500, 1, date(2026, 3, 31))
    result = evaluate_offer(_client(), offer, _rules(max_terms=1, max_payments=1, program_fee_pct=0))
    assert not result.feasible


def test_same_day_credit_precedes_debit_and_can_land_exactly_at_zero():
    client = Client(10_000, 31, date(2026, 1, 31), date(2026, 1, 31),
                    date(2025, 12, 31), 0,
                    [LedgerEntry(date(2026, 1, 31), 10_000, "credit")])
    offer = Offer("Same day", 10_000, 10_000, 1, date(2026, 1, 31))
    result = evaluate_offer(client, offer, _rules(max_terms=1, max_payments=1, program_fee_pct=0))
    assert result.feasible and result.schedule[-1].balance_cents == 0


def test_token_limit_and_segment_cap_are_respected():
    offer = Offer("Steps", 10_000, 10_000, 1, date(2026, 1, 31))
    result = evaluate_offer(
        _client(), offer,
        _rules(even_pays=False, max_token_pays=1, max_segments=2, program_fee_pct=0),
    )
    assert result.feasible
    payments = [row.creditor_payment_cents for row in result.schedule]
    assert sum(payment == 2_500 for payment in payments) <= 1
    assert len(set(payments)) <= 2


def test_fee_only_month_has_no_bank_fee():
    client = Client(10_000, 1, date(2026, 1, 1), date(2026, 2, 28),
                    date(2025, 12, 31), 0, [
                        LedgerEntry(date(2026, 1, 1), 10_000, "credit"),
                        LedgerEntry(date(2026, 2, 1), 10_000, "credit"),
                    ])
    offer = Offer("Fee only", 9_000, 10_000, 1, date(2026, 1, 31))
    result = evaluate_offer(client, offer, _rules(max_terms=1, max_payments=1,
                                                   bank_fee_cents=500, program_fee_pct=.2))
    assert result.feasible
    fee_only = [row for row in result.schedule if row.creditor_payment_cents == 0]
    assert fee_only and fee_only[0].bank_fee_cents == 0 and fee_only[0].program_fee_cents > 0


def test_guardrails_reject_excessive_funding():
    client = Client(1_000, 1, date(2026, 1, 1), date(2026, 1, 1),
                    date(2025, 12, 31), 0,
                    [LedgerEntry(date(2026, 1, 1), 1_000, "credit")])
    offer = Offer("Too large", 50_000, 50_000, 1, date(2026, 1, 31))
    result = evaluate_offer(client, offer, _rules(max_terms=1, max_payments=1, program_fee_pct=0))
    assert not result.feasible
    assert not result.additional_funds.lump_sum.within_guardrail
    assert not result.additional_funds.monthly_increment.within_guardrail
