# Settlement Feasibility & Fee Engine — Take-home

Welcome, and thanks for taking the time. The full problem is in
[`ASSIGNMENT.md`](./ASSIGNMENT.md). This README is just orientation.

## The task in one line

Given a client's escrow account, a settlement offer, and a creditor's rules,
decide whether the offer is affordable (and schedule it, collecting our fee as
early as allowed) or — if not — compute the minimum extra funding needed.

## Setup

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

## Layout

```
hiring_takehome/
├── ASSIGNMENT.md            # full specification — read this
├── feasibility/
│   ├── models.py            # data models, JSON loaders, date/EOM helpers (provided)
│   └── engine.py            # >>> implement evaluate_offer here <<< (+ Result shape)
├── cases/                   # four example cases (client.json / offer.json / creditor_rules.json)
│   ├── case1_feasible_even
│   ├── case2_infeasible_minima
│   ├── case3_balloon
│   └── case4_tiers
├── tests/
│   ├── test_smoke.py        # scaffolding sanity tests (pass out of the box)
│   └── test_cases.py        # example expectations — make these pass, then add your own
├── run.py                   # python run.py cases/<case>
└── requirements.txt
```

## Run

```bash
# evaluate a single case (prints the Result as JSON)
python run.py cases/case1_feasible_even

# tests
pytest -q
```

Out of the box, `tests/test_smoke.py` passes and `tests/test_cases.py` fails —
the latter is your target. Go beyond those four cases with your own tests.

## What to submit

Your implementation, your tests, and a short README section describing:
- your approach and the alternatives you considered,
- **your interpretation of the payment shapes** (even / staircase / balloon — we
  left these loosely defined on purpose),
- assumptions you made, and known edge cases / limitations.

Budget ~5–6 hours. Prefer a correct, well-tested core over breadth. When in
doubt, write down your assumption and keep going.

## Implementation notes

The engine enumerates every allowed payment count and the canonical, most
front-loaded shape for each permitted step placement. It simulates the actual
dated ledger (credits before debits), rather than treating drafts and payments as
matching monthly pairs. For each viable candidate, program fees are allocated at
the earliest cadence date that can support them without making the balance
negative before the next chance to collect a fee. The candidate with the
lexicographically earliest fee collection wins.

Payment totals and fees use explicit decimal `ROUND_HALF_UP` rounding. Future
ledger entries are immutable; only entries strictly after `as_of_date` enter the
simulation.

### Shapes

* `even` distributes remainder cents onto the latest payments.
* `balloon` uses the applicable floor for every payment before the last and puts
  the remaining creditor total into the final payment.
* `staircase` uses contiguous constant levels. For each possible placement of up
  to `max_segments` levels, earlier levels are held at their floor and the last
  level receives the exact remainder. This is the least-early-payment version of
  that placement, matching the fee-front-loading objective. Token payments are a
  prefix because payments are non-decreasing, so positions after
  `max_token_pays` have a floor of one cent above the base minimum.

For an infeasible case, the minimum extra amounts are found by binary search over
the same solver. A lump sum is placed at the earliest future account event (a
draft, committed ledger entry, or first payment date), because earlier money is
weakly more useful; a monthly increment applies to every scheduled draft after
`as_of_date`. If there are no future drafts, the lump is reported on `as_of_date`
and an increment cannot add useful funds.

The supplied starter JSON retains the old `current_balance_cents` offer spelling;
the loader accepts it for compatibility, while new inputs should use
`creditor_balance_cents`.

### Alternatives and limits

I considered selecting a fixed number of payments or always using an equal split.
Both discard the stated fee-timing objective, so the implementation instead
evaluates every permitted count and payment-level boundary. It does not use a
floating-point optimizer: cents, date ordering, and guardrails stay exact and
auditable with integer simulation.

The staircase search deliberately evaluates the canonical front-loaded schedule
for each contiguous segment placement: each earlier level is its lowest legal
level and the last level receives the remainder. This is sufficient for the
chosen objective, but it is not intended as a general-purpose optimizer for
secondary objectives such as minimizing the final payment. Inputs with no valid
payment count (for example, an offer below binding floors or a first payment past
the horizon) are structurally impossible; additional funds cannot cure them and
are reported as rejected.
