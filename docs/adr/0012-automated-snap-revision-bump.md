# ADR-0012: Automated Snap Revision Bump, Gated by the Integration Suite

**Status:** Proposed — **contains an unresolved spike, see §6**
**Date:** 2026-12-02
**Related:** [ADR-0010: The Snap Revision Is Charm Policy](0010-snap-revision-is-charm-policy.md),
[ADR-0002: Tech Stack and Repository Architecture](0002-tech-stack-and-repo-architecture.md),
[snap-constraints §1.4](../snap-constraints.md)

---

## 1. Context

[ADR-0010](0010-snap-revision-is-charm-policy.md) made the snap revision charm
policy: `SNAP_REVISIONS` pins one revision per architecture, the snap is held
against auto-refresh, and drift is reverted. Its §4 bump ritual is manual, and
its own Negative consequences name the cost: *"The bump ritual can be
forgotten; nothing in-machine detects a stale pin."* Security fixes in the
workload reach users only when someone remembers to bump.

Issue #12 asked for actions to check for and apply a new revision. An action
that refreshes the snap is reverted by the next reconcile (ADR-0010 §4,
revision drift → `InstallSnap`), so the operator chose instead to automate the
ritual itself: detect a new `latest/stable` revision daily, bump the pins, and
release to `latest/edge` when the evidence says the revision works.

Facts that constrain the design:

- **The publisher is unproven and unofficial** (snap-constraints §1). Whatever
  it releases to `latest/stable` is untrusted input.
- **Revisions move silently, per architecture, at different times**
  (snap-constraints §1.4). The two architectures are routinely out of step.
- **The fast gates cannot see the snap.** `lint`, `static` and `unit` never
  install it; a broken revision passes all three.
- **Only the integration suite exercises the workload**, including
  `test_the_installed_revision_is_the_one_pinned_for_this_architecture`
  (equality against the map) in `tests/integration/test_lifecycle.py`.
- **`publish.yaml` already releases every merge to `main` to `latest/edge`**,
  both architectures together; promotion beyond `edge` is the manual
  `promote.yaml`.
- **Events caused by `GITHUB_TOKEN` trigger no workflows**: a PR it opens runs
  no `ci.yaml`, and a merge it makes runs no `publish.yaml`.

## 2. Approaches

### A. Keep the manual ritual

**Pros**
- A human reads every launcher diff.

**Cons**
- The status quo's failure: the bump happens when someone remembers.

### B. A dependency bot (Renovate custom datasource)

**Pros**
- No workflow to own; PRs and grouping come for free.

**Cons**
- The snap store is not a Renovate datasource; a custom one still needs the
  per-architecture query, and none of the ritual's checks (version parity,
  `bin/` identity, the `logs` slot) fit its model. The hard part stays ours.

### C. Automated bump, auto-merged on the fast gates

**Pros**
- Simple: the PR's existing required checks decide.

**Cons**
- **Rejected.** Those checks cannot see the snap, so this merges any revision
  the publisher ships. A green check that cannot observe the change is not
  evidence (rule 6, applied to CI).

### D. Automated bump, auto-merged only on the integration suite on both architectures

**Pros**
- The merge decision rests on the only evidence that observes the workload,
  on each architecture actually pinned.
- Auto-merge lands only on `latest/edge`; promotion stays a human gesture.

**Cons**
- A workflow, a script and a GitHub App to own; long, flaky-prone runs.

### E. Automated bump, PR only — a human merges

**Pros**
- No auto-merge trust problem at all.

**Cons**
- Reintroduces the human in the loop that A fails on, at a lower cost. Kept as
  the **fallback** when D's preconditions do not hold (§4.5, §6).

## 3. Recommendation

**D.** The deciding factor is that auto-merge is only as trustworthy as the
check it waits on, and the integration suite is the only one that installs the
revision. The human checkpoint ADR-0010 placed on the bump moves to the
promotion from `edge`, which is where it protects users.

## 4. Design

### 4.1 Detect (daily, and on demand)

`.github/workflows/snap-bump.yaml`, on `schedule` (daily) and
`workflow_dispatch`. A script queries the store exactly as ADR-0010 §4 does —
one `channel-map` request filtered on `(track, risk) == ("latest", "stable")`
and read per `architecture` — and compares against `SNAP_REVISIONS`, parsed
from its line in `src/pihole_state.py`. The comparison is
by **revision**, never by version string. No change → the run ends.

### 4.2 The ritual, automated

For the candidate pair, the script downloads both revisions and checks:

1. **Version parity** — both architectures report the same version string.
2. **`bin/` identical across architectures**, by extraction and diff.
3. **The `logs` content slot is present and read-only** in `meta/snap.yaml`
   (its absence is silent at runtime — ADR-0010 §4 step 2).

**Out-of-step architectures.** If only one architecture moved, or the version
strings differ, the run waits — unless the newer release is older than 72
hours by the store's own `released-at`, in which case it opens a
`needs-review` PR. The store timestamp keeps this stateless.

### 4.3 The pull request

On a candidate that passed §4.2, the workflow rewrites the `SNAP_REVISIONS`
line, pushes branch `snap-bump/<amd64-rev>-<arm64-rev>` and opens a PR with a
**GitHub App** token (so `ci.yaml` runs on it), labelled `snap-bump`. The
branch name makes the run idempotent: an existing branch for the pair ends the
run. A newer pair closes any older open `snap-bump` PR as superseded.

### 4.4 The gate

Jobs in the same workflow run, one per architecture (`ubuntu-24.04`,
`ubuntu-24.04-arm`): `concierge prepare -p machine`, `charmcraft pack` from the
bump branch, then `tox -e integration` (everything but the `dhcp` marker). With
`CI` set, a missing `CHARM_PATH` **fails** instead of skipping — otherwise a
broken pack step yields a suite of skips that exits green. The merge job posts
the run's link on the PR once both architectures are green (§4.5); a failed
gate posts nothing — the failed run is the notification.

### 4.5 Merge and release

If the gate is green on both architectures and §4.2 passed, the workflow
enables auto-merge (squash) with the App token; GitHub merges once the branch
protection's required checks (`lint`, `static`, `unit`) pass. The merge is a
push to `main` by the App, so the existing `publish.yaml` releases both
architectures to `latest/edge`. This workflow neither packs for release nor
uploads.

Anything less than a full pass — a failed gate on either architecture, a
`needs-review` candidate — leaves the PR open without auto-merge, and the
workflow run fails so the maintainer is notified. That is approach E as the
degraded mode.

### 4.6 One-time prerequisites

A GitHub App installed on the repository with `contents: write` and
`pull-requests: write`, its id and private key as repository secrets; "Allow
auto-merge" enabled; branch protection on `main` requiring the `ci.yaml`
checks. No new Charmhub credential: `publish.yaml` keeps `CHARMCRAFT_AUTH`.

## 5. Future Work (Out of Scope)

- **A read-only `check-snap-update` action** (issue #12's first half) — no
  longer needed for detection; worth adding only if operators of a deployed
  unit ask to see the store state themselves. Trigger: that request.
- **Running the integration suite on every PR** — this ADR runs it only for
  bumps. Trigger: a regression the fast gates missed reaching `edge`.

## 6. Open spike

| Question | Evidence so far | Decides |
|---|---|---|
| Does `concierge prepare -p machine` bootstrap a Juju LXD controller on a hosted **arm64** runner, and does the suite pass there? | No public precedent found. But this repo's `publish.yaml` already runs LXD containers on `ubuntu-24.04-arm`, including a 26.04 build container that installs a snap (`build-snaps: [astral-uv]`), and its arm64 output is on `latest/edge`. On amd64, the same concierge setup on hosted runners is the pattern of `canonical/operator` and `canonical/jubilant`. **NOT VERIFIED** for a Juju bootstrap on arm64. | Whether auto-merge can require both architectures, or arm64 degrades to E |
| Does the suite finish inside a hosted job's 6-hour limit, within the runners' 14 GB disk floor? | Each test module is a deployment with up to 900 s of gravity bootstrap. **NOT VERIFIED.** | The job timeout, and whether the gate needs a subset |

Answered by the workflow's first `workflow_dispatch` run on both architectures,
before the schedule is enabled. This ADR cannot move to Accepted until both rows
are answered and recorded here.

## 7. Consequences

### Positive

- A new upstream revision reaches `latest/edge` within a day, without anyone
  remembering a ritual — closing the gap ADR-0010's Negative consequences named.
- The ritual's checks run every time, identically, instead of when a human has
  the patience.
- The integration suite finally runs in CI, which also gives future changes a
  path to use it.

### Negative

- **A workflow, a script, and a GitHub App to own** — CI code with real
  permissions (`contents: write`) and its own failure modes.
- **Long, flake-prone gate runs.** A flaky integration test now blocks bumps;
  a test that flakes *green* would let a bad revision reach `edge`.
- **The ritual's human reading of `bin/` is gone** for passing bumps — the
  diff is recorded in the PR, but nothing forces anyone to read it before
  `edge`. The promotion gesture is the remaining human check.
- **Manual per-bump checks recorded elsewhere are bypassed** unless they
  become tests — for example BACKLOG's "re-check the `dns.dnssec` workaround
  whenever the snap bumps FTL".
- **`latest/edge` users get whatever passed the suite**, on the publisher's
  schedule rather than ours.
