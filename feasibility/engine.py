"""Candidate implementation goes here.

Implement ``evaluate_offer`` so that it satisfies the rules in ASSIGNMENT.md and
the example expectations in tests/test_cases.py. The dataclasses below define the
required OUTPUT shape (see ASSIGNMENT.md "Output"). You may add helpers, modules,
or rewrite internals freely, but keep ``evaluate_offer``'s signature and the
serialized shape of ``Result`` (so the runner and tests work).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import combinations

from feasibility.models import (Client, CreditorRules, Offer, default_first_payment_date,
                                monthly_payment_dates, offer_total_cents, program_fee_cents)


@dataclass
class ScheduleRow:
    date: date
    creditor_payment_cents: int
    program_fee_cents: int
    bank_fee_cents: int
    balance_cents: int


@dataclass
class FundsOption:
    amount_cents: int
    within_guardrail: bool
    reason: str
    # lump-sum only:
    date: date | None = None
    # monthly-increment only:
    num_drafts: int | None = None


@dataclass
class AdditionalFunds:
    lump_sum: FundsOption
    monthly_increment: FundsOption


@dataclass
class Result:
    feasible: bool
    # One of "even", "staircase", or "balloon" — the shape your solution produced
    # (driven by the creditor flags). None when infeasible.
    pay_shape_used: str | None = None
    schedule: list[ScheduleRow] | None = None
    additional_funds: AdditionalFunds | None = None

    def to_dict(self) -> dict:
        out: dict = {"feasible": self.feasible, "pay_shape_used": self.pay_shape_used}
        out["schedule"] = (
            [
                {
                    "date": r.date.isoformat(),
                    "creditor_payment_cents": r.creditor_payment_cents,
                    "program_fee_cents": r.program_fee_cents,
                    "bank_fee_cents": r.bank_fee_cents,
                    "balance_cents": r.balance_cents,
                }
                for r in self.schedule
            ]
            if self.schedule is not None
            else None
        )
        if self.additional_funds is None:
            out["additional_funds"] = None
        else:
            def opt(o: FundsOption) -> dict:
                d = {
                    "amount_cents": o.amount_cents,
                    "within_guardrail": o.within_guardrail,
                    "reason": o.reason,
                }
                if o.date is not None:
                    d["date"] = o.date.isoformat()
                if o.num_drafts is not None:
                    d["num_drafts"] = o.num_drafts
                return d

            out["additional_funds"] = {
                "lump_sum": opt(self.additional_funds.lump_sum),
                "monthly_increment": opt(self.additional_funds.monthly_increment),
            }
        return out


def evaluate_offer(client: Client, offer: Offer, rules: CreditorRules) -> Result:
    """Evaluate a single offer. See ASSIGNMENT.md for the full specification.

    Return a Result with feasible=True and a schedule when the offer fits, or
    feasible=False with additional_funds (minimum lump sum AND minimum monthly
    increment) when it does not.
    """
    candidates = _candidates(client, offer, rules)
    if not candidates:
        reason = "no valid payment schedule fits the creditor rules and horizon"
        return Result(False, None, None, AdditionalFunds(
            FundsOption(0, False, reason, date=client.as_of_date),
            FundsOption(0, False, reason, num_drafts=len(_future_drafts(client))),
        ))
    best = _best(client, offer, rules, candidates, {})
    if best is not None:
        return Result(True, best[0], best[1])

    # A lump at the earliest future account event is weakly more useful than a
    # later lump.  This is usually the first draft, but a committed debit can
    # occur before it.
    future_drafts = _future_drafts(client)
    first_payment = offer.first_payment_date or default_first_payment_date(client)
    future_events = future_drafts + [
        entry.date for entry in client.ledger
        if client.as_of_date < entry.date <= client.last_draft_date
    ]
    if client.as_of_date < first_payment <= client.last_draft_date:
        future_events.append(first_payment)
    lump_date = min(future_events) if future_events else client.as_of_date
    def possible_lump(amount: int) -> bool:
        return _best(client, offer, rules, candidates, {lump_date: amount}) is not None
    lump = _minimum(possible_lump)

    n = len(future_drafts)
    if n == 0:
        return Result(False, None, None, AdditionalFunds(
            FundsOption(lump, lump <= _half_up(0.65 * offer_total_cents(offer)),
                        "" if lump <= _half_up(0.65 * offer_total_cents(offer)) else "exceeds 65% of offer total", date=lump_date),
            FundsOption(0, False, "no future drafts can receive a monthly increment", num_drafts=0),
        ))
    def possible_increment(amount: int) -> bool:
        return _best(client, offer, rules, candidates, {d: amount for d in future_drafts}) is not None
    increment = _minimum(possible_increment)
    lump_limit = _half_up(0.65 * offer_total_cents(offer))
    increment_limit = max(10000, _half_up(.40 * client.draft_amount_cents))
    return Result(False, None, None, AdditionalFunds(
        FundsOption(lump, lump <= lump_limit,
                    "" if lump <= lump_limit else "exceeds 65% of offer total", date=lump_date),
        FundsOption(increment, increment <= increment_limit,
                    "" if increment <= increment_limit else "exceeds 40% / $100 guardrail", num_drafts=n),
    ))


def _half_up(value: float) -> int:
    from decimal import Decimal, ROUND_HALF_UP
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _future_drafts(client: Client) -> list[date]:
    """Draft dates are identified by the stated schedule, not ledger labels."""
    dates: list[date] = []
    d = client.first_draft_date
    i = 0
    while d <= client.last_draft_date:
        if d > client.as_of_date:
            dates.append(d)
        i += 1
        # preserve the specified draft day in the same way as monthly cadence
        d = monthly_payment_dates(client.first_draft_date, i + 1)[-1]
    return dates


def _floors(k: int, rules: CreditorRules) -> list[int]:
    answer = []
    for pos in range(1, k + 1):
        floor = rules.min_payment_cents
        if pos > rules.max_token_pays:
            floor = max(floor, rules.min_payment_cents + 1)
        for start, amount in rules.min_payment_tiers:
            if pos >= start:
                floor = max(floor, amount)
        answer.append(floor)
    return answer


def _candidates(client: Client, offer: Offer, rules: CreditorRules) -> list[tuple[str, list[date], list[int]]]:
    total = offer_total_cents(offer)
    start = offer.first_payment_date or default_first_payment_date(client)
    cap = min(rules.max_terms, rules.max_payments)
    out: list[tuple[str, list[date], list[int]]] = []
    for k in range(1, cap + 1):
        dates = monthly_payment_dates(start, k)
        if dates[-1] > client.last_draft_date:
            break
        floors = _floors(k, rules)
        if total < sum(floors):
            continue
        if rules.even_pays:
            q, rem = divmod(total, k)
            pays = [q] * (k - rem) + [q + 1] * rem
            if all(p >= f for p, f in zip(pays, floors)):
                out.append(("even", dates, pays))
        elif rules.is_ballooning_allowed:
            pays = floors[:-1] + [total - sum(floors[:-1])]
            if pays[-1] >= floors[-1] and (k == 1 or pays[-1] >= pays[-2]):
                out.append(("balloon", dates, pays))
        else:
            out.extend(("staircase", dates, p) for p in _staircases(total, floors, rules.max_segments))
    return out


def _staircases(total: int, floors: list[int], max_segments: int) -> list[list[int]]:
    """Generate canonical, front-loaded constant-level staircases.

    For each placement of up to ``max_segments`` contiguous levels, earlier
    levels sit at their required floor and the final level receives the exact
    remainder.  This is the lexicographically smallest schedule for that step
    placement, which is the one compatible with front-loading fees.
    """
    k = len(floors)
    found: set[tuple[int, ...]] = set()
    for levels in range(1, min(max_segments, k) + 1):
        for cuts in combinations(range(1, k), levels - 1):
            bounds = (0,) + cuts + (k,)
            vals: list[int] = []
            used = 0
            valid = True
            for group in range(levels):
                a, b = bounds[group], bounds[group + 1]
                width = b - a
                if group == levels - 1:
                    remainder = total - used
                    if remainder % width:
                        valid = False; break
                    value = remainder // width
                else:
                    value = max(floors[a:b])
                    used += value * width
                if value < max(floors[a:b]) or (vals and value <= vals[-1]):
                    valid = False; break
                vals.append(value)
            if valid:
                pays = tuple(v for g, v in enumerate(vals) for v in [v] * (bounds[g + 1] - bounds[g]))
                if sum(pays) == total:
                    found.add(pays)
    return [list(p) for p in found]


def _best(client: Client, offer: Offer, rules: CreditorRules,
          candidates: list[tuple[str, list[date], list[int]]], extras: dict[date, int]):
    best = None
    for shape, dates, pays in candidates:
        computed = _simulate(client, offer, rules, dates, pays, extras)
        if computed is None:
            continue
        rows, fee_vector = computed
        key = (fee_vector, tuple(-p for p in pays), -len(pays))
        if best is None or key > best[2]:
            best = (shape, rows, key)
    return best


def _simulate(client: Client, offer: Offer, rules: CreditorRules, payment_dates: list[date],
              payments: list[int], extras: dict[date, int]):
    """Allocate fees greedily at cadence dates while preserving every balance."""
    horizon = client.last_draft_date
    fee_total = program_fee_cents(offer, rules)
    fee_dates = []
    i = 0
    start = payment_dates[0]
    while True:
        d = monthly_payment_dates(start, i + 1)[-1]
        if d > horizon:
            break
        fee_dates.append(d); i += 1
    credits: dict[date, int] = {}
    debits: dict[date, int] = {}
    for e in client.ledger:
        if e.date > client.as_of_date and e.date <= horizon:
            (credits if e.type == "credit" else debits)[e.date] = (credits if e.type == "credit" else debits).get(e.date, 0) + e.amount_cents
    for d, amount in extras.items():
        if client.as_of_date < d <= horizon:
            credits[d] = credits.get(d, 0) + amount
    for d, p in zip(payment_dates, payments):
        debits[d] = debits.get(d, 0) + p + rules.bank_fee_cents
    all_dates = sorted(set(credits) | set(debits) | set(fee_dates))
    # baseline account after fixed entries and creditor debits
    balance = client.current_balance_cents
    base: list[int] = []
    for d in all_dates:
        balance += credits.get(d, 0)
        balance -= debits.get(d, 0)
        base.append(balance)
    if any(b < 0 for b in base):
        return None
    index = {d: n for n, d in enumerate(all_dates)}
    fees: dict[date, int] = {}
    paid = 0
    previous_fees = 0
    for n, d in enumerate(fee_dates):
        here, following = index[d], index[fee_dates[n + 1]] if n + 1 < len(fee_dates) else len(all_dates)
        capacity = min(base[here:following]) - previous_fees
        amount = max(0, min(fee_total - paid, capacity))
        fees[d] = amount
        paid += amount; previous_fees += amount
    if paid != fee_total:
        return None
    running = client.current_balance_cents
    rows: list[ScheduleRow] = []
    pay_by_date = dict(zip(payment_dates, payments))
    for d in all_dates:
        running += credits.get(d, 0)
        running -= debits.get(d, 0) + fees.get(d, 0)
        if running < 0:
            return None
        if d in pay_by_date or fees.get(d, 0):
            rows.append(ScheduleRow(d, pay_by_date.get(d, 0), fees.get(d, 0),
                                    rules.bank_fee_cents if d in pay_by_date else 0, running))
    return rows, tuple(fees.get(d, 0) for d in fee_dates)


def _minimum(predicate) -> int:
    if predicate(0):
        return 0
    high = 1
    while not predicate(high):
        high *= 2
    low = 0
    while low + 1 < high:
        mid = (low + high) // 2
        if predicate(mid): high = mid
        else: low = mid
    return high
