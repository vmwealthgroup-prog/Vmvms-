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
</style></head>
<body><main class="wrap">
<h1>VM-VMS 1.0 — Kotak Neo</h1>
<p class="muted">Market-data connection only. This dashboard does not place broker orders. VM-VMS remains PAPER mode with live execution disabled.</p>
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
<p class="muted">Refresh the official Kotak instrument master, search NSE cash equities or NIFTY/BANKNIFTY index options, select up to 50 instruments, then start the read-only market feed.</p>
<button class="secondary" id="refreshMaster">Refresh Kotak instrument master</button>
<label>Search instruments</label><input id="instrumentQuery" placeholder="RELIANCE, NIFTY, BANKNIFTY">
<label>Instrument type</label><select id="instrumentKind"><option value="ALL">All supported</option><option value="EQUITY">NSE cash</option><option value="INDEX_OPTION">Index options</option></select>
<button class="secondary" id="searchInstruments">Search</button>
<div id="instrumentResults" class="status">Connect Kotak and refresh the instrument master.</div>
<button class="primary" id="startFeed">Start market feed</button>
<button class="secondary" id="stopFeed">Stop market feed</button>
<div class="status" id="feedStatus">Feed: stopped</div>
</div>
<p class="muted warning">Security: credentials are sent only to this local VM-VMS backend, held in process memory only as needed for the session, and never written to browser storage or application logs. Do not expose this local dashboard publicly. Remote dashboard access requires authenticated HTTPS deployment first.</p>
</main>
<script>
const $=id=>document.getElementById(id);
async function post(path,body={}) {
 const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
 const data=await response.json();
 if(!response.ok) throw new Error(data.detail||"Request failed");
 return data;
}
function show(message,good=false){$("status").textContent="Status: "+message;$("status").className="status "+(good?"ok":"");}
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
let selectedSymbols=[];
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
  $("instrumentResults").innerHTML="";selectedSymbols=[];
  data.items.forEach(item=>{
   const label=document.createElement("label"),checkbox=document.createElement("input");
   checkbox.type="checkbox";checkbox.value=item.symbol;checkbox.style.width="auto";
   checkbox.onchange=()=>{
    if(checkbox.checked){if(selectedSymbols.length>=50){checkbox.checked=false;show("Maximum 50 instruments");return;}selectedSymbols.push(item.symbol);}
    else selectedSymbols=selectedSymbols.filter(x=>x!==item.symbol);
   };
   label.appendChild(checkbox);label.appendChild(document.createTextNode(" "+item.symbol+" — "+item.exchange+" — "+item.kind+(item.expiry?" — "+item.expiry:"")));
   $("instrumentResults").appendChild(label);
  });
  if(!data.items.length)$("instrumentResults").textContent="No matching instruments.";
 }catch(e){$("instrumentResults").textContent=e.message;}
}
$("refreshMaster").onclick=refreshMaster;
$("searchInstruments").onclick=searchInstruments;
$("startFeed").onclick=async()=>{
 try{const data=await post("/api/kotak/feed/start",{symbols:selectedSymbols});$("feedStatus").textContent="Feed: "+data.subscribed_instruments+" instruments — starting";await refreshFeed();}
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
async function refresh(){try{const s=await (await fetch("/api/kotak/status")).json();show(s.connected?"Connected — market-data session ready":s.login_pending?"Login step completed — MPIN validation required":"Not connected",s.connected);await refreshFeed();}catch(e){}}
refresh();
</script></body></html>"""
