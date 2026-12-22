# Durable paper risk ledger

SQLitePaperRiskLedger stores immutable, fully closed paper-trade outcomes. It
derives current trading-day realized P&L and the consecutive loss streak from
persisted outcomes, so both survive process restarts.

## Outcome contract

- Record exactly one outcome after the complete trade lifecycle is flat.
- Do not record individual fills, partial exits, open positions, or order events.
- gross_pnl is the realized price P&L for the completed trade.
- Supply commissions, taxes, fees, and other execution costs in fees and
  other_costs; the ledger calculates net_pnl = gross_pnl - fees - other_costs.
- Use a stable trade ID. Identical retries are idempotent; conflicting reuse is rejected.
- Timestamps must be timezone-aware. The default trading timezone is
  Asia/Kolkata; the trading day is calculated using that timezone's midnight.
- A profitable or zero-net closed trade resets the consecutive-loss streak.

## Current release boundary

This module is a durable ledger primitive, not yet connected to the live paper
position-close lifecycle or the order gateway. The caller must not synthesize
outcomes from partial fills. Until lifecycle reconciliation is integrated and
tested, the existing order path must continue to fail closed when a durable
risk context is unavailable. This change does not enable paper order APIs,
paper resume, strategy auto-orders, or any live Kotak execution.
