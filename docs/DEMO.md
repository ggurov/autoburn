# Demo

Credential-free, local Git fixture, simulated subscriptions, accelerated clock.
Nothing here spends real allowance.

```sh
# optional isolation from real state:
export AUTOBURN_DATA=/tmp/autoburn-demo/data
export AUTOBURN_CONFIG=/tmp/autoburn-demo/config
autoburn init
autoburn demo setup     # seed a dashboard
autoburn demo run       # run all scenarios, write a report
autoburn demo advance --minutes 90
autoburn demo reset
autoburn serve          # view the seeded dashboard at 127.0.0.1:8765
```

`demo run` recreates its own data and prints one line per assertion. It writes
`/data/demo/report.md` and leaves the last scenario state in the dashboard.

## Scenarios

1. **Scheduler case** — 40 credits left, 12 forecast for you, 5 reserved,
   3 committed → 20 available. A 5-hour cap allows 6 credits now, so three
   2-credit jobs run; the other seven wait. If only one more window allows
   6 credits, 8 of the 20 stay unused. A single window expiring at 18:00 with
   four sequential 15-minute jobs and a 10-minute margin recommends a 16:50
   start.
2. **First wave and reset** — three jobs run under the 5-hour cap; the monthly
   balance drops to 34. Inside the pre-reset margin the scheduler refuses to
   start. Five minutes after reset, a fresh reading reopens exactly three more
   jobs.
3. **Two independent accounts** — `demo-1` and `demo-2` are independent
   logins with separate pools and separate headroom.
4. **Shared cap** — `demo-shared-a` and `demo-shared-b` share one pool. The
   plan reserves at most one job across the two accounts, and the pool is
   debited once.
5. **Interactive spike** — an imported foreground reading drops the headroom
   to zero and the next plan immediately shrinks.
6. **Interrupted run** — restart recovery marks a running job interrupted,
   keeps its reservation held, and refuses a blind rerun. `job resume`
   explicitly queues the same job.
7. **Empty backlog** — no explicit task and no idle prompt means no work.
8. **Reviewable result** — the simulator applies a fixture fix plus a
   regression test; the job stores a diff, checks (pass/fail/unrun), and a
   finding with file, line and evidence. Accepting it updates the
   per-subscription count.

## What is simulated

The simulator owns its meters, reset clock, interactive burn and harness. The
dashboard is the real FastAPI UI; the database is the real SQLite/WAL store;
jobs, reservations, artifacts and findings go through the production code
paths. `demo advance` moves the same virtual clock used by the scheduler.

Real providers are not called. Live adapters remain untested without the
subscriptions and credentials listed in [PROVIDERS.md](PROVIDERS.md).
