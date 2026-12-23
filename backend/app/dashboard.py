from fastapi.responses import HTMLResponse

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>VM-VMS | Kotak Neo Connection</title>
<style>
:root{color-scheme:dark;font-family:Inter,system-ui,sans-serif;background:#070b14;color:#e5edf8}
body{margin:0;padding:28px 16px}.wrap{max-width:720px;margin:auto}
h1{font-size:24px;margin:0 0 8px}.muted{color:#9aa9bd;font-size:14px;line-height:1.5}
.card{background:#101827;border:1px solid #26364c;border-radius:14px;padding:22px;margin-top:18px}
label{display:block;font-size:13px;color:#b9c8da;margin:14px 0 6px}
input{box-sizing:border-box;width:100%;padding:12px;border-radius:8px;border:1px solid #35465d;background:#080f1c;color:#fff;font-size:15px}
button{border:0;border-radius:8px;padding:12px 16px;margin:16px 8px 0 0;font-weight:650;cursor:pointer}
.primary{background:#60a5fa;color:#06111f}.secondary{background:#26364c;color:#e5edf8}
.status{padding:12px;border-radius:8px;background:#0a1422;margin-top:14px;font-size:14px}
.warning{color:#fbbf24}.ok{color:#86efac}.hidden{display:none}
.modal-backdrop{position:fixed;inset:0;background:#000b18;display:flex;align-items:center;justify-content:center;padding:16px;z-index:20}
.modal{width:min(100%,480px);background:#101827;border:1px solid #35465d;border-radius:14px;padding:22px;box-shadow:0 20px 60px #0009}
.modal-actions{display:flex;gap:10px;flex-wrap:wrap}.modal-actions button{margin:8px 0 0}.mode-paper{background:#14532d;color:#dcfce7}.mode-live{background:#4c1d1d;color:#fecaca}.modal-note{background:#0a1422;border-radius:8px;padding:12px;margin-top:14px;font-size:13px;line-height:1.5;white-space:pre-line}
.tick-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px;margin-top:10px}.tick-item{background:#080f1c;border:1px solid #26364c;border-radius:8px;padding:10px;font-size:13px}.tick-symbol{font-weight:700}.tick-price{font-size:18px;font-weight:700;margin:4px 0}.tick-meta{color:#9aa9bd;font-size:11px}.tick-stale{color:#fbbf24}.tick-live{color:#86efac}
</style></head>
<body><main class="wrap">
<h1>VM-VMS 1.0 — Kotak Neo</h1>
<p class="muted">Market-data connection only. This dashboard does not place broker orders. VM-VMS remains PAPER mode with live execution disabled.</p>
<div class="card">
<h2>LIVE Trading — Master Switch</h2>
<p class="muted">One switch controls live-trading permission. OFF blocks all new live orders. ON is available only after every broker, feed, reconciliation and safety check passes. Turning it ON never places an order.</p>
<button class="secondary" id="liveMasterSwitch" type="button" aria-pressed="false">LIVE: OFF</button>
<div class="status warning" id="liveMasterStatus">LIVE is OFF and locked. Production Kotak order execution is not available.</div>
</div>
<div class="card">
<h2>1. Kotak login</h2>
<p class="muted">Enter the Consumer Key from Kotak Neo Trade API, registered mobile number, UCC and your current 6-digit authenticator TOTP.</p>
<label>Consumer Key</label><input id="consumer" autocomplete="off" spellcheck="false">
<label>Registered mobile number (with +91)</label><input id="mobile" autocomplete="off" placeholder="+91XXXXXXXXXX">
<label>UCC</label><input id="ucc" autocomplete="off">
<label>Authenticator TOTP (6 digits)</label><input id="totp" inputmode="numeric" maxlength="6" autocomplete="one-time-code">
<button class="primary" id="login">Start Kotak login</button>
<div id="mpinBox" class="hidden">
<h2>2. Validate session</h2><p class="muted">Enter your Kotak MPIN to complete authentication. It is used once and not saved.</p>
<label>MPIN</label><input id="mpin" type="password" inputmode="numeric" autocomplete="off">
<button class="primary" id="validate">Validate session</button>
</div>
<div class="status" id="status">Status: Not connected</div>
<button class="secondary" id="disconnect">Disconnect</button>
</div>
<div class="card">
<h2>3. Market instruments & SFeed</h2>
<p class="muted">Refresh the official Kotak instrument master, browse the complete active F&O stock universe, or search NSE cash equities and index options. Select the complete mapped F&O cash universe for one read-only Kotak feed (up to 3000 tokens).</p>
<button class="secondary" id="refreshMaster">Refresh Kotak instrument master</button>
<button class="secondary" id="loadFnoUniverse">Load all F&O stocks</button>
<button class="primary" id="selectAllFno">Select all F&O stocks for live feed</button>
<button class="secondary" id="nextFnoBatch">Select next 50 for history/quality batch</button>
<div id="fnoUniverse" class="status">Refresh the instrument master to load the F&O stock universe.</div>
<label>Search instruments</label><input id="instrumentQuery" placeholder="RELIANCE, NIFTY, BANKNIFTY">
<label>Instrument type</label><select id="instrumentKind"><option value="ALL">All supported</option><option value="EQUITY">NSE cash</option><option value="INDEX_OPTION">Index options</option><option value="STOCK_OPTION">Stock options</option></select>
<button class="secondary" id="searchInstruments">Search</button>
<div id="instrumentResults" class="status">Connect Kotak and refresh the instrument master.</div>
<button class="primary" id="startFeed">Start market feed</button>
<button class="secondary" id="stopFeed">Stop market feed</button>
<div class="status" id="feedStatus">Feed: stopped</div>
<div class="status"><strong>Live tick-by-tick market watch</strong><p class="muted">Kotak SFeed updates arrive as ticks; this panel recalculates display age every second. No new tick is fabricated when the market is quiet.</p><div id="tickConnection" class="muted">Tick stream: disconnected</div><div id="tickGrid" class="tick-grid"><div class="muted">Start the Kotak feed to receive live ticks.</div></div></div>
</div>
<div class="card">
<h2>4. Stock Scanner & Selection</h2>
<p class="muted">Scan active NSE F&O stock underlyings using their uniquely mapped NSE cash instruments, completed 5-minute candles and fresh Kotak/NSE quality inputs. Only stocks passing every scan gate appear below. Select stocks manually; scanning never places orders.</p>
<button class="primary" id="runStockScan">Scan F&O Stocks</button>
<button class="secondary" id="selectAllScan">Select All</button>
<button class="secondary" id="clearScanSelection">Clear Selection</button>
<div class="status" id="scanStatus">Scanner: not run</div>
<button class="secondary" id="refreshReadiness">Check full-universe live readiness</button>
<div class="status" id="readinessStatus">Readiness: not checked</div>
<div id="scanResults" class="status">Run a scan after loading history and refreshing market quality for your stock universe.</div>
<div class="status" id="scanSelection">Selected stocks: none</div>
<div class="status"><strong>BUY Signals</strong><div id="buySignals">No active BUY signals.</div></div>
<div class="status"><strong>SELL Signals</strong><div id="sellSignals">No active SELL signals.</div></div>
</div>
<div class="card">
<h2>5. Strategy & Risk Management</h2>
<p class="muted">Enter and save your own paper-trading risk limits here. These settings are stored by the local VM-VMS backend and are not sent to Kotak. Saving settings does not start auto trading.</p>
<label>Instrument type</label><select id="riskInstrumentType"><option value="STOCK">Stock</option><option value="INDEX">Index</option><option value="INDEX_OPTIONS">Index options</option></select>
<label>Selected instrument key (from instrument catalogue)</label><input id="riskInstrumentKey" placeholder="Select a catalogue key">
<label>Starting paper equity (₹)</label><input id="riskEquity" type="number" min="1" step="0.01" placeholder="Enter your paper capital">
<label>Risk per trade (%)</label><input id="riskPerTrade" type="number" min="0.01" max="1" step="0.01" value="0.25">
<label>Maximum daily loss (₹)</label><input id="riskDailyLoss" type="number" min="1" step="0.01" value="1000">
<label>Maximum open positions</label><input id="riskMaxPositions" type="number" min="1" max="20" step="1" value="2">
<label>Quantity per trade</label><input id="riskQuantity" type="number" min="1" max="100000" step="1" value="1">
<label>Stop loss (%)</label><input id="riskStopLoss" type="number" min="0.01" max="20" step="0.01" value="1">
<label>Target (R multiple)</label><input id="riskTargetR" type="number" min="1" max="20" step="0.1" value="2">
<label>Trading start (24-hour)</label><input id="riskStart" type="time" value="09:30">
<label>Trading end (24-hour)</label><input id="riskEnd" type="time" value="15:00">
<label><input id="riskTrailing" type="checkbox" checked style="width:auto"> Enable trailing stop</label>
<label>Execution destination</label><select id="riskDestination"><option value="PAPER">Paper only (default)</option><option value="BROKER" disabled>Broker — locked / unavailable</option></select>
<label>Historical warm-up start date</label><input id="historyFrom" type="date">
<label>Historical warm-up end date</label><input id="historyTo" type="date">
<button class="secondary" id="warmHistory">Load completed 5-minute history (selected stock)</button>
<button class="primary" id="warmHistoryBatch">Warm history for selected F&amp;O batch (up to 50)</button>
<div class="status" id="historyStatus">History: not loaded</div>
<div class="status" id="historyBatchStatus">Batch history: select an F&amp;O batch first</div>
<button class="secondary" id="refreshQuality">Refresh live market quality (selected stock)</button>
<div class="status" id="qualityStatus">Quality: unavailable until history and NSE turnover are ready</div>
<button class="primary" id="refreshQualityBatch">Refresh quality for selected F&amp;O batch (up to 50)</button>
<div class="status" id="qualityBatchStatus">Batch quality: select warmed F&amp;O stocks first</div>
<button class="primary" id="saveRisk">Save Risk Management Settings</button>
<div class="status" id="riskStatus">Risk settings: not loaded</div>
<p class="muted warning">Risk values are user-entered. Broker execution is locked and remains OFF. Paper auto-trading remains disabled; stock selection does not submit orders.</p>
</div>
<p class="muted warning">Security: credentials are sent only to this local VM-VMS backend, held in process memory only as needed for the session, and never written to browser storage or application logs. Do not expose this local dashboard publicly. Remote dashboard access requires authenticated HTTPS deployment first.</p>
</main>
<div id="signalConfirm" class="modal-backdrop hidden" role="dialog" aria-modal="true" aria-labelledby="signalConfirmTitle">
 <section class="modal">
  <h2 id="signalConfirmTitle">Confirm signal</h2>
  <p id="signalConfirmSummary" class="muted"></p>
  <p class="warning">Choose execution mode. No order will be sent from this popup yet.</p>
  <div class="modal-actions">
   <button type="button" class="mode-paper" id="choosePaper">Preview Paper Order</button>
   <button type="button" class="mode-live" id="chooseLive" disabled title="Live execution is locked">Live Trading — Locked</button>
   <button type="button" class="secondary" id="closeSignalConfirm">Cancel</button>
  </div>
  <div id="signalConfirmNotice" class="modal-note">Paper order submission is not released yet. Live mode requires authenticated approval and verified protective exits.</div>
 </section>
</div>
<script>
const $=id=>document.getElementById(id);
async function post(path,body={}) {
 const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
 const data=await response.json();
 if(!response.ok) throw new Error(data.detail||"Request failed");
 return data;
}
function show(message,good=false){$("status").textContent="Status: "+message;$("status").className="status "+(good?"ok":"");}
async function refreshLiveMasterSwitch(){
 const button=$("liveMasterSwitch"),status=$("liveMasterStatus");
 button.disabled=true;
 try{
  const response=await fetch("/api/live/switch");
  const data=await response.json();
  if(!response.ok)throw new Error(data.detail||"Switch status unavailable");
  button.textContent="LIVE: OFF";button.setAttribute("aria-pressed","false");
  status.textContent="LIVE is OFF and locked. Live orders enabled: No.";
 }catch(error){status.textContent="LIVE status unavailable: "+error.message;}
 finally{button.disabled=false;}
}
$("liveMasterSwitch").onclick=async()=>{
 const button=$("liveMasterSwitch"),status=$("liveMasterStatus");
 const enabling=button.getAttribute("aria-pressed")!=="true";
 button.disabled=true;
 try{
  const response=await fetch("/api/live/switch",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({enabled:enabling})});
  const data=await response.json();
  if(!response.ok){
   const detail=data.detail||{};
   button.textContent="LIVE: OFF";button.setAttribute("aria-pressed","false");
   status.textContent=(detail.message||"LIVE remains OFF.")+" "+(detail.blockers||[]).map(x=>x.message).join(" ");
   status.className="status warning";return;
  }
  button.textContent="LIVE: OFF";button.setAttribute("aria-pressed","false");
  status.textContent=data.message||"LIVE is OFF.";
 }catch(error){status.textContent="LIVE remains OFF: "+error.message;status.className="status warning";}
 finally{button.disabled=false;}
};

$("login").onclick=async()=>{
 try{
  const data=await post("/api/kotak/login",{consumer_key:$("consumer").value,mobile_number:$("mobile").value,ucc:$("ucc").value,totp:$("totp").value});
  $("consumer").value="";$("mobile").value="";$("ucc").value="";$("totp").value="";
  $("mpinBox").classList.remove("hidden");show(data.message,true);
 }catch(e){show(e.message);}
};
$("validate").onclick=async()=>{
 try{const data=await post("/api/kotak/validate",{mpin:$("mpin").value});$("mpin").value="";show(data.message,true);}
 catch(e){$("mpin").value="";show(e.message);}
};
$("disconnect").onclick=async()=>{
 try{const data=await post("/api/kotak/disconnect");$("mpinBox").classList.add("hidden");$("mpin").value="";show(data.message,true);}
 catch(e){show(e.message);}
};
let selectedKeys=[];
let fnoCashKeys=[];
let fnoBatchIndex=-1;
async function refreshMaster(){
 try{const data=await post("/api/kotak/instruments/refresh");show("Instrument master loaded: "+data.loaded,true);await searchInstruments();}
 catch(e){show(e.message);}
}
async function searchInstruments(){
 try{
  const q=encodeURIComponent($("instrumentQuery").value);
  const kind=encodeURIComponent($("instrumentKind").value);
  const response=await fetch("/api/kotak/instruments?q="+q+"&kind="+kind+"&limit=100");
  const data=await response.json();if(!response.ok)throw new Error(data.detail||"Unable to load instruments");
  $("instrumentResults").innerHTML="";selectedKeys=[];
  data.items.forEach(item=>{
   const label=document.createElement("label"),checkbox=document.createElement("input");
   checkbox.type="checkbox";checkbox.value=item.key;checkbox.style.width="auto";
   checkbox.onchange=()=>{
    if(checkbox.checked){if(selectedKeys.length>=3000){checkbox.checked=false;show("Kotak SFeed supports up to 3000 tokens per connection");return;}selectedKeys.push(item.key);}
    else selectedKeys=selectedKeys.filter(x=>x!==item.key);
   };
   label.appendChild(checkbox);label.appendChild(document.createTextNode(" "+item.symbol+" — "+item.exchange+" — "+item.kind+(item.expiry?" — "+item.expiry:"")));
   $("instrumentResults").appendChild(label);
  });
  if(!data.items.length)$("instrumentResults").textContent="No matching instruments.";
 }catch(e){$("instrumentResults").textContent=e.message;}
}
$("refreshMaster").onclick=refreshMaster;
$("searchInstruments").onclick=searchInstruments;
$("loadFnoUniverse").onclick=async()=>{
 try{
  const response=await fetch("/api/scanner/universe"),data=await response.json();
  if(!response.ok)throw new Error(data.detail||"Unable to load F&O stock universe");
  const root=$("fnoUniverse");root.innerHTML="";
  fnoCashKeys=data.fno_stocks.filter(item=>item.cash_instrument_key).map(item=>item.cash_instrument_key);
  fnoBatchIndex=-1;
  const summary=document.createElement("p");
  summary.textContent=data.fno_stock_count+" active F&O stock underlyings from Kotak master. Select all mapped cash instruments for the live feed; history and quality warm-up runs in sequential batches of 50.";
  root.appendChild(summary);
  data.fno_stocks.forEach(item=>{
   const label=document.createElement("label"),checkbox=document.createElement("input");
   checkbox.type="checkbox";checkbox.style.width="auto";
   checkbox.dataset.key=item.cash_instrument_key||"";
   checkbox.disabled=!item.cash_instrument_key;
   checkbox.checked=Boolean(item.cash_instrument_key&&selectedKeys.includes(item.cash_instrument_key));
   checkbox.onchange=()=>{
    if(checkbox.checked){
     if(selectedKeys.length>=3000){checkbox.checked=false;show("Kotak SFeed supports up to 3000 tokens per connection");return;}
     if(!selectedKeys.includes(item.cash_instrument_key))selectedKeys.push(item.cash_instrument_key);
    }else selectedKeys=selectedKeys.filter(key=>key!==item.cash_instrument_key);
   };
   label.appendChild(checkbox);
   const detail=item.cash_instrument_key?" · cash token verified":" · cash instrument unavailable";
   label.appendChild(document.createTextNode(" "+item.symbol+" · "+item.active_option_contracts+" active option contracts"+detail));
   root.appendChild(label);
  });
  const indexNote=document.createElement("p");
  indexNote.className="muted warning";
  indexNote.textContent="Index readiness — NIFTY 50, BANK NIFTY and SENSEX remain disabled until validated spot tokens and completed 5-minute data are available.";
  root.appendChild(indexNote);
  $("nextFnoBatch").disabled=fnoCashKeys.length===0;
  $("nextFnoBatch").textContent="Select next 50 for history/quality ("+fnoCashKeys.length+" mapped)";
 }catch(e){$("fnoUniverse").textContent=e.message;}
};
$("selectAllFno").onclick=()=>{
 if(!fnoCashKeys.length){show("Load the F&O universe and refresh the instrument master first.");return;}
 selectedKeys=fnoCashKeys.slice(0,3000);
 document.querySelectorAll("#fnoUniverse input[type=checkbox][data-key]").forEach(cb=>{cb.checked=selectedKeys.includes(cb.dataset.key);});
 fnoBatchIndex=-1;
 const status="All "+selectedKeys.length+" mapped F&O cash stocks selected for the live feed. History and quality refresh will still run in sequential batches of 50.";
 $("fnoUniverse").dataset.batchStatus=status;
 let node=$("fnoBatchStatus");
 if(!node){node=document.createElement("p");node.id="fnoBatchStatus";node.className="muted";$("fnoUniverse").appendChild(node);}
 node.textContent=status;
};
$("nextFnoBatch").onclick=()=>{
 if(!fnoCashKeys.length){show("Load the F&O universe and refresh the instrument master first.");return;}
 const batchCount=Math.ceil(fnoCashKeys.length/50);
 fnoBatchIndex=(fnoBatchIndex+1)%batchCount;
 const start=fnoBatchIndex*50;
 selectedKeys=fnoCashKeys.slice(start,start+50);
 document.querySelectorAll("#fnoUniverse input[type=checkbox][data-key]").forEach(cb=>{cb.checked=selectedKeys.includes(cb.dataset.key);});
 $("fnoUniverse").dataset.batchStatus="Feed batch "+(fnoBatchIndex+1)+" of "+batchCount+" selected ("+selectedKeys.length+" instruments). Start market feed to subscribe this batch.";
 let status=$("fnoBatchStatus");
 if(!status){status=document.createElement("p");status.id="fnoBatchStatus";status.className="muted";$("fnoUniverse").appendChild(status);}
 status.textContent=$("fnoUniverse").dataset.batchStatus;
};
$("startFeed").onclick=async()=>{
 try{const data=await post("/api/kotak/feed/start",{keys:selectedKeys});$("feedStatus").textContent="Feed: "+data.subscribed_instruments+" instruments — starting";await refreshFeed();}
 catch(e){$("feedStatus").textContent="Feed: "+e.message;}
};
$("stopFeed").onclick=async()=>{
 try{await post("/api/kotak/feed/stop");await refreshFeed();}
 catch(e){$("feedStatus").textContent="Feed: "+e.message;}
};
async function refreshFeed(){
 try{const f=await (await fetch("/api/kotak/feed/status")).json();$("feedStatus").textContent="Feed: "+f.state+" | "+f.subscribed_instruments+" instruments | stale: "+f.stale;}
 catch(e){$("feedStatus").textContent="Feed status unavailable";}
}

const latestTicks=new Map();
let tickSocket=null;
let tickReconnectTimer=null;
function renderLiveTicks(){
 const now=Date.now();
 const rows=[...latestTicks.values()].sort((a,b)=>Date.parse(b.received_at)-Date.parse(a.received_at)).slice(0,30);
 $("tickGrid").innerHTML="";
 if(!rows.length){$("tickGrid").textContent="Waiting for the first validated Kotak tick…";return;}
 rows.forEach(t=>{
  const age=Math.max(0,(now-Date.parse(t.timestamp))/1000);
  const card=document.createElement("div");card.className="tick-item";
  const symbol=document.createElement("div");symbol.className="tick-symbol";symbol.textContent=t.symbol;
  const price=document.createElement("div");price.className="tick-price";price.textContent=Number(t.ltp).toLocaleString("en-IN",{maximumFractionDigits:4});
  const meta=document.createElement("div");meta.className="tick-meta "+(age>20?"tick-stale":"tick-live");
  meta.textContent=(age>20?"STALE · ":"LIVE · ")+age.toFixed(1)+"s old · exchange time "+new Date(t.timestamp).toLocaleTimeString();
  card.append(symbol,price,meta);$("tickGrid").appendChild(card);
 });
}
function connectTickStream(){
 if(tickSocket&&[WebSocket.OPEN,WebSocket.CONNECTING].includes(tickSocket.readyState))return;
 const scheme=location.protocol==="https:"?"wss:":"ws:";
 try{
  tickSocket=new WebSocket(scheme+"//"+location.host+"/ws/market-ticks");
  tickSocket.onopen=()=>{$("tickConnection").textContent="Tick stream: connected · waiting for ticks";};
  tickSocket.onmessage=event=>{
   try{
    const tick=JSON.parse(event.data);
    if(!tick||typeof tick.symbol!=="string"||!Number.isFinite(Number(tick.ltp))||!Number.isFinite(Date.parse(tick.timestamp)))return;
    latestTicks.set(tick.symbol,{...tick,received_at:new Date().toISOString()});
    while(latestTicks.size>3000)latestTicks.delete(latestTicks.keys().next().value);
    renderLiveTicks();
   }catch(e){}
  };
  tickSocket.onerror=()=>{$("tickConnection").textContent="Tick stream: connection error";};
  tickSocket.onclose=()=>{
   $("tickConnection").textContent="Tick stream: disconnected · retrying";
   if(tickReconnectTimer)clearTimeout(tickReconnectTimer);
   tickReconnectTimer=setTimeout(connectTickStream,2000);
  };
 }catch(e){$("tickConnection").textContent="Tick stream: unavailable";}
}
setInterval(renderLiveTicks,1000);
connectTickStream();

let scanCandidates=[];
let selectedScanKeys=new Set();
function renderScanSelection(){
 const selected=scanCandidates.filter(x=>selectedScanKeys.has(x.key));
 $("scanSelection").textContent="Selected stocks ("+selected.length+"): "+(selected.map(x=>x.symbol).join(", ")||"none");
}
let pendingSignalPreview=null;
function openSignalConfirmation(item){
 pendingSignalPreview=item;
 $("signalConfirmTitle").textContent="Confirm "+item.side+" — "+item.symbol;
 $("signalConfirmSummary").textContent="Signal: "+item.side+" · Trigger: "+Number(item.trigger_price).toFixed(2)+" · Invalidation / proposed stop reference: "+Number(item.invalidation_price).toFixed(2)+" · RVOL: "+Number(item.rvol).toFixed(2)+" · Expires: "+(item.expires_at||"—");
 $("signalConfirmNotice").textContent="Paper order submission is not released yet. This confirmation currently displays the signal only; it does not submit an order. Live mode remains locked until authenticated approval, risk sizing and protective exits are implemented and tested.";
 $("signalConfirm").classList.remove("hidden");
}
$("closeSignalConfirm").onclick=()=>$("signalConfirm").classList.add("hidden");
$("choosePaper").onclick=async()=>{
 if(!pendingSignalPreview){$("signalConfirmNotice").textContent="Select an active signal first.";return;}
 $("choosePaper").disabled=true;
 $("signalConfirmNotice").textContent="Checking signal freshness and latest quote…";
 try{
  const preview=await post("/api/paper/signal-preview",{signal_id:pendingSignalPreview.signal_id,side:pendingSignalPreview.side});
  $("signalConfirmNotice").textContent="PAPER PREVIEW ONLY — "+preview.symbol+" "+preview.side+
   "\nEntry reference: "+Number(preview.entry_reference).toFixed(2)+
   " | Stop reference: "+Number(preview.stop_reference).toFixed(2)+
   " | Target reference: "+Number(preview.target_reference).toFixed(2)+
   " | Spread: "+Number(preview.spread_pct).toFixed(3)+"%"+
   "\nQuantity: not calculated. "+preview.block_reason+
   "\nNo order was submitted.";
 }catch(error){
  $("signalConfirmNotice").textContent="Preview blocked: "+error.message+" No order was submitted.";
 }finally{$("choosePaper").disabled=false;}
};
function renderSignalTable(root,items){
 root.innerHTML="";
 if(!items.length){root.textContent="No active signals.";return;}
 const table=document.createElement("table");table.style.width="100%";table.style.borderCollapse="collapse";
 const head=document.createElement("tr");
 ["Stock","Trigger","Invalidation","RVOL","Candle time","Expires","Action"].forEach(label=>{const th=document.createElement("th");th.textContent=label;th.style.textAlign="left";th.style.padding="8px 4px";head.appendChild(th);});
 table.appendChild(head);
 items.forEach(item=>{
  const row=document.createElement("tr");
  const values=[item.symbol,Number(item.trigger_price).toFixed(2),Number(item.invalidation_price).toFixed(2),Number(item.rvol).toFixed(2),item.candle_timestamp,item.expires_at];
  values.forEach(value=>{const td=document.createElement("td");td.textContent=String(value??"—");td.style.padding="8px 4px";row.appendChild(td);});
  const action=document.createElement("td"),button=document.createElement("button");
  button.type="button";button.textContent=item.side==="BUY"?"BUY":"SELL";
  button.className=item.side==="BUY"?"mode-paper":"mode-live";
  button.onclick=()=>openSignalConfirmation(item);
  action.appendChild(button);row.appendChild(action);
  row.title=item.reason||"Validated completed 5-minute signal";
  table.appendChild(row);
 });
 root.appendChild(table);
}
async function refreshSignalLists(){
 try{
  const response=await fetch("/api/strategy/signals");
  const data=await response.json();
  if(!response.ok)throw new Error(data.detail||"Unable to load signal lists");
  const active=(data.signals||[]).filter(item=>item.status==="ACTIVE");
  renderSignalTable($("buySignals"),active.filter(item=>item.side==="BUY"));
  renderSignalTable($("sellSignals"),active.filter(item=>item.side==="SELL"));
 }catch(error){
  $("buySignals").textContent="Signal list unavailable: "+error.message;
  $("sellSignals").textContent="Signal list unavailable: "+error.message;
 }
}
function renderScanResults(){
 const root=$("scanResults");root.innerHTML="";
 if(!scanCandidates.length){root.textContent="No stocks passed the scan. Check history warm-up and refresh live market quality.";renderScanSelection();return;}
 const table=document.createElement("table");table.style.width="100%";table.style.borderCollapse="collapse";
 const head=document.createElement("tr");
 ["Select","Stock","Direction","Score","LTP","RVOL","Daily move"].forEach(t=>{const th=document.createElement("th");th.textContent=t;th.style.textAlign="left";th.style.padding="8px 4px";head.appendChild(th);});table.appendChild(head);
 scanCandidates.forEach(item=>{
  const tr=document.createElement("tr"),selectCell=document.createElement("td"),cb=document.createElement("input");
  cb.type="checkbox";cb.checked=selectedScanKeys.has(item.key);cb.style.width="auto";
  cb.onchange=()=>{if(cb.checked)selectedScanKeys.add(item.key);else selectedScanKeys.delete(item.key);renderScanSelection();};
  selectCell.appendChild(cb);tr.appendChild(selectCell);
  [item.symbol,item.direction||"—",String(item.score),Number(item.last_price).toFixed(2),Number(item.rvol).toFixed(2),Number(item.daily_move_pct).toFixed(2)+"%"].forEach(value=>{const td=document.createElement("td");td.textContent=value;td.style.padding="8px 4px";tr.appendChild(td);});
  tr.title=(item.reasons||[]).join(" · ");table.appendChild(tr);
 });
 root.appendChild(table);renderScanSelection();
}
async function refreshScannerReadiness(){
 $("readinessStatus").textContent="Readiness: checking every mapped F&O stock…";
 try{
  const response=await fetch("/api/scanner/readiness");
  const data=await response.json();
  if(!response.ok)throw new Error(data.detail||"Readiness check failed");
  const worker=data.quality_refresh_worker||{};
  const workerText=worker.running
   ? " · quality worker "+(worker.last_cycle_complete?"last full cycle complete":"waiting for complete cycle")+(worker.last_cycle_duration_seconds!=null?" in "+worker.last_cycle_duration_seconds+"s":"")
   : " · quality worker stopped";
  $("readinessStatus").textContent="Live readiness: "+data.ready_count+"/"+data.universe_count+" stocks ready · feed "+data.feed_state+(data.feed_stale?" (stale)":"")+" · "+data.not_ready_count+" blocked"+workerText+". Continuous scanner "+(data.scanner_can_run_continuously?"READY":"NOT READY")+". No orders submitted.";
  $("readinessStatus").className="status "+(data.scanner_can_run_continuously?"ok":"warning");
  const detail=document.createElement("pre");detail.style.whiteSpace="pre-wrap";
  detail.textContent=data.stocks.filter(x=>!x.ready).map(x=>x.symbol+": "+(x.reasons||[x.reason||x.status]).join(", ")).join("\n")||"All mapped F&O stocks passed the current readiness checks.";
  const prior=$("readinessDetails");if(prior)prior.remove();detail.id="readinessDetails";$("readinessStatus").after(detail);
 }catch(e){$("readinessStatus").textContent="Readiness: "+e.message;}
}
$("refreshReadiness").onclick=refreshScannerReadiness;
$("runStockScan").onclick=async()=>{
 $("scanStatus").textContent="Scanner: checking eligible NSE stocks…";
 try{const data=await post("/api/strategy/scan");scanCandidates=data.candidates||[];selectedScanKeys.clear();renderScanResults();
 $("scanStatus").textContent="Scan complete · "+data.passed_count+" passed · "+data.data_ready_count+" data-ready · "+data.not_ready_count+" awaiting history/quality · "+data.unmapped_fno_count+" F&O stocks without unique cash token · "+data.universe_size+" active F&O stocks";
  await refreshSignalLists();
 }catch(e){scanCandidates=[];selectedScanKeys.clear();renderScanResults();$("scanStatus").textContent="Scanner: "+e.message;}
};
$("selectAllScan").onclick=()=>{scanCandidates.forEach(x=>selectedScanKeys.add(x.key));renderScanResults();};
$("clearScanSelection").onclick=()=>{selectedScanKeys.clear();renderScanResults();};
function setRiskStatus(message,good=false){$("riskStatus").textContent="Risk settings: "+message;$("riskStatus").className="status "+(good?"ok":"");}
function riskPayload(){
 return {
  instrument_type:$("riskInstrumentType").value,
  instrument_key:$("riskInstrumentKey").value.trim(),
  strategy:"momentum_pullback",timeframe:"5m",
  start_of_day_equity_rupees:Number($("riskEquity").value),
  risk_per_trade_pct:Number($("riskPerTrade").value),
  max_daily_loss_rupees:Number($("riskDailyLoss").value),
  max_open_positions:Number($("riskMaxPositions").value),
  quantity:Number($("riskQuantity").value),
  stop_loss_pct:Number($("riskStopLoss").value),
  target_r_multiple:Number($("riskTargetR").value),
  trading_start:$("riskStart").value,trading_end:$("riskEnd").value,
  trailing_stop_enabled:$("riskTrailing").checked,
  execution_destination:"PAPER",auto_trade_enabled:false
 };
}
function applyRiskConfig(c){
 if(!c)return;
 $("riskInstrumentType").value=c.instrument_type||"STOCK";
 $("riskInstrumentKey").value=c.instrument_key||"";
 $("riskEquity").value=c.start_of_day_equity_rupees||"";
 $("riskPerTrade").value=c.risk_per_trade_pct??0.25;
 $("riskDailyLoss").value=c.max_daily_loss_rupees??1000;
 $("riskMaxPositions").value=c.max_open_positions??2;
 $("riskQuantity").value=c.quantity??1;
 $("riskStopLoss").value=c.stop_loss_pct??1;
 $("riskTargetR").value=c.target_r_multiple??2;
 $("riskStart").value=c.trading_start||"09:30";
 $("riskEnd").value=c.trading_end||"15:00";
 $("riskTrailing").checked=c.trailing_stop_enabled!==false;
}
$("warmHistoryBatch").onclick=async()=>{
 try{
  if(!selectedKeys.length)throw new Error("Select F&O stocks first.");
  const from_date=$("historyFrom").value,to_date=$("historyTo").value;
  if(!from_date||!to_date||to_date<from_date)throw new Error("Select a valid history date range.");
  if((new Date(to_date+"T00:00:00")-new Date(from_date+"T00:00:00"))/86400000>30)throw new Error("History range cannot exceed 30 calendar days.");
  const allResults=[];
  const chunks=Math.ceil(selectedKeys.length/50);
  for(let i=0;i<selectedKeys.length;i+=50){
   const batch=selectedKeys.slice(i,i+50);
   $("historyBatchStatus").textContent="Batch history: processing batch "+(Math.floor(i/50)+1)+" of "+chunks+" ("+batch.length+" stocks)…";
   const result=await post("/api/kotak/history/5m/batch",{keys:batch,from_date,to_date});
   allResults.push(...result.results);
  }
  const counts=allResults.reduce((acc,item)=>{acc[item.status]=(acc[item.status]||0)+1;return acc;},{});
  $("historyBatchStatus").textContent="Batch history: "+allResults.length+" stocks · "+(counts.ready||0)+" warm · "+(counts.insufficient_history||0)+" insufficient · "+(counts.no_data||0)+" no data · "+(counts.failed||0)+" failed · "+(counts.skipped_existing_history||0)+" already loaded.";
  const detail=document.createElement("pre");detail.style.whiteSpace="pre-wrap";detail.textContent=allResults.map(item=>item.symbol+": "+item.status+" ("+item.total_candles+" candles)").join("\n");
  const prior=$("historyBatchDetails");if(prior)prior.remove();detail.id="historyBatchDetails";$("historyBatchStatus").after(detail);
 }catch(e){$("historyBatchStatus").textContent="Batch history: "+e.message;}
};

async function loadRiskConfig(){
 try{const r=await fetch("/api/strategy/config");const data=await r.json();if(!r.ok)throw new Error(data.detail||"Load failed");applyRiskConfig(data.config);setRiskStatus(data.config?"Saved settings loaded":"Enter your risk settings and save",true);}
 catch(e){setRiskStatus(e.message);}
}
function historyStatus(message,good=false){$("historyStatus").textContent="History: "+message;$("historyStatus").className="status "+(good?"ok":"");}
const today=new Date();
const isoDay=value=>{const y=value.getFullYear(),m=String(value.getMonth()+1).padStart(2,"0"),day=String(value.getDate()).padStart(2,"0");return y+"-"+m+"-"+day;};
$("historyTo").value=isoDay(today);
const historyStart=new Date(today);historyStart.setDate(historyStart.getDate()-30);$("historyFrom").value=isoDay(historyStart);
function qualityStatus(message,good=false){$("qualityStatus").textContent="Quality: "+message;$("qualityStatus").className="status "+(good?"ok":"");}
$("refreshQuality").onclick=async()=>{
 try{
  const key=$("riskInstrumentKey").value.trim();
  if(!key)throw new Error("Enter the NSE cash instrument catalogue key first.");
  const turnover_from_date=$("historyFrom").value,turnover_to_date=$("historyTo").value;
  if(!turnover_from_date||!turnover_to_date)throw new Error("Select the NSE turnover baseline date range.");
  const result=await post("/api/market-data/quality/refresh",{key,turnover_from_date,turnover_to_date,minimum_turnover_sessions:10});
  qualityStatus("READY · RVOL "+Number(result.rvol).toFixed(2)+" · spread "+Number(result.spread_pct).toFixed(3)+"% · NSE average turnover ₹"+Number(result.average_turnover).toLocaleString("en-IN"),true);
 }catch(e){qualityStatus(e.message);}
};
$("refreshQualityBatch").onclick=async()=>{
 try{
  if(!selectedKeys.length)throw new Error("Select F&O stocks first.");
  const turnover_from_date=$("historyFrom").value,turnover_to_date=$("historyTo").value;
  if(!turnover_from_date||!turnover_to_date||turnover_to_date<turnover_from_date)throw new Error("Select a valid NSE turnover date range.");
  if((new Date(turnover_to_date+"T00:00:00")-new Date(turnover_from_date+"T00:00:00"))/86400000>180)throw new Error("Turnover baseline range cannot exceed 180 calendar days.");
  const allResults=[];
  const chunks=Math.ceil(selectedKeys.length/50);
  for(let i=0;i<selectedKeys.length;i+=50){
   const batch=selectedKeys.slice(i,i+50);
   $("qualityBatchStatus").textContent="Batch quality: refreshing batch "+(Math.floor(i/50)+1)+" of "+chunks+" ("+batch.length+" stocks)…";
   const result=await post("/api/market-data/quality/refresh/batch",{keys:batch,turnover_from_date,turnover_to_date,minimum_turnover_sessions:10});
   allResults.push(...result.results);
  }
  const counts=allResults.reduce((acc,item)=>{acc[item.status]=(acc[item.status]||0)+1;return acc;},{});
  $("qualityBatchStatus").textContent="Batch quality: "+allResults.length+" stocks · "+(counts.ready||0)+" READY · "+(counts.not_ready||0)+" not ready · "+(counts.failed||0)+" failed. Scanner remains signal-only.";
  const detail=document.createElement("pre");detail.style.whiteSpace="pre-wrap";
  detail.textContent=allResults.map(item=>item.symbol+": "+(item.status==="ready"?"READY · RVOL "+Number(item.rvol).toFixed(2)+" · spread "+Number(item.spread_pct).toFixed(3)+"% · turnover ₹"+Number(item.average_turnover).toLocaleString("en-IN"):item.status.toUpperCase()+" · "+item.reason)).join("\n");
  const prior=$("qualityBatchDetails");if(prior)prior.remove();detail.id="qualityBatchDetails";$("qualityBatchStatus").after(detail);
 }catch(e){$("qualityBatchStatus").textContent="Batch quality: "+e.message;}
};
$("warmHistory").onclick=async()=>{
 try{
  const key=$("riskInstrumentKey").value.trim();
  if(!key)throw new Error("Enter the NSE cash instrument catalogue key first.");
  const from_date=$("historyFrom").value,to_date=$("historyTo").value;
  if(!from_date||!to_date||to_date<from_date)throw new Error("Select a valid history date range.");
  if((new Date(to_date+"T00:00:00")-new Date(from_date+"T00:00:00"))/86400000>30)throw new Error("History range cannot exceed 30 calendar days.");
  const result=await post("/api/kotak/history/5m",{key,from_date,to_date});
  historyStatus(result.loaded+" completed candles loaded; "+result.total_candles+" total; "+(result.warm?"201-candle warm-up ready":"need at least 201 candles"),result.warm);
 }catch(e){historyStatus(e.message);}
};
$("saveRisk").onclick=async()=>{
 try{
  const payload=riskPayload();
  if(!payload.instrument_key)throw new Error("Enter the selected instrument catalogue key.");
  if(!(payload.start_of_day_equity_rupees>0))throw new Error("Enter starting paper equity.");
  if(payload.max_daily_loss_rupees>payload.start_of_day_equity_rupees*0.05)throw new Error("Maximum daily loss must be no more than 5% of starting paper equity.");
  const response=await fetch("/api/strategy/config",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
  const data=await response.json();if(!response.ok)throw new Error(data.detail||"Save failed");
  applyRiskConfig(data.config);setRiskStatus("Saved successfully — PAPER mode; auto trade remains stopped",true);
 }catch(e){setRiskStatus(e.message);}
};
async function refresh(){try{const s=await (await fetch("/api/kotak/status")).json();show(s.connected?"Connected — market-data session ready":s.login_pending?"Login step completed — MPIN validation required":"Not connected",s.connected);await refreshFeed();}catch(e){}}
loadRiskConfig();refresh();refreshSignalLists();refreshLiveMasterSwitch();
</script></body></html>"""
