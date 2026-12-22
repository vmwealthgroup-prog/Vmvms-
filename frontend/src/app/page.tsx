"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity, AlertTriangle, ArrowDownToLine, ArrowUpRight, BarChart3, Check,
  ChevronDown, CircleHelp, Clock3, Database, KeyRound, LockKeyhole, Radio,
  RefreshCw, Search, ShieldCheck, Signal, Unplug, Wifi, WifiOff, X,
} from "lucide-react";

type FeedStatus = {
  state?: string; connected?: boolean; stale?: boolean;
  subscribed_instruments?: number; last_message_at?: string | null;
  last_candle_at?: string | null; last_error_type?: string | null;
};
type ApiStatus = {
  mode?: string; paper_trading_enabled?: boolean; live_trading_enabled?: boolean;
  live_order_adapter_enabled?: boolean; kill_switch_enabled?: boolean;
  paper_entries_paused?: boolean; kotak_connected?: boolean;
  paper_storage?: { durable?: boolean; orders?: number; fills?: number };
  market_feed?: FeedStatus;
  market_history?: { symbols?: number; warm_symbols?: number; minimum_warmup_candles?: number; scanner_connected?: boolean };
};
type Instrument = {
  key: string; symbol: string; exchange: string; kind: string;
  underlying?: string | null; expiry?: string | null; strike?: number | null;
  right?: string | null; lot_size?: number; tick_size?: number;
};
type Quote = {
  symbol: string; last_price?: number; ltp?: number; close?: number;
  change?: number; change_percent?: number; volume?: number;
};
type MarketTick = {
  symbol: string; timestamp: string; ltp: number; cumulative_volume: number;
};
type CandleSymbol = { symbol: string; candles: number; warm: boolean; latest_candle_at?: string | null };
type Portfolio = {
  positions?: { symbol: string; side: string; quantity: number; average_price: number; mark_price?: number | null; unrealized_pnl?: number }[];
  realized_pnl?: number; unrealized_pnl?: number; total_pnl?: number;
};
type PaperOrder = {
  order_id?: string; symbol?: string; side?: string; quantity?: number;
  limit_price?: number | null; status?: string; filled_quantity?: number;
  average_fill_price?: number | null;
};
type Toast = { kind: "success" | "error" | "info"; message: string };

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000").replace(/\\/$/, "");

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const csrf = typeof window !== "undefined" ? window.sessionStorage.getItem("vm_operator_csrf") : null;
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(csrf && !["GET", "HEAD", "OPTIONS"].includes(method) ? { "X-CSRF-Token": csrf } : {}),
      ...(init?.headers ?? {}),
    },
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return data as T;
}
function money(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 })
    : "—";
}
function time(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleTimeString("en-IN");
}
function StatusPill({ good, children }: { good: boolean; children: React.ReactNode }) {
  return <span className={`inline-flex items-center gap-2 rounded-full border px-2.5 py-1 text-[10px] font-medium ${good ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-300" : "border-amber-500/25 bg-amber-500/10 text-amber-300"}`}><i className={`h-1.5 w-1.5 rounded-full ${good ? "bg-emerald-400" : "bg-amber-400"}`} />{children}</span>;
}
function Section({ title, subtitle, action, children }: { title: string; subtitle?: string; action?: React.ReactNode; children: React.ReactNode }) {
  return <section className="overflow-hidden rounded-xl border border-[#203632] bg-[#0b1716]">
    <div className="flex items-center justify-between gap-3 border-b border-[#203632] px-4 py-3">
      <div><h2 className="text-[13px] font-semibold text-slate-100">{title}</h2>{subtitle && <p className="mt-1 text-[10px] text-slate-500">{subtitle}</p>}</div>
      {action}
    </div>
    {children}
  </section>;
}
function Metric({ label, value, note, accent = "text-slate-100" }: { label: string; value: string; note?: string; accent?: string }) {
  return <div className="rounded-xl border border-[#203632] bg-[#0b1716] px-4 py-3">
    <div className="text-[10px] uppercase tracking-[.12em] text-slate-500">{label}</div>
    <div className={`mt-2 text-xl font-semibold tabular-nums ${accent}`}>{value}</div>
    {note && <div className="mt-1 text-[10px] text-slate-500">{note}</div>}
  </div>;
}

export default function DashboardPage() {
  const [status, setStatus] = useState<ApiStatus | null>(null);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [orders, setOrders] = useState<PaperOrder[]>([]);
  const [history, setHistory] = useState<CandleSymbol[]>([]);
  const [apiOnline, setApiOnline] = useState(false);
  const [lastRefresh, setLastRefresh] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const [toast, setToast] = useState<Toast | null>(null);
  const [operatorAuthenticated, setOperatorAuthenticated] = useState(false);
  const [operatorPassword, setOperatorPassword] = useState("");
  const [operatorBusy, setOperatorBusy] = useState(false);

  const [consumerKey, setConsumerKey] = useState("");
  const [mobile, setMobile] = useState("");
  const [ucc, setUcc] = useState("");
  const [totp, setTotp] = useState("");
  const [mpin, setMpin] = useState("");
  const [loginPending, setLoginPending] = useState(false);

  const [instrumentQuery, setInstrumentQuery] = useState("NIFTY");
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [quotes, setQuotes] = useState<Quote[]>([]);
  const [liveTicks, setLiveTicks] = useState<Record<string, MarketTick>>({});
  const [tickStreamState, setTickStreamState] = useState<"disconnected" | "connecting" | "streaming" | "error">("disconnected");
  const [activeTable, setActiveTable] = useState<"positions" | "orders">("positions");

  const [instrumentType, setInstrumentType] = useState<"STOCK" | "INDEX" | "INDEX_OPTIONS">("INDEX");
  const [strategyName, setStrategyName] = useState("momentum_pullback");
  const [executionMode, setExecutionMode] = useState<"PAPER" | "BROKER">("PAPER");
  const [timeframe, setTimeframe] = useState("5m");
  const [tradeQuantity, setTradeQuantity] = useState("1");
  const [stopLossPct, setStopLossPct] = useState("1");
  const [targetMultiple, setTargetMultiple] = useState("2");
  const [trailingStop, setTrailingStop] = useState(true);
  const [startTime, setStartTime] = useState("09:30");
  const [endTime, setEndTime] = useState("15:00");
  const [dailyLossLimit, setDailyLossLimit] = useState("1000");
  const [maxOpenPositions, setMaxOpenPositions] = useState("2");
  const [strategySaved, setStrategySaved] = useState(false);
  const [autoTradeEnabled, setAutoTradeEnabled] = useState(false);
  const [autoTradeAvailable, setAutoTradeAvailable] = useState(false);
  const [manualSide, setManualSide] = useState<"BUY" | "SELL">("BUY");
  const [manualQuantity, setManualQuantity] = useState("1");
  const [manualLimitPrice, setManualLimitPrice] = useState("");
  const [manualReviewOpen, setManualReviewOpen] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [health, state, book, orderBook, candleState] = await Promise.all([
        api<{ status: string }>("/api/health"),
        api<ApiStatus>("/api/status"),
        api<Portfolio>("/api/paper/portfolio"),
        api<PaperOrder[]>("/api/paper/orders"),
        api<{ symbols?: CandleSymbol[] }>("/api/market-data/history/status"),
      ]);
      setApiOnline(health.status === "ok");
      setStatus(state);
      setPortfolio(book);
      setOrders(Array.isArray(orderBook) ? orderBook : []);
      setHistory(candleState.symbols ?? []);
      setLastRefresh(new Date().toISOString());
    } catch {
      setApiOnline(false);
    }
  }, []);

  useEffect(() => {
    const csrf = window.sessionStorage.getItem("vm_operator_csrf");
    if (csrf) {
      api<{ authenticated: boolean }>("/api/auth/me")
        .then(result => setOperatorAuthenticated(result.authenticated === true))
        .catch(() => {
          window.sessionStorage.removeItem("vm_operator_csrf");
          setOperatorAuthenticated(false);
        });
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    if (!feed?.connected) {
      setTickStreamState("disconnected");
      return;
    }
    let active = true;
    let socket: WebSocket | null = null;
    let retryTimer: number | undefined;
    const connect = () => {
      if (!active) return;
      setTickStreamState("connecting");
      const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(`${scheme}//${window.location.hostname}:8000/ws/market-ticks`);
      socket.onopen = () => { if (active) setTickStreamState("streaming"); };
      socket.onmessage = event => {
        if (!active) return;
        try {
          const tick = JSON.parse(event.data) as MarketTick;
          if (!tick.symbol || !Number.isFinite(tick.ltp)) return;
          setLiveTicks(current => ({ ...current, [tick.symbol]: tick }));
        } catch { /* Ignore malformed frames without interrupting the stream. */ }
      };
      socket.onerror = () => { if (active) setTickStreamState("error"); };
      socket.onclose = () => {
        if (!active) return;
        setTickStreamState("connecting");
        retryTimer = window.setTimeout(connect, 1000);
      };
    };
    connect();
    return () => {
      active = false;
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
      socket?.close();
    };
  }, [status?.market_feed?.connected]);

  useEffect(() => {
    let active = true;
    api<{ config?: Record<string, unknown> | null; auto_trade_available?: boolean }>("/api/strategy/config")
      .then(result => {
        if (!active || !result.config) return;
        setAutoTradeAvailable(result.auto_trade_available === true);
        const config = result.config;
        if (typeof config.instrument_type === "string") setInstrumentType(config.instrument_type as typeof instrumentType);
        if (typeof config.instrument_key === "string") setSelectedKeys([config.instrument_key]);
        if (typeof config.strategy === "string") setStrategyName(config.strategy);
        if (typeof config.quantity === "number") setTradeQuantity(String(config.quantity));
        if (typeof config.stop_loss_pct === "number") setStopLossPct(String(config.stop_loss_pct));
        if (typeof config.target_r_multiple === "number") setTargetMultiple(String(config.target_r_multiple));
        if (typeof config.trailing_stop_enabled === "boolean") setTrailingStop(config.trailing_stop_enabled);
        if (typeof config.trading_start === "string") setStartTime(config.trading_start);
        if (typeof config.trading_end === "string") setEndTime(config.trading_end);
        if (typeof config.max_daily_loss_rupees === "number") setDailyLossLimit(String(config.max_daily_loss_rupees));
        if (typeof config.max_open_positions === "number") setMaxOpenPositions(String(config.max_open_positions));
        setAutoTradeEnabled(config.auto_trade_enabled === true);
        setExecutionMode("PAPER");
        setStrategySaved(true);
      })
      .catch(() => undefined);
    return () => { active = false; };
  }, []);

  const notify = (kind: Toast["kind"], message: string) => setToast({ kind, message });

  const operatorLogin = async () => {
    setOperatorBusy(true);
    try {
      const result = await api<{ authenticated: boolean; csrf_token: string }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password: operatorPassword }),
      });
      window.sessionStorage.setItem("vm_operator_csrf", result.csrf_token);
      setOperatorAuthenticated(true);
      setOperatorPassword("");
      notify("success", "Operator session authenticated.");
    } catch (error) {
      notify("error", error instanceof Error ? error.message : "Operator login failed.");
    } finally {
      setOperatorBusy(false);
    }
  };

  const operatorLogout = async () => {
    setOperatorBusy(true);
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch (error) {
      notify("error", error instanceof Error ? error.message : "Logout failed.");
    } finally {
      window.sessionStorage.removeItem("vm_operator_csrf");
      setOperatorAuthenticated(false);
      setOperatorBusy(false);
    }
  };
  const run = async (key: string, action: () => Promise<void>) => {
    setBusy(key);
    setToast(null);
    try { await action(); }
    catch (error) { notify("error", error instanceof Error ? error.message : "Request failed"); }
    finally { setBusy(""); }
  };

  const feed = status?.market_feed;
  const feedHealthy = Boolean(feed?.connected && !feed?.stale);
  const kotakConnected = Boolean(status?.kotak_connected);
  const warmSymbols = history.filter(item => item.warm).length;
  const scannerReady = Boolean(status?.market_history?.scanner_connected);
  const selectedCount = selectedKeys.length;
  const pnl = portfolio?.total_pnl ?? 0;

  const saveStrategyConfig = () => run("strategy-save", async () => {
    const instrumentKey = selectedKeys[0];
    if (!instrumentKey) throw new Error("Select an instrument before saving the strategy.");
    const quantity = Number(tradeQuantity);
    const stopLoss = Number(stopLossPct);
    const target = Number(targetMultiple);
    const dailyLoss = Number(dailyLossLimit);
    const positions = Number(maxOpenPositions);
    if (![quantity, stopLoss, target, dailyLoss, positions].every(Number.isFinite)) throw new Error("All numeric strategy settings must be valid numbers.");
    await api("/api/strategy/config", {
      method: "PUT",
      body: JSON.stringify({
        instrument_type: instrumentType,
        instrument_key: instrumentKey,
        strategy: strategyName,
        timeframe,
        quantity,
        stop_loss_pct: stopLoss,
        target_r_multiple: target,
        trailing_stop_enabled: trailingStop,
        trading_start: startTime,
        trading_end: endTime,
        max_daily_loss_rupees: dailyLoss,
        max_open_positions: positions,
        execution_destination: "PAPER",
        auto_trade_enabled: autoTradeAvailable && autoTradeEnabled,
      }),
    });
    setStrategySaved(true);
    notify("success", autoTradeAvailable && autoTradeEnabled ? "Paper automatic execution preference saved." : "Strategy settings saved. Automatic execution remains OFF until the paper execution pipeline is released.");
  });

  const searchInstruments = () => run("search", async () => {
    const result = await api<{ items?: Instrument[]; loaded?: number }>(`/api/kotak/instruments?q=${encodeURIComponent(instrumentQuery)}&kind=ALL&limit=100`);
    setInstruments(result.items ?? []);
    notify("success", `Loaded ${result.items?.length ?? 0} matching instruments from ${result.loaded ?? 0} catalogue entries.`);
  });

  const toggleInstrument = (key: string) => {
    setSelectedKeys(current => current.includes(key) ? current.filter(item => item !== key) : current.length < 50 ? [...current, key] : current);
  };

  const loadQuotes = () => run("quotes", async () => {
    if (!selectedKeys.length) throw new Error("Select at least one instrument first.");
    const result = await api<{ quotes?: Quote[] }>("/api/kotak/quotes", { method: "POST", body: JSON.stringify({ keys: selectedKeys }) });
    setQuotes(result.quotes ?? []);
    notify("success", `Received ${result.quotes?.length ?? 0} read-only quote snapshots.`);
  });

  const startFeed = () => run("feed-start", async () => {
    if (!selectedKeys.length) throw new Error("Select instruments before starting the feed.");
    await api("/api/kotak/feed/start", { method: "POST", body: JSON.stringify({ keys: selectedKeys }) });
    await refresh();
    notify("success", "Kotak read-only market feed start requested.");
  });

  const connectKotak = () => run("login", async () => {
    await api("/api/kotak/login", { method: "POST", body: JSON.stringify({ consumer_key: consumerKey, mobile_number: mobile, ucc, totp }) });
    setTotp("");
    setLoginPending(true);
    notify("success", "TOTP accepted. Enter your MPIN to finish the Kotak session.");
    await refresh();
  });

  const validateMpin = () => run("mpin", async () => {
    await api("/api/kotak/validate", { method: "POST", body: JSON.stringify({ mpin }) });
    setMpin("");
    setLoginPending(false);
    setConsumerKey("");
    setMobile("");
    setUcc("");
    await refresh();
    notify("success", "Kotak market-data session connected.");
  });

  const refreshMaster = () => run("master", async () => {
    const result = await api<{ loaded?: number }>("/api/kotak/instruments/refresh", { method: "POST" });
    await refresh();
    notify("success", `Instrument master refreshed: ${result.loaded ?? 0} instruments loaded.`);
  });

  const stopFeed = () => run("feed-stop", async () => {
    await api("/api/kotak/feed/stop", { method: "POST" });
    await refresh();
    notify("success", "Market feed stopped.");
  });

  const disconnect = () => run("disconnect", async () => {
    await api("/api/kotak/disconnect", { method: "POST" });
    setLoginPending(false);
    setMpin("");
    setQuotes([]);
    await refresh();
    notify("success", "Kotak session disconnected.");
  });

  const latestHistory = useMemo(() => [...history].sort((a, b) => (b.latest_candle_at ?? "").localeCompare(a.latest_candle_at ?? "")), [history]);

  return <main className="min-h-screen bg-[#07110f] text-slate-200">
    <header className="sticky top-0 z-20 border-b border-[#203632] bg-[#091513]/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-3 px-4 py-3 lg:px-7">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-orange-500/40 bg-orange-500/10 text-orange-300"><Activity size={19}/></div>
          <div><div className="text-[15px] font-bold tracking-wide text-white">VM-VMS <span className="text-[10px] font-medium text-slate-500">1.0</span></div><div className="text-[10px] text-slate-500">Volatility Momentum Scanner · NSE / NFO</div></div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-md border border-orange-500/30 bg-orange-500/10 px-3 py-1.5 text-[10px] font-bold tracking-wider text-orange-300">PAPER MODE</span>
          <StatusPill good={apiOnline}>{apiOnline ? "API ONLINE" : "API OFFLINE"}</StatusPill>
          <StatusPill good={kotakConnected}>{kotakConnected ? "KOTAK SESSION" : "KOTAK DISCONNECTED"}</StatusPill>
          <StatusPill good={feedHealthy}>{feedHealthy ? "FEED STREAMING" : "FEED NOT READY"}</StatusPill>
          {operatorAuthenticated ? <div className="flex items-center gap-2 rounded-lg border border-emerald-500/25 bg-emerald-500/5 px-2 py-1"><StatusPill good>OPERATOR AUTHENTICATED</StatusPill><button type="button" disabled={operatorBusy} onClick={() => void operatorLogout()} className="text-[10px] text-slate-300 hover:text-white disabled:opacity-50">{operatorBusy ? "…" : "Logout"}</button></div> : <form onSubmit={event => { event.preventDefault(); void operatorLogin(); }} className="flex items-center gap-1"><input type="password" value={operatorPassword} onChange={event => setOperatorPassword(event.target.value)} placeholder="Operator password" autoComplete="current-password" className="w-36 rounded-lg border border-[#29413e] bg-[#07110f] px-2 py-2 text-[10px] text-white outline-none focus:border-orange-400"/><button type="submit" disabled={operatorBusy || !operatorPassword} className="rounded-lg border border-orange-500/30 bg-orange-500/10 px-2.5 py-2 text-[10px] font-semibold text-orange-200 disabled:opacity-40">{operatorBusy ? "…" : "Operator login"}</button></form>}
          <button onClick={() => void refresh()} className="rounded-lg border border-[#29443e] p-2 text-slate-400 hover:text-white" title="Refresh status"><RefreshCw size={15}/></button>
        </div>
      </div>
    </header>

    <div className="mx-auto max-w-[1600px] space-y-5 px-4 py-5 lg:px-7">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><p className="text-[10px] font-semibold uppercase tracking-[.2em] text-orange-300">Market operations</p><h1 className="mt-1 text-2xl font-semibold tracking-tight text-white">Trading workstation</h1><p className="mt-1 text-[11px] text-slate-500">Connect market data, select instruments, monitor candle quality and review paper execution.</p></div>
        <div className="text-right text-[10px] text-slate-500">Last status refresh <span className="ml-1 text-slate-300">{time(lastRefresh)}</span><div className="mt-1">Status refresh every 5 seconds · tick tape uses WebSocket push</div></div>
      </div>

      {toast && <div className={`flex items-center justify-between rounded-lg border px-3 py-2.5 text-[11px] ${toast.kind === "error" ? "border-rose-500/30 bg-rose-500/10 text-rose-200" : toast.kind === "success" ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200" : "border-slate-600 bg-slate-800 text-slate-200"}`}><span className="flex items-center gap-2">{toast.kind === "error" ? <AlertTriangle size={14}/> : <Check size={14}/>}{toast.message}</span><button onClick={() => setToast(null)} aria-label="Dismiss"><X size={14}/></button></div>}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Metric label="Market feed" value={feed?.state?.toUpperCase() ?? "STOPPED"} note={feed?.stale ? "Last message is stale" : `${feed?.subscribed_instruments ?? 0} subscribed instruments`} accent={feedHealthy ? "text-emerald-300" : "text-amber-300"}/>
        <Metric label="Candle history" value={String(history.length)} note={`${warmSymbols} symbols warmed · ${status?.market_history?.minimum_warmup_candles ?? 201} candles required`}/>
        <Metric label="Paper positions" value={String(portfolio?.positions?.length ?? 0)} note={`${status?.paper_storage?.fills ?? 0} durable simulated fills`}/>
        <Metric label="Paper P&L" value={money(pnl)} note="Derived from confirmed simulated fills" accent={pnl >= 0 ? "text-emerald-300" : "text-rose-300"}/>
      </div>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,1.35fr)]">
        <Section title="01 · Kotak Neo connection" subtitle="Local-only authentication · credentials are kept in component memory and cleared after login">
          <div className="space-y-3 p-4">
            <div className="flex items-center justify-between"><StatusPill good={kotakConnected}>{kotakConnected ? "Connected" : loginPending ? "MPIN required" : "Not connected"}</StatusPill><span className="text-[10px] text-slate-500">Market data only · no broker orders</span></div>
            {!kotakConnected && !loginPending && <div className="grid gap-3 sm:grid-cols-2">
              <label className="text-[10px] text-slate-400 sm:col-span-2">Consumer key<input value={consumerKey} onChange={e => setConsumerKey(e.target.value)} type="password" autoComplete="off" placeholder="Kotak consumer key" className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[12px] text-white outline-none focus:border-orange-400"/></label>
              <label className="text-[10px] text-slate-400">Registered mobile<input value={mobile} onChange={e => setMobile(e.target.value)} autoComplete="off" placeholder="Mobile number" className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[12px] text-white outline-none focus:border-orange-400"/></label>
              <label className="text-[10px] text-slate-400">UCC<input value={ucc} onChange={e => setUcc(e.target.value)} autoComplete="off" placeholder="Client UCC" className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[12px] text-white outline-none focus:border-orange-400"/></label>
              <label className="text-[10px] text-slate-400 sm:col-span-2">6-digit authenticator TOTP<input value={totp} onChange={e => setTotp(e.target.value.replace(/\D/g, "").slice(0, 6))} inputMode="numeric" autoComplete="one-time-code" maxLength={6} placeholder="••••••" className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[12px] tracking-[.3em] text-white outline-none focus:border-orange-400"/></label>
              <button disabled={busy !== "" || !consumerKey || !mobile || !ucc || totp.length !== 6} onClick={() => void connectKotak()} className="flex items-center justify-center gap-2 rounded-lg bg-orange-500 px-4 py-2.5 text-[11px] font-semibold text-[#1b1108] disabled:cursor-not-allowed disabled:opacity-40 sm:col-span-2">{busy === "login" ? "Connecting…" : <><KeyRound size={14}/> Start Kotak login</>}</button>
            </div>}
            {loginPending && !kotakConnected && <div className="space-y-3"><label className="block text-[10px] text-slate-400">Kotak MPIN<input value={mpin} onChange={e => setMpin(e.target.value)} type="password" autoComplete="off" placeholder="Enter MPIN" className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[12px] text-white outline-none focus:border-orange-400"/></label><div className="flex gap-2"><button disabled={busy !== "" || !mpin} onClick={() => void validateMpin()} className="rounded-lg bg-orange-500 px-4 py-2.5 text-[11px] font-semibold text-[#1b1108] disabled:opacity-40">{busy === "mpin" ? "Validating…" : "Validate MPIN"}</button><button onClick={() => { setLoginPending(false); setMpin(""); }} className="rounded-lg border border-[#29413e] px-4 py-2.5 text-[11px] text-slate-300">Cancel</button></div></div>}
            {kotakConnected && <div className="flex flex-wrap gap-2"><button disabled={busy !== ""} onClick={() => void refreshMaster()} className="flex items-center gap-2 rounded-lg border border-[#315047] bg-[#11221e] px-3 py-2.5 text-[10px] text-emerald-200 disabled:opacity-40">{busy === "master" ? "Refreshing…" : <><Database size={13}/> Refresh instrument master</>}</button><button disabled={busy !== ""} onClick={() => void disconnect()} className="flex items-center gap-2 rounded-lg border border-rose-500/25 px-3 py-2.5 text-[10px] text-rose-300 disabled:opacity-40"><Unplug size={13}/> Disconnect</button></div>}
            <p className="flex items-start gap-2 rounded-lg bg-[#101f1c] p-3 text-[10px] leading-5 text-slate-500"><LockKeyhole size={13} className="mt-0.5 shrink-0 text-emerald-400"/>This panel is intended for localhost use. Do not expose the dashboard or credential endpoints to the public internet. Credentials are not saved by this page.</p>
          </div>
        </Section>

        <Section title="02 · Instrument universe & market feed" subtitle="Choose catalogue instruments before requesting quotes or starting the read-only SFeed">
          <div className="space-y-3 p-4">
            <div className="flex flex-col gap-2 sm:flex-row">
              <div className="relative flex-1"><Search size={14} className="absolute left-3 top-3 text-slate-500"/><input value={instrumentQuery} onChange={e => setInstrumentQuery(e.target.value)} onKeyDown={e => { if (e.key === "Enter") void searchInstruments(); }} placeholder="Search symbol or underlying (e.g. NIFTY)" className="w-full rounded-lg border border-[#29413e] bg-[#07110f] py-2.5 pl-9 pr-3 text-[11px] text-white outline-none focus:border-orange-400"/></div>
              <button disabled={!kotakConnected || busy !== "" || !instrumentQuery.trim()} onClick={() => void searchInstruments()} className="rounded-lg border border-[#315047] px-4 py-2.5 text-[10px] text-emerald-200 disabled:opacity-40">{busy === "search" ? "Searching…" : "Search catalogue"}</button>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500"><span>{instruments.length} results · {selectedCount}/50 selected</span><button onClick={() => setSelectedKeys([])} className="text-slate-400 hover:text-white">Clear selection</button></div>
            <div className="max-h-[245px] overflow-auto rounded-lg border border-[#203632]">
              {instruments.length ? instruments.map(item => <label key={item.key} className="flex cursor-pointer items-center gap-3 border-b border-[#1a2c29] px-3 py-2.5 last:border-0 hover:bg-[#10201d]"><input type="checkbox" checked={selectedKeys.includes(item.key)} onChange={() => toggleInstrument(item.key)} className="accent-orange-500"/><span className="min-w-0 flex-1"><span className="block text-[11px] text-slate-200">{item.symbol}</span><span className="text-[9px] text-slate-500">{item.exchange} · {item.kind}{item.expiry ? ` · ${item.expiry}` : ""}{item.strike ? ` · ${item.strike} ${item.right ?? ""}` : ""}</span></span><span className="text-[9px] text-slate-500">Lot {item.lot_size ?? "—"}</span></label>) : <div className="px-3 py-8 text-center text-[10px] text-slate-600">{kotakConnected ? "Search the loaded instrument catalogue to select symbols." : "Connect Kotak Neo and refresh the instrument master first."}</div>}
            </div>
            <div className="flex flex-wrap gap-2">
              <button disabled={!kotakConnected || !selectedCount || busy !== ""} onClick={() => void loadQuotes()} className="flex items-center gap-2 rounded-lg border border-[#315047] px-3 py-2.5 text-[10px] text-emerald-200 disabled:opacity-40">{busy === "quotes" ? "Fetching…" : <><BarChart3 size={13}/> Fetch quote snapshot</>}</button>
              <button disabled={!kotakConnected || !selectedCount || busy !== ""} onClick={() => void startFeed()} className="flex items-center gap-2 rounded-lg bg-emerald-500 px-3 py-2.5 text-[10px] font-semibold text-[#06130f] disabled:opacity-40">{busy === "feed-start" ? "Starting…" : <><Wifi size={13}/> Start read-only feed</>}</button>
              <button disabled={busy !== "" || !feed?.connected} onClick={() => void stopFeed()} className="flex items-center gap-2 rounded-lg border border-rose-500/25 px-3 py-2.5 text-[10px] text-rose-300 disabled:opacity-40">{busy === "feed-stop" ? "Stopping…" : <><WifiOff size={13}/> Stop feed</>}</button>
            </div>
            <div className="mt-3 overflow-x-auto rounded-lg border border-[#203632]">
              <div className="flex items-center justify-between border-b border-[#203632] px-3 py-2"><span className="text-[10px] font-medium text-slate-300">Tick-by-tick live tape</span><StatusPill good={tickStreamState === "streaming"}>{tickStreamState === "streaming" ? "LIVE PUSH" : tickStreamState.toUpperCase()}</StatusPill></div>
              <table className="w-full min-w-[520px] text-left text-[10px]"><thead className="text-slate-500"><tr><th className="px-3 py-2">Instrument</th><th className="px-3 py-2">Live LTP</th><th className="px-3 py-2">Cumulative volume</th><th className="px-3 py-2">Tick time</th></tr></thead><tbody>{Object.values(liveTicks).sort((a, b) => a.symbol.localeCompare(b.symbol)).map(tick => <tr key={tick.symbol} className="border-t border-[#1a2c29]"><td className="px-3 py-2 text-slate-200">{tick.symbol}</td><td className="px-3 py-2 font-semibold tabular-nums text-emerald-300">{money(tick.ltp)}</td><td className="px-3 py-2 tabular-nums">{tick.cumulative_volume.toLocaleString("en-IN")}</td><td className="px-3 py-2 text-slate-400">{time(tick.timestamp)}</td></tr>)}</tbody></table>
              {Object.keys(liveTicks).length === 0 && <p className="px-3 py-3 text-[10px] text-slate-600">Waiting for the next validated Kotak tick. This panel updates from the WebSocket stream, not the 5-second status refresh.</p>}
            </div>
            {quotes.length > 0 && <div className="overflow-x-auto rounded-lg border border-[#203632]"><div className="border-b border-[#203632] px-3 py-2 text-[10px] font-medium text-slate-300">Latest read-only quote snapshot</div><table className="w-full text-left text-[10px]"><thead className="text-slate-500"><tr><th className="px-3 py-2">Instrument</th><th className="px-3 py-2">LTP</th><th className="px-3 py-2">Change</th><th className="px-3 py-2">Volume</th></tr></thead><tbody>{quotes.map((quote, index) => <tr key={quote.symbol + index} className="border-t border-[#1a2c29]"><td className="px-3 py-2 text-slate-200">{quote.symbol}</td><td className="px-3 py-2 tabular-nums">{money(quote.last_price ?? quote.ltp ?? quote.close)}</td><td className="px-3 py-2">{typeof quote.change_percent === "number" ? `${quote.change_percent.toFixed(2)}%` : "—"}</td><td className="px-3 py-2">{quote.volume?.toLocaleString("en-IN") ?? "—"}</td></tr>)}</tbody></table></div>}
          </div>
        </Section>
      </div>

      <Section title="03 · Strategy & auto trade setup" subtitle="Configure an instrument-specific plan. Activation remains locked until the live scanner and orchestration pass readiness checks.">
        <div className="space-y-4 p-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-[10px] text-slate-400">Instrument type
              <select value={instrumentType} onChange={e => setInstrumentType(e.target.value as typeof instrumentType)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white outline-none focus:border-orange-400">
                <option value="STOCK">Stock</option><option value="INDEX">Index</option><option value="INDEX_OPTIONS">Index Options</option>
              </select>
            </label>
            <label className="text-[10px] text-slate-400">Selected instrument
              <select value={selectedKeys[0] ?? ""} onChange={e => setSelectedKeys(e.target.value ? [e.target.value] : [])} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white outline-none focus:border-orange-400">
                <option value="">Choose from selected instruments</option>
                {instruments.filter(item => selectedKeys.includes(item.key) && (instrumentType === "STOCK" ? item.kind === "EQUITY" : item.kind === "INDEX_OPTION")).map(item => <option key={item.key} value={item.key}>{instrumentType === "INDEX" ? (item.underlying ?? item.symbol) : item.symbol}{item.expiry ? ` · ${item.expiry}` : ""}{item.strike ? ` · ${item.strike}${item.right ?? ""}` : ""}</option>)}
              </select>
            </label>
            <label className="text-[10px] text-slate-400">Strategy
              <select value={strategyName} onChange={e => setStrategyName(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white outline-none focus:border-orange-400">
                <option value="momentum_pullback">VM-VMS Momentum First Pullback</option>
              </select>
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            <label className="text-[10px] text-slate-400">Confirmation timeframe
              <select value={timeframe} onChange={e => setTimeframe(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"><option value="5m">5 minutes (completed candles)</option></select>
            </label>
            <label className="text-[10px] text-slate-400">Quantity / lots
              <input type="number" min="1" step="1" value={tradeQuantity} onChange={e => setTradeQuantity(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
            <label className="text-[10px] text-slate-400">Stop-loss distance (%)
              <input type="number" min="0.1" step="0.1" value={stopLossPct} onChange={e => setStopLossPct(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
            <label className="text-[10px] text-slate-400">Target (R multiple)
              <input type="number" min="1" step="0.25" value={targetMultiple} onChange={e => setTargetMultiple(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            <label className="text-[10px] text-slate-400">Trading starts
              <input type="time" value={startTime} onChange={e => setStartTime(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
            <label className="text-[10px] text-slate-400">Stop taking entries
              <input type="time" value={endTime} onChange={e => setEndTime(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
            <label className="text-[10px] text-slate-400">Max daily loss (₹)
              <input type="number" min="1" step="100" value={dailyLossLimit} onChange={e => setDailyLossLimit(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
            <label className="text-[10px] text-slate-400">Maximum open positions
              <input type="number" min="1" max="20" step="1" value={maxOpenPositions} onChange={e => setMaxOpenPositions(e.target.value)} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#203632] bg-[#081310] p-3">
            <label className="flex items-center gap-2 text-[10px] text-slate-300"><input type="checkbox" checked={trailingStop} onChange={e => setTrailingStop(e.target.checked)} className="accent-orange-500"/> Enable ATR-based trailing stop</label>
            <span className="text-[9px] text-slate-500">Execution mode: PAPER ONLY</span>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex items-center justify-between gap-3 rounded-lg border border-rose-500/20 bg-rose-500/5 p-3">
              <div><div className="text-[11px] font-semibold text-slate-100">Live Trading</div><div className="mt-1 text-[9px] text-rose-300">Locked OFF · broker adapter disabled</div></div>
              <button type="button" role="switch" aria-checked={false} aria-label="Live Trading" disabled title="Live trading is hard-locked by the backend" className="relative h-6 w-11 shrink-0 cursor-not-allowed rounded-full bg-slate-700 opacity-70"><span className="absolute left-1 top-1 h-4 w-4 rounded-full bg-white shadow"/></button>
            </div>
            <div className="flex items-center justify-between gap-3 rounded-lg border border-[#29413e] bg-[#081310] p-3">
              <div><div className="text-[11px] font-semibold text-slate-100">Automatic Order Execution</div><div className="mt-1 text-[9px] text-slate-400">{autoTradeAvailable ? "Paper execution only" : "OFF · awaiting paper pipeline release"}</div></div>
              <button type="button" role="switch" aria-checked={autoTradeEnabled} aria-label="Automatic Order Execution" disabled={!autoTradeAvailable || Boolean(busy)} onClick={() => setAutoTradeEnabled(value => !value)} title={autoTradeAvailable ? "Toggle paper automatic execution" : "Unavailable until paper execution pipeline is released"} className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${autoTradeEnabled && autoTradeAvailable ? "bg-emerald-500" : "bg-slate-700"}`}><span className={`absolute top-1 h-4 w-4 rounded-full bg-white shadow transition-transform ${autoTradeEnabled && autoTradeAvailable ? "translate-x-5" : "translate-x-1"}`}/></button>
            </div>
          </div>

          <div className="flex flex-col gap-3 rounded-lg border border-amber-500/20 bg-amber-500/5 p-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2 text-[10px] leading-5 text-amber-100"><ShieldCheck size={14} className="mt-0.5 shrink-0"/>Live trading cannot be enabled. Automatic execution can only be enabled for paper mode after the backend confirms the scanner, quality gates and risk-protected paper pipeline are released.</div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[9px] text-slate-500">{strategySaved ? "Saved configuration available" : "Not saved yet"}</span>
              <button type="button" onClick={saveStrategyConfig} disabled={Boolean(busy) || !selectedKeys.length || !operatorAuthenticated} title={!operatorAuthenticated ? "Login as operator to save strategy settings" : undefined} className="shrink-0 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-[10px] font-semibold text-emerald-200 disabled:cursor-not-allowed disabled:opacity-50">{busy === "strategy-save" ? "Saving…" : "Save Strategy Settings"}</button>
            </div>
          </div>
          <p className="text-[9px] leading-4 text-slate-600">{!operatorAuthenticated ? "Operator login is required for privileged settings changes. " : ""}Strategy settings are saved in the local SQLite database and restored when the dashboard reloads. Live order placement remains hard-locked. Automatic order execution stays OFF until the paper execution pipeline is fully released and validated.</p>
        </div>
      </Section>

      <Section title="04 · Manual paper order ticket" subtitle="Ticket review only. Submission is deliberately unavailable until the backend execution service and authorization controls are released.">
        <div className="space-y-3 p-4">
          <div className="grid gap-3 sm:grid-cols-4">
            <label className="text-[10px] text-slate-400 sm:col-span-2">Instrument
              <select value={selectedKeys[0] ?? ""} onChange={e => { setSelectedKeys(e.target.value ? [e.target.value] : []); setManualReviewOpen(false); }} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white">
                <option value="">Select a loaded instrument</option>
                {instruments.filter(item => selectedKeys.includes(item.key)).map(item => <option key={item.key} value={item.key}>{item.symbol} · {item.exchange}</option>)}
              </select>
            </label>
            <label className="text-[10px] text-slate-400">Side
              <select value={manualSide} onChange={e => { setManualSide(e.target.value as "BUY" | "SELL"); setManualReviewOpen(false); }} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white">
                <option value="BUY">BUY</option><option value="SELL">SELL</option>
              </select>
            </label>
            <label className="text-[10px] text-slate-400">Quantity
              <input type="number" min="1" step="1" value={manualQuantity} onChange={e => { setManualQuantity(e.target.value); setManualReviewOpen(false); }} className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-[10px] text-slate-400">Limit price (₹)
              <input type="number" min="0.05" step="0.05" value={manualLimitPrice} onChange={e => { setManualLimitPrice(e.target.value); setManualReviewOpen(false); }} placeholder="Enter limit price" className="mt-1.5 w-full rounded-lg border border-[#29413e] bg-[#07110f] px-3 py-2.5 text-[11px] text-white"/>
            </label>
            <div className="flex items-end">
              <button type="button" disabled={!selectedKeys[0] || !Number.isSafeInteger(Number(manualQuantity)) || Number(manualQuantity) < 1 || !Number.isFinite(Number(manualLimitPrice)) || Number(manualLimitPrice) <= 0} onClick={() => setManualReviewOpen(true)} className="w-full rounded-lg border border-[#315047] bg-[#11221e] px-4 py-2.5 text-[10px] font-semibold text-emerald-200 disabled:cursor-not-allowed disabled:opacity-40">Review ticket</button>
            </div>
            <div className="flex items-end">
              <button type="button" disabled title="Manual order API is not enabled by the backend" className="w-full cursor-not-allowed rounded-lg border border-slate-700 bg-slate-800 px-4 py-2.5 text-[10px] font-semibold text-slate-500">Submit paper order · locked</button>
            </div>
          </div>
          {manualReviewOpen && <div className="rounded-lg border border-amber-500/25 bg-amber-500/5 p-3 text-[10px] leading-5 text-amber-100">
            <div className="font-semibold">Local ticket review — not an order</div>
            <div className="mt-1 text-slate-300">{instruments.find(item => item.key === selectedKeys[0])?.symbol ?? selectedKeys[0]} · {manualSide} · Qty {manualQuantity} · Limit {money(Number(manualLimitPrice))}</div>
            <p className="mt-2 text-amber-200">No request has been sent to Kotak or the paper broker. The backend reports manual_order_api_enabled=false, so submission remains locked.</p>
          </div>}
          <div className="flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/5 p-3 text-[10px] leading-5 text-amber-100"><LockKeyhole size={14} className="mt-0.5 shrink-0"/>This ticket does not place an order. The next release must connect it to the shared risk-gated paper execution gateway, add server-side user authentication and durable audit, and only then enable the submit action. Live broker execution stays disabled.</div>
        </div>
      </Section>

      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(330px,.85fr)]">
        <Section title="03 · Candle quality & scanner readiness" subtitle="The system must have validated completed 5-minute candles and quality baselines before signal generation">
          <div className="grid gap-3 p-4 sm:grid-cols-3">
            <div className="rounded-lg border border-[#203632] bg-[#081310] p-3"><div className="text-[10px] text-slate-500">Feed state</div><div className={`mt-2 text-[13px] font-semibold ${feedHealthy ? "text-emerald-300" : "text-amber-300"}`}>{feed?.state ?? "stopped"}{feed?.stale ? " · stale" : ""}</div><div className="mt-1 text-[9px] text-slate-600">Last tick {time(feed?.last_message_at)}</div></div>
            <div className="rounded-lg border border-[#203632] bg-[#081310] p-3"><div className="text-[10px] text-slate-500">Last completed candle</div><div className="mt-2 text-[13px] font-semibold text-slate-200">{time(feed?.last_candle_at)}</div><div className="mt-1 text-[9px] text-slate-600">{history.length} symbols in candle cache</div></div>
            <div className="rounded-lg border border-[#203632] bg-[#081310] p-3"><div className="text-[10px] text-slate-500">Scanner integration</div><div className={`mt-2 text-[13px] font-semibold ${scannerReady ? "text-emerald-300" : "text-amber-300"}`}>{scannerReady ? "Connected" : "Not connected"}</div><div className="mt-1 text-[9px] text-slate-600">No signals will be invented</div></div>
          </div>
          <div className="overflow-x-auto px-4 pb-4"><table className="w-full min-w-[480px] text-left text-[10px]"><thead className="text-[9px] uppercase tracking-wider text-slate-500"><tr><th className="py-2">Symbol</th><th className="py-2">5m candles</th><th className="py-2">Warm-up</th><th className="py-2">Latest completed</th></tr></thead><tbody>{latestHistory.length ? latestHistory.map(item => <tr key={item.symbol} className="border-t border-[#1a2c29]"><td className="py-2.5 text-slate-200">{item.symbol}</td><td className="py-2.5 tabular-nums">{item.candles}</td><td className="py-2.5"><StatusPill good={item.warm}>{item.warm ? "Ready" : "Warming"}</StatusPill></td><td className="py-2.5 text-slate-400">{time(item.latest_candle_at)}</td></tr>) : <tr><td colSpan={4} className="py-6 text-center text-slate-600">No candle history yet. Start the Kotak feed after selecting instruments.</td></tr>}</tbody></table></div>
          <div className="mx-4 mb-4 flex items-start gap-2 rounded-lg border border-amber-500/20 bg-amber-500/5 p-3 text-[10px] leading-5 text-amber-200"><CircleHelp size={14} className="mt-0.5 shrink-0"/>Current backend reports scanner_connected=false. Candle aggregation is available, but continuous scanner scheduling, average-turnover quality gating and automatic signal-to-paper orchestration are not yet connected.</div>
        </Section>

        <Section title="04 · Risk & execution safeguards" subtitle="Read-only state from the backend · no order-entry controls on this screen">
          <div className="space-y-2 p-4">
            {[
              ["Execution mode", status?.mode ?? "PAPER", true],
              ["Paper entries", status?.paper_entries_paused ? "PAUSED" : "NOT PAUSED", Boolean(status?.paper_entries_paused)],
              ["Global kill switch", status?.kill_switch_enabled ? "ENABLED" : "CHECK", Boolean(status?.kill_switch_enabled)],
              ["Live order adapter", status?.live_order_adapter_enabled ? "ENABLED" : "DISABLED", !status?.live_order_adapter_enabled],
              ["Manual order API", "DISABLED", true],
              ["Durable paper journal", status?.paper_storage?.durable ? "SQLITE ACTIVE" : "UNAVAILABLE", Boolean(status?.paper_storage?.durable)],
            ].map(([label, value, safe]) => <div key={String(label)} className="flex items-center justify-between gap-3 rounded-lg border border-[#203632] bg-[#081310] px-3 py-2.5"><span className="text-[10px] text-slate-500">{label}</span><span className={`text-[10px] font-semibold ${safe ? "text-emerald-300" : "text-amber-300"}`}>{value}</span></div>)}
            <div className="mt-3 rounded-lg border border-emerald-500/20 bg-emerald-500/5 p-3"><div className="flex items-center gap-2 text-[11px] font-semibold text-emerald-200"><ShieldCheck size={15}/> Live execution hard-locked</div><p className="mt-1 text-[10px] leading-5 text-slate-500">VM-VMS is paper-only. Kotak integration is used for read-only market data. This dashboard cannot place broker orders or enable live trading.</p></div>
          </div>
        </Section>
      </div>

      <Section title="05 · Paper portfolio & order journal" subtitle="Positions are reconstructed from confirmed simulated fills; pending orders are not trades" action={<div className="flex rounded-lg border border-[#29443e] p-0.5"><button onClick={() => setActiveTable("positions")} className={`rounded-md px-3 py-1.5 text-[10px] ${activeTable === "positions" ? "bg-[#203a33] text-white" : "text-slate-500"}`}>Positions</button><button onClick={() => setActiveTable("orders")} className={`rounded-md px-3 py-1.5 text-[10px] ${activeTable === "orders" ? "bg-[#203a33] text-white" : "text-slate-500"}`}>Orders ({orders.length})</button></div>}>
        <div className="grid gap-3 border-b border-[#203632] p-4 sm:grid-cols-3"><Metric label="Realized P&L" value={money(portfolio?.realized_pnl)} accent={(portfolio?.realized_pnl ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}/><Metric label="Unrealized P&L" value={money(portfolio?.unrealized_pnl)} accent={(portfolio?.unrealized_pnl ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}/><Metric label="Total P&L" value={money(portfolio?.total_pnl)} accent={pnl >= 0 ? "text-emerald-300" : "text-rose-300"}/></div>
        <div className="overflow-x-auto">
          {activeTable === "positions" ? <table className="w-full min-w-[560px] text-left text-[10px]"><thead className="bg-[#091310] text-[9px] uppercase tracking-wider text-slate-500"><tr><th className="px-4 py-3">Instrument</th><th className="px-4 py-3">Side</th><th className="px-4 py-3">Quantity</th><th className="px-4 py-3">Average</th><th className="px-4 py-3">Mark</th><th className="px-4 py-3">Unrealized P&L</th></tr></thead><tbody>{portfolio?.positions?.length ? portfolio.positions.map((position, index) => <tr key={position.symbol + index} className="border-t border-[#1a2c29]"><td className="px-4 py-3 font-medium text-slate-200">{position.symbol}</td><td className="px-4 py-3">{position.side}</td><td className="px-4 py-3 tabular-nums">{position.quantity}</td><td className="px-4 py-3 tabular-nums">{money(position.average_price)}</td><td className="px-4 py-3 tabular-nums">{money(position.mark_price)}</td><td className={`px-4 py-3 tabular-nums ${(position.unrealized_pnl ?? 0) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{money(position.unrealized_pnl)}</td></tr>) : <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-600">No open paper positions.</td></tr>}</tbody></table>
          : <table className="w-full min-w-[560px] text-left text-[10px]"><thead className="bg-[#091310] text-[9px] uppercase tracking-wider text-slate-500"><tr><th className="px-4 py-3">Instrument</th><th className="px-4 py-3">Side</th><th className="px-4 py-3">Quantity</th><th className="px-4 py-3">Limit price</th><th className="px-4 py-3">Filled</th><th className="px-4 py-3">Status</th></tr></thead><tbody>{orders.length ? orders.map((order, index) => <tr key={order.order_id ?? index} className="border-t border-[#1a2c29]"><td className="px-4 py-3 font-medium text-slate-200">{order.symbol ?? "—"}</td><td className="px-4 py-3">{order.side ?? "—"}</td><td className="px-4 py-3 tabular-nums">{order.quantity ?? "—"}</td><td className="px-4 py-3 tabular-nums">{money(order.limit_price)}</td><td className="px-4 py-3 tabular-nums">{order.filled_quantity ?? 0}</td><td className="px-4 py-3 text-orange-300">{order.status ?? "—"}</td></tr>) : <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-600">No paper orders in the journal.</td></tr>}</tbody></table>}
        </div>
      </Section>

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-[#203632] py-3 text-[9px] text-slate-600"><span>VM-VMS 1.0 · NSE cash equities & index options · Completed 5-minute candles</span><span>Paper trading only · Live broker order placement disabled</span></footer>
    </div>
  </main>;
}
