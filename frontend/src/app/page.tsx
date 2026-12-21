"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Activity, BarChart3, Bell, ChevronDown, CircleHelp, LayoutDashboard,
  Menu, Radio, RefreshCw, ShieldCheck, Signal, Wallet, Wifi, WifiOff
} from "lucide-react";

type Status = {
  mode?: string;
  paper_trading_enabled?: boolean;
  live_trading_enabled?: boolean;
  kill_switch_enabled?: boolean;
  paper_entries_paused?: boolean;
  kotak_connected?: boolean;
  paper_storage?: { durable?: boolean; orders?: number; fills?: number };
  market_feed?: { state?: string; subscribed_instruments?: number; stale?: boolean };
  market_history?: { symbols?: number; warm_symbols?: number; scanner_connected?: boolean };
};
type Portfolio = {
  positions?: Array<{ symbol: string; side: string; quantity: number; average_price: number; mark_price?: number | null; unrealized_pnl?: number }>;
  realized_pnl?: number;
  unrealized_pnl?: number;
  total_pnl?: number;
  live_execution_enabled?: boolean;
};

const nav = [
  { label: "Overview", icon: LayoutDashboard, active: true },
  { label: "Market Data", icon: Radio },
  { label: "Scanner", icon: Signal },
  { label: "Strategy Signals", icon: Activity },
  { label: "Paper Trading", icon: Wallet },
  { label: "Risk Management", icon: ShieldCheck },
];

function Metric({ label, value, note, icon: Icon }: { label: string; value: string; note: string; icon: typeof Activity }) {
  return <section className="rounded-xl border border-line bg-panel p-5 shadow-glow">
    <div className="flex items-center justify-between text-sm text-muted"><span>{label}</span><Icon size={18} /></div>
    <div className="mt-4 text-2xl font-semibold tracking-tight text-white">{value}</div>
    <div className="mt-2 text-xs text-muted">{note}</div>
  </section>;
}

function StatePill({ good, children }: { good: boolean; children: React.ReactNode }) {
  return <span className={`inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${good ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300" : "border-amber-500/30 bg-amber-500/10 text-amber-300"}`}>
    <span className={`h-1.5 w-1.5 rounded-full ${good ? "bg-emerald-400" : "bg-amber-400"}`} />{children}
  </span>;
}

export default function DashboardPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [health, setHealth] = useState("Checking");
  const [error, setError] = useState("");
  const [updated, setUpdated] = useState("");

  const refresh = useCallback(async () => {
    setError("");
    try {
      const [healthResponse, statusResponse, portfolioResponse] = await Promise.all([
        fetch("/api/health", { cache: "no-store" }),
        fetch("/api/status", { cache: "no-store" }),
        fetch("/api/paper/portfolio", { cache: "no-store" }),
      ]);
      if (!healthResponse.ok || !statusResponse.ok || !portfolioResponse.ok) {
        throw new Error("Backend responded with an error. Check that the VM-VMS API is running on port 8000.");
      }
      const [healthData, statusData, portfolioData] = await Promise.all([
        healthResponse.json(), statusResponse.json(), portfolioResponse.json()
      ]);
      setHealth(healthData.status === "ok" ? "Online" : "Unavailable");
      setStatus(statusData);
      setPortfolio(portfolioData);
      setUpdated(new Date().toLocaleTimeString());
    } catch (e) {
      setHealth("Offline");
      setError(e instanceof Error ? e.message : "Unable to connect to VM-VMS backend.");
    }
  }, []);

  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 15000); return () => window.clearInterval(timer); }, [refresh]);

  const connected = Boolean(status?.kotak_connected);
  const feedRunning = status?.market_feed?.state === "running";
  const positions = portfolio?.positions ?? [];

  return <main className="min-h-screen bg-canvas">
    <aside className="fixed inset-y-0 left-0 z-20 hidden w-64 border-r border-line bg-[#090F1A] px-5 py-6 lg:block">
      <div className="flex items-center gap-3 px-2">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-500/15 text-accent"><BarChart3 size={22} /></div>
        <div><div className="text-lg font-bold tracking-wide text-white">VM-VMS</div><div className="text-[10px] tracking-[.22em] text-muted">RESEARCH TERMINAL</div></div>
      </div>
      <div className="mt-10 px-3 text-[10px] font-semibold uppercase tracking-[.2em] text-slate-500">Workspace</div>
      <nav className="mt-3 space-y-1">{nav.map(({ label, icon: Icon, active }) =>
        <div key={label} className={`flex items-center gap-3 rounded-lg px-3 py-3 text-sm ${active ? "border border-blue-400/20 bg-blue-500/10 text-blue-200" : "text-slate-400"}`}>
          <Icon size={17} />{label}{label === "Overview" && <span className="ml-auto h-1.5 w-1.5 rounded-full bg-blue-400" />}
        </div>)}</nav>
      <div className="absolute bottom-6 left-5 right-5 rounded-xl border border-line bg-panel p-4">
        <div className="flex items-center gap-2 text-xs font-semibold text-emerald-300"><ShieldCheck size={15} /> PAPER-ONLY SAFETY</div>
        <p className="mt-2 text-xs leading-5 text-muted">Live broker order execution is disabled by the backend.</p>
      </div>
    </aside>

    <div className="lg:pl-64">
      <header className="sticky top-0 z-10 flex h-[72px] items-center justify-between border-b border-line bg-canvas/90 px-5 backdrop-blur-xl md:px-8">
        <div className="flex items-center gap-3"><button className="text-muted lg:hidden" aria-label="Open navigation"><Menu size={20} /></button><div><div className="text-sm font-semibold text-white">Overview</div><div className="text-xs text-muted">Volatility Momentum Scanner & First-Pullback Engine</div></div></div>
        <div className="flex items-center gap-3"><StatePill good={health === "Online"}>{health === "Online" ? "API ONLINE" : health.toUpperCase()}</StatePill><button onClick={() => void refresh()} className="rounded-lg border border-line p-2 text-muted hover:text-white" aria-label="Refresh dashboard"><RefreshCw size={16} /></button><div className="hidden items-center gap-2 border-l border-line pl-3 text-xs text-muted sm:flex"><Bell size={16} /><CircleHelp size={16} /></div></div>
      </header>

      <div className="mx-auto max-w-[1500px] space-y-6 p-5 md:p-8">
        <section className="flex flex-col justify-between gap-4 md:flex-row md:items-end">
          <div><div className="text-sm text-muted">VM Wealth · Trading Systems</div><h1 className="mt-1 text-2xl font-semibold tracking-tight text-white md:text-3xl">Market overview</h1><p className="mt-2 text-sm text-muted">System state, market connectivity and paper portfolio at a glance.</p></div>
          <div className="flex flex-wrap items-center gap-2"><StatePill good={status?.mode === "PAPER"}>MODE: {status?.mode ?? "—"}</StatePill><StatePill good={!status?.live_trading_enabled}>LIVE EXECUTION: DISABLED</StatePill></div>
        </section>

        {error && <div role="alert" className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-sm text-rose-200">{error}</div>}

        <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Metric label="Paper portfolio P&L" value={portfolio ? `₹${(portfolio.total_pnl ?? 0).toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : "—"} note="Realized + unrealized · simulated fills only" icon={Wallet} />
          <Metric label="Open paper positions" value={String(positions.length)} note="Derived from confirmed paper fills" icon={BarChart3} />
          <Metric label="Market data feed" value={feedRunning ? "Running" : "Stopped"} note={`${status?.market_feed?.subscribed_instruments ?? 0} subscribed instruments`} icon={Radio} />
          <Metric label="History warm-up" value={`${status?.market_history?.warm_symbols ?? 0} / ${status?.market_history?.symbols ?? 0}`} note="Symbols with 201 completed candles" icon={Activity} />
        </section>

        <section className="grid gap-5 xl:grid-cols-[1.35fr_.85fr]">
          <div className="rounded-xl border border-line bg-panel">
            <div className="flex items-center justify-between border-b border-line px-5 py-4"><div><h2 className="font-semibold text-white">System health</h2><p className="mt-1 text-xs text-muted">Live status from VM-VMS backend</p></div><span className="text-xs text-muted">Updated {updated || "—"}</span></div>
            <div className="divide-y divide-line">
              {[
                ["Backend API", health, health === "Online"],
                ["Kotak Neo session", connected ? "Connected" : "Not connected", connected],
                ["Kotak SFeed", status?.market_feed?.state ?? "Unknown", feedRunning],
                ["Paper order storage", status?.paper_storage?.durable ? "SQLite durable" : "Unavailable", Boolean(status?.paper_storage?.durable)],
                ["Entry control", status?.paper_entries_paused ? "Paused (safe default)" : "Not paused", Boolean(status?.paper_entries_paused)],
                ["Global kill switch", status?.kill_switch_enabled ? "Enabled" : "Disabled", Boolean(status?.kill_switch_enabled)],
              ].map(([name, value, good]) => <div key={String(name)} className="flex items-center justify-between gap-4 px-5 py-3.5"><span className="text-sm text-slate-300">{name}</span><StatePill good={Boolean(good)}>{String(value)}</StatePill></div>)}
            </div>
          </div>

          <div className="rounded-xl border border-line bg-panel p-5">
            <div className="flex items-center gap-2"><ShieldCheck className="text-emerald-300" size={18} /><h2 className="font-semibold text-white">Execution safeguards</h2></div>
            <div className="mt-5 space-y-4">
              {[["Trading mode", "PAPER"], ["Live trading", "Disabled"], ["Live order adapter", "Disabled"], ["Manual order API", "Disabled"], ["Unauthenticated resume", "Disabled"], ["Signal confirmation", "Completed 5-minute candles only"]].map(([k,v]) => <div key={k} className="flex items-center justify-between gap-3 text-sm"><span className="text-muted">{k}</span><span className="text-right text-slate-200">{v}</span></div>)}
            </div>
            <div className="mt-5 rounded-lg border border-emerald-500/20 bg-emerald-500/5 p-3 text-xs leading-5 text-emerald-200">This screen is read-only. Backend risk controls remain authoritative; the dashboard cannot enable live execution.</div>
          </div>
        </section>

        <section className="rounded-xl border border-line bg-panel">
          <div className="flex items-center justify-between border-b border-line px-5 py-4"><div><h2 className="font-semibold text-white">Paper positions</h2><p className="mt-1 text-xs text-muted">Positions rebuilt from durable simulated fills</p></div><span className="text-xs text-muted">{positions.length} positions</span></div>
          {positions.length ? <div className="overflow-x-auto"><table className="w-full min-w-[650px] text-left text-sm"><thead className="text-xs text-muted"><tr>{["Instrument","Side","Quantity","Average price","Mark price","Unrealized P&L"].map(x=><th key={x} className="px-5 py-3 font-medium">{x}</th>)}</tr></thead><tbody className="divide-y divide-line">{positions.map((p,i)=><tr key={p.symbol+i}><td className="px-5 py-4 font-medium text-white">{p.symbol}</td><td className="px-5 py-4">{p.side}</td><td className="px-5 py-4">{p.quantity}</td><td className="px-5 py-4">₹{p.average_price.toFixed(2)}</td><td className="px-5 py-4">{p.mark_price == null ? "—" : `₹${p.mark_price.toFixed(2)}`}</td><td className="px-5 py-4">{p.unrealized_pnl == null ? "—" : `₹${p.unrealized_pnl.toFixed(2)}`}</td></tr>)}</tbody></table></div> : <div className="px-5 py-10 text-center"><div className="mx-auto flex h-10 w-10 items-center justify-center rounded-full bg-slate-800 text-muted"><Wallet size={18}/></div><p className="mt-3 text-sm text-slate-300">No open paper positions</p><p className="mt-1 text-xs text-muted">Positions appear after confirmed simulated fills are recorded.</p></div>}
        </section>

        <footer className="flex flex-col justify-between gap-2 border-t border-line py-4 text-xs text-muted sm:flex-row"><span>VM-VMS 1.0 · Research and paper-trading environment</span><span>Last refresh: {updated || "Not yet connected"} · Auto-refresh: 15 seconds</span></footer>
      </div>
    </div>
  </main>;
}