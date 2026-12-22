# VM-VMS Execution Release Audit

Audit date: 2026-12-22  
Audited base: `feature/operator-session-auth` (PRs #14 and #15 merged)  
Release target: authenticated manual PAPER orders first; strategy PAPER automation second.  
Non-goal: enabling Kotak Neo live order placement.

## Executive decision

**Not ready to accept or submit orders from the dashboard.** The repository contains several strong building blocks, but the authentication, dashboard, risk-state, and execution components are not yet joined into one protected application workflow. Keep every order-entry control locked until the release gates below pass.

PR #15's CI run completed successfully (VM-VMS CI, run 477). This confirms that commit's configured checks passed; it does not validate an end-to-end order workflow because no such workflow exists yet.

## Current architecture findings

### 1. Operator authentication

- Password hashing and signed, expiring HMAC sessions with CSRF binding exist in `backend/app/security/operator_auth.py`.
- Login, session-check, and logout routes exist in `backend/app/security/operator_auth_api.py`; missing or invalid auth configuration fails closed.
- The login API is local-client-only and its allowed Host/Origin checks are tied to the backend request origin. The current split frontend/backend development setup (Next.js on port 3000 and FastAPI on port 8000) needs an explicit trusted-origin design before the browser login flow can work reliably.
- Login throttling is process-local. It does not coordinate across multiple workers or restarts.
- No shared authenticated-operator dependency is currently applied to order, strategy mutation, or other privileged dashboard actions.
- The dashboard has no operator login/session state or CSRF-aware request helper.

**Required:** explicit trusted frontend origins, secure cookie deployment assumptions, shared authentication/CSRF dependency, bounded distributed or persistent throttling for multi-worker deployment, and tests covering every protected route.

### 2. Manual order ticket

- The dashboard ticket is a local review-only preview. Its submit button is deliberately disabled.
- The ticket currently collects instrument, side, quantity, and limit price, but does not collect a protective stop and target.
- `POST /api/paper/orders` deliberately rejects direct order creation.
- No authenticated manual paper-order submission endpoint exists.

**Required:** server-side validation of instrument identity, side, quantity, limit, stop, target, quote freshness, and a unique client intent ID; explicit human confirmation; server-derived risk sizing; durable audit; and an idempotent order result.

### 3. Paper execution building blocks

- `PaperSignalExecutionService` coordinates durable paper plans, the SQLite order/fill/intent stores, simulated fills, protective exits, and restart recovery.
- `PaperExecutionGateway` routes MANUAL and STRATEGY commands through the same paper service and risk interfaces. Both permissions default OFF.
- These components are not instantiated or connected to the FastAPI application lifecycle.
- The existing paper broker is simulated only. It has no live network/broker capability. Simulated fills are explicit operations, not evidence of a real market fill.
- The service's recovery path pauses entries on unresolved durable state; preserve this behavior.

**Required:** one application-scoped composition root, startup reconciliation, fail-closed readiness, and integration tests using the same SQLite database and service instances as the API.

### 4. Risk management and loss accounting

- `assess_trade` validates direction, stop/target geometry, reward/risk, risk per trade, daily loss capacity, max open positions, max consecutive losses, and whole-lot sizing.
- The scanner's current risk-context provider intentionally raises in signal-only mode.
- There is no durable, verified source for the current consecutive-loss count connected to the order path. A dashboard-provided loss count or a guessed value is not acceptable.
- Current portfolio P&L is reconstructed from confirmed simulated fills, but this alone does not provide a trustworthy closed-trade loss-streak ledger.
- Strategy settings contain user-configured equity and loss limits; those values must not be treated as a substitute for verified current account state.

**Required:** persist closed-trade outcomes and daily risk snapshots; define how partial exits, fees, slippage, overnight positions, and day rollover affect realized P&L and consecutive losses; reject orders whenever this state is missing, stale, or unreconciled.

### 5. Strategy scanner and automatic execution

- The scanner and signal lifecycle currently produce signal/readiness information only.
- Strategy configuration reports automatic execution unavailable; scanner status and signal responses report zero orders placed.
- The signal preview endpoint is read-only, returns no quantity, and states risk sizing is unavailable.
- The strategy execution permission must remain OFF until the full paper order lifecycle and completed-candle protective-exit processing are integrated and tested.

**Required:** signal -> validation -> fresh quote -> risk decision -> durable plan -> shared gateway -> simulated broker -> fill/exit lifecycle, with a unique signal idempotency key and no order on stale/disconnected feed.

### 6. Kill switch, pause/resume, and order safety

- `GLOBAL_KILL_SWITCH` defaults ON and pauses paper entries at startup.
- The paper resume endpoint currently rejects requests. Do not remove this guard as a shortcut.
- The kill switch must block new entries while leaving protective management and reconciliation of existing paper positions operational.
- An ambiguous timeout or process restart must trigger durable intent/order reconciliation before any retry; never blindly resubmit.

**Required:** authenticated, CSRF-protected operator controls; two-step confirmation for any pause-state change; audit every state transition; verify kill-switch state in the execution service itself, not only in the UI.

### 7. Broker boundary

- Kotak integration is currently market-data/authentication functionality. The live order adapter is fail-closed and is not part of the paper gateway.
- Application configuration rejects live trading flags and non-PAPER mode.
- No part of the paper-order release should import, call, or enable Kotak order-placement methods.

**Required for any future live release:** separate project/release approval, broker order adapter conformance, exchange/instrument mapping, order and trade reconciliation, timeout/duplicate handling, broker-side protective-order behavior, operational kill switch, and compliance review. This audit does not authorize live execution.

## Release sequence

1. **Protected application session:** trusted-origin configuration for the actual frontend/backend topology; login UI; cookie + CSRF-aware API client; shared server-side auth dependency; protect privileged routes; tests for unauthenticated, expired, wrong-origin, missing-CSRF, and valid-session cases.
2. **Risk-state ledger:** durable closed-trade outcomes, daily loss and consecutive-loss accounting, day rollover rules, reconciliation, and fail-closed risk-context provider.
3. **Application execution composition:** one startup-managed paper service/gateway; startup reconciliation; readiness endpoint; ensure kill switch is enforced in service and gateway.
4. **Authenticated manual paper order:** add protective stop/target fields; server-side fresh quote and instrument validation; explicit confirmation; risk-derived quantity; idempotent submission; append-only operator audit; test duplicate requests and restart recovery.
5. **Protective lifecycle:** verify partial fills, stop/target exits, fees/cost assumptions, and restart recovery against durable state.
6. **Strategy paper automation:** only after manual paper path passes; keep source permission OFF by default; require fresh completed candles, scanner readiness, signal lifecycle, and same gateway/risk service.
7. **Release verification:** backend tests, frontend typecheck/build, API integration tests, CI, security review, and a paper-only operational acceptance checklist.

## Hard release gates

- [ ] Authenticated operator session is enforced server-side for every privileged action.
- [ ] Frontend origin and CSRF checks match the actual deployment topology.
- [ ] Risk context is durable, reconciled, and derived server-side.
- [ ] Risk sizing is server-derived; client quantity cannot exceed approval.
- [ ] Kill switch blocks all new entries at the service/gateway boundary.
- [ ] Duplicate requests are idempotent across retries and restarts.
- [ ] Paper orders, fills, plans, and protective exits reconcile after restart.
- [ ] Manual order requires explicit human confirmation.
- [ ] Strategy execution is independently disabled until its own release gate passes.
- [ ] No live Kotak order API is reachable from the paper workflow.
- [ ] Backend tests and frontend build/typecheck pass on the release commit.

## Current operator-facing status

- Mode: PAPER only.
- Global kill switch: ON by default.
- Manual order submission: LOCKED.
- Strategy auto-order submission: LOCKED.
- Kotak live order placement: DISABLED.
- PR #15 authentication CI: PASS (configured workflow run 477).
- End-to-end order workflow: NOT IMPLEMENTED / NOT VERIFIED.
