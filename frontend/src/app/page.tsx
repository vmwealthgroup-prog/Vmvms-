"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, AlertTriangle, BarChart3, Bell, BookOpen, Bot, CandlestickChart,
  ChevronDown, CircleDollarSign, Clock3, Command, Database, Gauge, History,
  LayoutDashboard, ListChecks, LockKeyhole, Menu, PauseCircle, PlayCircle,
  Radio, RefreshCw, Search, Settings2, Shield, ShieldCheck, Signal, Wallet,
  Wifi, WifiOff, X
} from "lucide-react";

type Status = {
  mode?: string; live_trading_enabled?: boolean; live_order_adapter_enabled?: boolean;
  kill_switch_enabled?: boolean; paper_entries_paused?: boolean; manual_order_api_enabled?: boolean;
  kotak_connected?: boolean;
  paper_storage?: { durable?: boolean; orders?: number; fills?: number };
  market_feed?: { state?: string; subscribed_instruments?: number; stale?: boolean };
  market_history?: { symbols?: number; warm_symbols?: number; minimum_warmup_candles?: number; scanner_connected?: boolean };
};
type Position = { symbol: string; side: string; quantity: number; average_price: number; mark_price?: number | null; unrealized_pnl?: number };
type Portfolio = { positions?: Position[]; realized_pnl?: number; unrealized_pnl?: number; total_pnl?: number };
type Order = { symbol?: string; side?: string; quantity?: number; status?: string; average_price?: number; created_at?: string };
type Tab = "Trade History" | "Open Orders" | "PnL Tracker" | "Audit Log";

const navGroups = [
  { title: "Workspace", items: [{ label: "VM-VMS Agent", icon: Bot }, { label: "Trade", icon: CandlestickChart }, { label: "Markets", icon: BarChart3 }, { label: "Analytics", icon: Activity }] },
  { title: "Automation", items: [{ label: "Strategy", icon: Signal }, { label: "Risk Guard", icon: ShieldCheck }, { label: "Backtest", icon: Gauge }] },
  { title: "Account", items: [{ label: "Portfolio", icon: Wallet }, { label: "History", icon: History }, { label: "Settings", icon: Settings2 }] },
];

function StatusDot({ good, children }: { good: boolean; children: React.ReactNode }) {
  return <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[11px] text-slate-400"><i className={`h-1.5 w-1.5 rounded-full ${good ? "bg-emerald-400 shadow-[0_0_8px_#34d399]" : "bg-amber-400"}`} />{children}</span>;
}
function PanelTitle({ title, sub }: { title: string; sub?: string }) {
  return <div className="border-b border-[#1b3030] px-4 py-3"><div className="text-[13px] font-semibold text-slate-100">{title}</div>{sub && <div className="mt-1 text-[10px] text-slate-500">{sub}</div>}</div>;
}
function Stat({ label, value, tone = "text-slate-100" }: { label: string; value: string; tone?: string }) {
  return <div className="rounded-lg border border-[#1b3030] bg-[#0c1918] p-3"><div className="text-[10px] text-slate-500">{label}</div><div className={`mt-1 text-lg font-semibold tabular-nums ${tone}`}>{value}</div></div>;
}

export default function DashboardPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [apiOnline, setApiOnline] = useState(false);
  const [updated, setUpdated] = useState("");
  const [error, setError] = useState("");
  const [activeNav, setActiveNav] = useState("VM-VMS Agent");
  const [activeTab, setActiveTab] = useState<Tab>("Trade History");
  const [centerTab, setCenterTab] = useState("Auto Trade Pipeline");
  const [rightTab, setRightTab] = useState("Executor");
  const [mobileNav, setMobileNav] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [h, s, p, o] = await Promise.all([
        fetch("/api/health", { cache: "no-store" }),
        fetch("/api/status", { cache: "no-store" }),
        fetch("/api/paper/portfolio", { cache: "no-store" }),
        fetch("/api/paper/orders", { cache: "no-store" }),
      ]);
      if (!h.ok || !s.ok || !p.ok) throw new Error("API request failed");
      const [hd, sd, pd] = await Promise.all([h.json(), s.json(), p.json()]);
      setApiOnline(hd.status === "ok"); setStatus(sd); setPortfolio(pd);
      if (o.ok) { const od = await o.json(); setOrders(Array.isArray(od) ? od : (od.orders ?? od.items ?? [])); }
      setUpdated(new Date().toLocaleTimeString());
      setError("");
    } catch (e) { setApiOnline(false); setError(e instanceof Error ? e.message : "Backend unavailable"); }
  }, []);

  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 10000); return () => window.clearInterval(timer); }, [refresh]);

  const positions = portfolio?.positions ?? [];
  const feedLive = status?.market_feed?.state === "running" && !status.market_feed.stale;
  const pipeline = useMemo(() => [
    { name: "kotak-market-feed", detail: "Read-only SFeed · market ticks and completed candles", icon: Radio, state: status?.market_feed?.state ?? "Offline", active: feedLive },
    { name: "candle-history", detail: "Validated 5-minute candles · 201-bar warm-up", icon: Database, state: `${status?.market_history?.warm_symbols ?? 0} warm`, active: (status?.market_history?.warm_symbols ?? 0) > 0 },
    { name: "indicator-engine", detail: "VWAP · EMA 9/20 · ATR · time-slot RVOL", icon: Activity, state: "Ready for data", active: false },
    { name: "signal-scorer", detail: "Momentum · first pullback · completed candle confirmation", icon: Signal, state: "Not connected", active: false },
    { name: "risk-guard", detail: "Position sizing · daily loss · exposure limits", icon: ShieldCheck, state: "Fail-closed", active: true },
    { name: "paper-executor", detail: "SQLite journal · simulated fills only", icon: Wallet, state: status?.paper_storage?.durable ? "Durable" : "Unavailable", active: Boolean(status?.paper_storage?.durable) },
  ], [status, feedLive]);

  return <main className="h-screen min-h-[620px] overflow-hidden bg-[#07100f] text-slate-200">
    <header className="flex h-[58px] items-center justify-between border-b border-[#203431] bg-[#0a1514] px-4">
      <div className="flex min-w-0 items-center gap-3">
        <button onClick={() => setMobileNav(!mobileNav)} className="text-slate-400 lg:hidden" aria-label="Toggle menu"><Menu size={18}/></button>
        <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-orange-500/70 text-orange-400"><Activity size={18}/></div>
        <div className="text-[15px] font-bold tracking-wide text-white">VM-VMS <span className="text-[10px] font-normal text-slate-500">1.0</span></div>
        <span className="hidden text-[11px] text-slate-600 sm:inline">×</span><span className="hidden text-[11px] text-slate-400 sm:inline">NSE Cash + Index Options</span>
        <div className="ml-3 hidden items-center gap-5 border-l border-[#203431] pl-5 xl:flex">
          <div><div className="text-[9px] text-slate-500">NIFTY 50</div><div className="text-[12px] font-semibold text-slate-300">—</div></div>
          <div><div className="text-[9px] text-slate-500">BANK NIFTY</div><div className="text-[12px] font-semibold text-slate-300">—</div></div>
          <div><div className="text-[9px] text-slate-500">MARKET FEED</div><div className="text-[12px] font-semibold text-slate-300">{feedLive ? "CONNECTED" : "OFFLINE"}</div></div>
        </div>
      </div>
      <div className="flex items-center gap-3">
        <span className="rounded-md bg-orange-500 px-3 py-1 text-[10px] font-bold tracking-wide text-[#1a1007]">PAPER MODE</span>
        <div className="hidden items-center gap-4 md:flex"><StatusDot good={apiOnline}>API {apiOnline ? "ONLINE" : "OFFLINE"}</StatusDot><StatusDot good={feedLive}>KOTAK {feedLive ? "SFEED LIVE" : "FEED IDLE"}</StatusDot><StatusDot good={Boolean(status?.kill_switch_enabled)}>KILL SWITCH {status?.kill_switch_enabled ? "ON" : "OFF"}</StatusDot></div>
        <button onClick={() => void refresh()} className="rounded-md border border-[#29413c] p-2 text-slate-400 hover:text-white" title="Refresh status"><RefreshCw size={14}/></button>
      </div>
    </header>

    <div className="flex h-[calc(100vh-80px)] min-h-0">
      <aside className={`${mobileNav ? "fixed inset-y-[58px] left-0 z-30 flex w-56 shadow-2xl" : "hidden"} w-[164px] shrink-0 flex-col border-r border-[#203431] bg-[#0a1514] px-2 py-5 lg:flex`}>
        {navGroups.map(group => <div key={group.title} className="mb-5">
          <div className="mb-2 px-2 text-[9px] font-bold uppercase tracking-[.18em] text-slate-600">{group.title}</div>
          {group.items.map(({ label, icon: Icon }) => <button key={label} onClick={() => { setActiveNav(label); setMobileNav(false); }} className={`mb-1 flex w-full items-center gap-2 rounded-md px-2 py-2.5 text-left text-[11px] ${activeNav === label ? "border border-orange-500/20 bg-[#182321] text-orange-300" : "text-slate-400 hover:bg-[#12201e] hover:text-slate-200"}`}><Icon size={14}/>{label}{label === "VM-VMS Agent" && <span className="ml-auto rounded bg-orange-500 px-1 text-[8px] font-bold text-black">Paper</span>}</button>)}
        </div>)}
        <div className="mt-auto rounded-md border border-[#1b3330] bg-[#0d1b19] p-3">
          <div className="text-[10px] text-slate-500">Risk Score</div><div className="mt-2 h-1 rounded bg-[#263c37]"><div className="h-1 w-[12%] rounded bg-emerald-400"/></div><div className="mt-1 text-right text-[9px] text-slate-500">12/100</div>
          <div className="mt-2 text-[10px]">Live execution: <b className="text-emerald-400">DISABLED</b></div>
        </div>
      </aside>

      <section className="grid min-w-0 flex-1 grid-cols-1 grid-rows-[minmax(0,1fr)_150px] lg:grid-cols-[minmax(360px,1.12fr)_minmax(270px,.9fr)_minmax(245px,.72fr)]">
        <div className="flex min-h-0 min-w-0 flex-col border-r border-[#203431]">
          <div className="flex h-10 shrink-0 items-center gap-5 border-b border-[#203431] px-4 text-[11px]">
            {["Auto Trade Pipeline", "Strategy Logic"].map(t => <button key={t} onClick={() => setCenterTab(t)} className={`h-full border-b-2 ${centerTab === t ? "border-orange-500 text-white" : "border-transparent text-slate-500"}`}>{t}</button>)}
          </div>
          <div className="flex items-center justify-between px-4 py-3"><div className="text-[12px] text-slate-300">vm-vms research agent v1.0</div><div className="flex gap-2"><button onClick={() => void refresh()} className="rounded-md bg-[#182725] px-3 py-2 text-[10px] hover:bg-[#233632]">Refresh</button><span className="rounded-md bg-orange-500 px-3 py-2 text-[10px] font-semibold text-[#1c1007]">↻ Refresh Status</span></div></div>
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto px-3 pb-4">
            {centerTab === "Auto Trade Pipeline" ? pipeline.map(({ name, detail, icon: Icon, state, active }) => <div key={name} className="flex items-center gap-3 rounded-lg border border-[#25413b] bg-[#0c1c19] px-3 py-3">
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-[#172b26] text-emerald-300"><Icon size={16}/></div>
              <div className="min-w-0 flex-1"><div className="text-[12px] font-semibold text-slate-100">{name}</div><div className="mt-1 truncate text-[10px] text-slate-500">{detail}</div></div>
              <span className={`rounded px-2 py-1 text-[9px] ${active ? "bg-emerald-500/10 text-emerald-300" : "bg-[#1c2b29] text-slate-500"}`}>{state}</span>
            </div>) : <div className="rounded-lg border border-[#25413b] bg-[#0c1c19] p-4 text-[11px] leading-6 text-slate-400">Strategy: Volatility momentum + relative volume + first pullback. Confirmation uses completed 5-minute candles only. The live scanner scheduler is not connected yet, so no active signal is generated by this dashboard.</div>}
            {error && <div className="rounded-md border border-rose-500/30 bg-rose-500/10 p-3 text-[10px] text-rose-200"><AlertTriangle className="mr-1 inline" size={13}/>{error}</div>}
          </div>
        </div>

        <div className="flex min-h-0 min-w-0 flex-col border-r border-[#203431]">
          <div className="flex h-10 shrink-0 items-center gap-5 border-b border-[#203431] px-4 text-[11px]"><button className="h-full border-b-2 border-orange-500 text-white">Signals</button><button className="text-slate-500" onClick={() => setActiveTab("Open Orders")}>Order Book</button></div>
          <div className="flex items-center justify-between px-4 py-3"><span className="text-[11px] text-slate-300">Momentum · VWAP · EMA · Volume</span><span className="text-[9px] text-slate-500">{updated || "—"}</span></div>
          <div className="grid grid-cols-[1.1fr_.8fr_.8fr_.7fr] border-b border-[#203431] px-4 py-2 text-[9px] uppercase tracking-wider text-slate-500"><span>Signal</span><span>Value</span><span>Strength</span><span>Action</span></div>
          <div className="flex flex-1 flex-col items-center justify-center px-5 text-center">
            <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-[#10211e] text-slate-500"><Signal size={18}/></div>
            <div className="text-[12px] text-slate-300">Scanner not connected</div>
            <div className="mt-1 max-w-[230px] text-[10px] leading-5 text-slate-500">Signal generation is disabled until validated market-quality inputs and the continuous scanner are connected.</div>
            <span className="mt-3 rounded bg-[#1b2926] px-2 py-1 text-[9px] text-amber-300">WAITING FOR DATA</span>
          </div>
          <div className="border-t border-[#203431] px-4 py-3"><div className="mb-2 text-[9px] uppercase tracking-widest text-slate-500">Watchlist / Subscribed instruments</div><div className="flex items-center justify-between text-[11px]"><span className="flex items-center gap-2 text-slate-300"><i className="h-1.5 w-1.5 rounded-full bg-amber-400"/>Selected Kotak instruments</span><span className="text-slate-400">{status?.market_feed?.subscribed_instruments ?? 0}</span></div></div>
        </div>

        <div className="flex min-h-0 min-w-0 flex-col">
          <div className="flex h-10 shrink-0 items-center gap-5 border-b border-[#203431] px-4 text-[11px]"><button onClick={() => setRightTab("Executor")} className={`h-full border-b-2 ${rightTab === "Executor" ? "border-orange-500 text-white" : "border-transparent text-slate-500"}`}>Executor</button><button onClick={() => setRightTab("Risk")} className={`h-full border-b-2 ${rightTab === "Risk" ? "border-orange-500 text-white" : "border-transparent text-slate-500"}`}>Risk</button></div>
          <div className="min-h-0 flex-1 overflow-y-auto p-3">
            {rightTab === "Executor" ? <>
              <div className="grid grid-cols-2 gap-2"><Stat label="Session P&L" value={`₹${(portfolio?.total_pnl ?? 0).toFixed(2)}`} tone={(portfolio?.total_pnl ?? 0) >= 0 ? "text-emerald-400" : "text-rose-400"}/><Stat label="Trades / Fills" value={String(status?.paper_storage?.fills ?? 0)} tone="text-orange-400"/><Stat label="Win Rate" value="—"/><Stat label="Max Drawdown" value="—" tone="text-rose-400"/></div>
              <div className="mb-2 mt-5 text-[9px] uppercase tracking-widest text-slate-500">Position Config</div>
              {[[ "Open positions", String(positions.length) ], ["Entry mode", "Paper only"], ["Order storage", status?.paper_storage?.durable ? "SQLite durable" : "Unavailable"], ["Entry control", status?.paper_entries_paused ? "Paused" : "Check backend"]].map(([k,v]) => <div key={k} className="mb-1.5 flex justify-between rounded-md border border-[#1c302c] bg-[#0d1a18] px-3 py-2.5 text-[10px]"><span className="text-slate-500">{k}</span><b className="text-slate-200">{v}</b></div>)}
              <div className="mt-4 rounded-md border border-emerald-500/20 bg-emerald-500/5 p-3 text-[10px] leading-5 text-emerald-200"><LockKeyhole className="mr-1 inline" size={12}/>Live execution DISABLED. Dashboard controls cannot submit broker orders.</div>
            </> : <>
              <div className="grid grid-cols-2 gap-2"><Stat label="Daily realized P&L" value={`₹${(portfolio?.realized_pnl ?? 0).toFixed(2)}`}/><Stat label="Unrealized P&L" value={`₹${(portfolio?.unrealized_pnl ?? 0).toFixed(2)}`}/></div>
              <div className="mb-2 mt-5 text-[9px] uppercase tracking-widest text-slate-500">Backend risk controls</div>
              {[[ "Global kill switch", status?.kill_switch_enabled ? "ENABLED" : "CHECK" ], ["New paper entries", status?.paper_entries_paused ? "PAUSED" : "NOT PAUSED"], ["Live order adapter", "DISABLED"], ["Manual order endpoint", "DISABLED"], ["Signal timeframe", "5 MIN · CLOSED BAR"]].map(([k,v]) => <div key={k} className="mb-1.5 flex justify-between rounded-md border border-[#1c302c] bg-[#0d1a18] px-3 py-2.5 text-[10px]"><span className="text-slate-500">{k}</span><b className="text-emerald-300">{v}</b></div>)}
            </>}
          </div>
        </div>

        <div className="col-span-1 flex min-h-0 flex-col border-t border-[#203431] lg:col-span-3">
          <div className="flex h-10 shrink-0 items-center gap-5 border-b border-[#203431] px-4 text-[11px]">{(["Trade History", "Open Orders", "PnL Tracker", "Audit Log"] as Tab[]).map(t => <button key={t} onClick={() => setActiveTab(t)} className={`h-full border-b-2 ${activeTab === t ? "border-orange-500 text-white" : "border-transparent text-slate-500"}`}>{t}</button>)}</div>
          <div className="grid grid-cols-[1.1fr_.7fr_.7fr_.7fr_.8fr] border-b border-[#203431] px-4 py-2 text-[9px] uppercase tracking-wider text-slate-500"><span>Time / Instrument</span><span>Side</span><span>Price</span><span>Quantity</span><span>Status / P&L</span></div>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-2">
            {activeTab === "Open Orders" && orders.length > 0 ? orders.map((order,i)=><div key={`${order.symbol ?? "order"}-${order.created_at ?? i}-${i}`} className="grid grid-cols-[1.1fr_.7fr_.7fr_.7fr_.8fr] border-b border-[#172824] py-2 text-[10px]"><span className="text-slate-200">{order.symbol ?? "—"}<span className="ml-2 text-[9px] text-slate-500">{order.created_at ? new Date(order.created_at).toLocaleTimeString() : ""}</span></span><span>{order.side ?? "—"}</span><span>{typeof order.average_price === "number" ? `₹${order.average_price.toFixed(2)}` : "—"}</span><span>{order.quantity ?? "—"}</span><span className="text-orange-300">{order.status ?? "Unknown"}</span></div>) : activeTab === "Trade History" && positions.length > 0 ? positions.map((p,i)=><div key={p.symbol+i} className="grid grid-cols-[1.1fr_.7fr_.7fr_.7fr_.8fr] border-b border-[#172824] py-2 text-[10px]"><span className="text-slate-200">{p.symbol}</span><span>{p.side}</span><span>₹{p.average_price.toFixed(2)}</span><span>{p.quantity}</span><span className="text-emerald-300">Open paper</span></div>) : <div className="py-3 text-[10px] text-slate-500">{activeTab === "Open Orders" ? "No paper orders returned by the backend." : activeTab === "PnL Tracker" ? `Realized ₹${(portfolio?.realized_pnl ?? 0).toFixed(2)} · Unrealized ₹${(portfolio?.unrealized_pnl ?? 0).toFixed(2)} · Total ₹${(portfolio?.total_pnl ?? 0).toFixed(2)}` : activeTab === "Audit Log" ? "Audit events will appear here when the backend exposes the audit query endpoint." : "No paper trades recorded by the backend yet."}</div>}
          </div>
        </div>
      </section>
    </div>
    <footer className="flex h-[22px] items-center justify-between border-t border-[#203431] bg-[#091412] px-3 text-[9px] text-slate-500"><div className="flex items-center gap-4"><StatusDot good={apiOnline}>Paper API {apiOnline ? "Online" : "Offline"}</StatusDot><span>VM-VMS · NSE / NFO</span><span>Feed: {feedLive ? "Kotak Neo SFeed" : "Not connected"}</span></div><div className="hidden items-center gap-4 sm:flex"><span>No real funds at risk</span><span>Strategy: Volatility Momentum</span><span>Updated {updated || "—"}</span></div></footer>
  </main>;
}
