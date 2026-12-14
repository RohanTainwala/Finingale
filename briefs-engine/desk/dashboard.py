"""Builds the live dashboard: one self-contained HTML page, rewritten every
cycle and refreshed in the browser automatically."""
from __future__ import annotations

import datetime as dt
import json

from .sources import IST

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Desk Monitor</title>
<style>
:root{--bg:#f4f5f7;--card:#fff;--ink:#141a21;--muted:#5d6874;--line:#e3e6ea;--chip:#eef1f4;
--high:#c62828;--med:#d97706;--low:#9aa3ad;--long:#0f7b4f;--short:#b42318;--accent:#0b4f7c;--warn:#fff4e0;--warnline:#f1c27d}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0f1318;--card:#171c23;--ink:#e6e9ee;--muted:#9aa4b0;
--line:#28303a;--chip:#212833;--accent:#6cb4ee;--long:#3ccf8e;--short:#ff7a6e;--warn:#2b2414;--warnline:#6b5420}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 -apple-system,Segoe UI,Roboto,Arial,sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center}
h1{font-size:16px;margin:0;font-weight:700}h1 span{color:var(--muted);font-weight:500}
.meta{color:var(--muted);font-size:12.5px}.ok{color:var(--long)}.bad{color:var(--high)}
.wrap{max-width:1400px;margin:0 auto;padding:14px 16px 40px}
.warn{background:var(--warn);border:1px solid var(--warnline);border-radius:8px;padding:8px 12px;margin-bottom:12px;font-size:13px}
.warn div+div{margin-top:3px}
.filters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:12px}
.filters input,.filters select{font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:7px;background:var(--card);color:var(--ink)}
.filters input{flex:1 1 220px;min-width:0}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:7px;overflow:hidden;background:var(--card)}
.seg button{font:inherit;border:0;background:none;color:var(--muted);padding:6px 11px;cursor:pointer}
.seg button.on{background:var(--chip);color:var(--ink);font-weight:600}
.grid{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);gap:14px}
@media (max-width:900px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:4px 0}
.card h2{font-size:12px;letter-spacing:.07em;text-transform:uppercase;color:var(--muted);margin:10px 14px 6px;display:flex;justify-content:space-between}
.item{display:grid;grid-template-columns:12px 64px minmax(0,1fr);gap:4px 10px;padding:9px 14px;border-top:1px solid var(--line)}
.dot{width:9px;height:9px;border-radius:50%;margin-top:6px}.dot.high{background:var(--high)}.dot.medium{background:var(--med)}.dot.low{background:var(--low)}
.time{color:var(--muted);font-size:12.5px;font-variant-numeric:tabular-nums}
.sym{display:inline-block;font-weight:700;font-size:12px;padding:1px 7px;border-radius:5px;background:var(--chip);cursor:pointer;margin-right:4px}
.sym.tag{color:var(--accent);font-weight:600}.sym.long{color:var(--long)}.sym.short{color:var(--short)}
.lbl{font-size:12px;color:var(--muted);margin-left:2px}
.subj{margin-top:2px;overflow-wrap:anywhere}.subj a{color:var(--ink);text-decoration:none}.subj a:hover{text-decoration:underline}
.sum{margin-top:3px;color:var(--ink);font-size:13px;border-left:3px solid var(--accent);padding-left:8px}
.src{font-size:12px;color:var(--muted)}
.empty{padding:16px 14px;color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;color:var(--muted);font-weight:500;font-size:12px;padding:6px 14px;border-top:1px solid var(--line)}
td{padding:7px 14px;border-top:1px solid var(--line);vertical-align:top}
tr.pos{cursor:pointer}tr.pos:hover td{background:var(--chip)}
.n{font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.cnt{display:inline-block;min-width:20px;text-align:center;border-radius:9px;font-size:11.5px;font-weight:700;padding:0 6px;color:#fff}
.cnt.high{background:var(--high)}.cnt.medium{background:var(--med)}
.co{color:var(--muted);font-size:12px}
.latest{color:var(--muted);font-size:12px;overflow-wrap:anywhere}
.ev{display:flex;gap:10px;padding:8px 14px;border-top:1px solid var(--line)}
.ev b{min-width:74px;font-variant-numeric:tabular-nums}
.side>.card+.card{margin-top:14px}
footer{color:var(--muted);font-size:12px;margin-top:18px}
@media (max-width:560px){.item{grid-template-columns:10px minmax(0,1fr)}.item .time{grid-column:2}.item .body{grid-column:2}
.hide-sm{display:none}td,th{padding:7px 8px}}
</style></head><body>
<header><h1>Finingale <span>Desk Monitor</span><span id="ttl"></span></h1>
<div class="meta" id="upd"></div><div class="meta" id="health"></div></header>
<div class="wrap">
<div id="warn"></div>
<div class="filters">
  <input id="q" type="search" placeholder="Filter by symbol, company or text…" aria-label="Filter">
  <select id="acct" aria-label="Account" hidden><option value="">All accounts</option></select>
  <select id="book" aria-label="Book"><option value="">All books</option></select>
  <div class="seg" id="scope"><button data-v="all" class="on">All news</button><button data-v="stocks">Stocks only</button></div>
  <div class="seg" id="lvl"><button data-v="high">High</button><button data-v="medium" class="on">High + medium</button><button data-v="low">All</button></div>
  <div class="seg" id="win"><button data-v="today">Today</button><button data-v="24" class="on">24h</button><button data-v="168">7 days</button></div>
</div>
<div class="grid">
  <section class="card"><h2><span>Live feed: your stocks, sectors &amp; market</span><span id="fcount"></span></h2><div id="feed"></div></section>
  <div class="side">
    <section class="card"><h2><span>Your book</span><span id="pcount"></span></h2>
      <table><thead><tr><th>Position</th><th class="n">Qty</th><th class="hide-sm">Book</th><th class="n">24h</th></tr></thead><tbody id="pos"></tbody></table></section>
    <section class="card"><h2><span>Coming up</span></h2><div id="events"></div></section>
  </div>
</div>
<footer>Sources: NSE corporate filings feeds and public news RSS, matched to your positions on this machine. Factual information only. Positions are entered by the desk; check the sheet if something looks missing.</footer>
</div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const RANK={low:0,medium:1,high:2};
const st={q:'',book:'',acct:'',lvl:'medium',win:'24',scope:'all'};
const MULTI=Object.keys(D.accounts).length>1;
try{Object.assign(st,JSON.parse(decodeURIComponent(location.hash.slice(1))||'{}'))}catch(e){}
const pos={};D.positions.forEach(p=>{if(!pos[p.symbol])pos[p.symbol]=p});
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmtT=iso=>{const d=new Date(iso);return d.toLocaleString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',hour12:false,day:'2-digit',month:'short'})};
const now=new Date(D.now);
function inWin(iso){const t=new Date(iso);if(st.win==='today'){const k=x=>x.toLocaleDateString('en-CA',{timeZone:'Asia/Kolkata'});return k(t)===k(now)}return (now-t)/36e5<=+st.win}
function matchQ(it){if(!st.q)return true;const q=st.q.toLowerCase();return (it.symbols.join(' ')+' '+it.subject+' '+it.company+' '+(it.summary||'')).toLowerCase().includes(q)}
function matchAcct(syms){if(!st.acct)return true;const A=D.accounts[st.acct];if(!A)return true;
  return syms.some(s=>A.symbols.includes(s)||s==='@MARKET'||(s.startsWith('@SECTOR:')&&A.books.includes(s.slice(8))))}
function matchBook(syms){return !st.book||syms.some(s=>(pos[s]&&pos[s].book===st.book)||s==='@SECTOR:'+st.book)}
function chip(s){if(s.startsWith('@'))return `<span class="sym tag" data-s="${esc(s)}">${esc(s==='@MARKET'?'MARKET':s.slice(8))}</span>`;const p=pos[s];return `<span class="sym ${p?p.side:''}" data-s="${esc(s)}" title="${p?esc(p.side+' '+p.qty_fmt):''}">${esc(s)}</span>`}
function render(){
  location.hash=encodeURIComponent(JSON.stringify(st));
  document.getElementById('q').value=st.q;document.getElementById('book').value=st.book;
  for(const id of['lvl','win','scope'])document.querySelectorAll('#'+id+' button').forEach(b=>b.classList.toggle('on',b.dataset.v===st[id]));
  const items=D.items.filter(it=>(st.scope==='all'||it.symbols.some(s=>!s.startsWith('@')))&&RANK[it.level]>=RANK[st.lvl]&&inWin(it.published)&&matchQ(it)&&matchBook(it.symbols)&&matchAcct(it.symbols));
  document.getElementById('fcount').textContent=items.length+' items';
  document.getElementById('feed').innerHTML=items.length?items.map(it=>`<div class="item"><span class="dot ${it.level}"></span>
   <span class="time">${fmtT(it.published)}</span><div class="body"><div>${it.symbols.map(chip).join('')}<span class="lbl">${esc(it.label)}</span></div>
   <div class="subj">${it.url?`<a href="${esc(it.url)}" target="_blank" rel="noopener">${esc(it.subject)}</a>`:esc(it.subject)}</div>
   ${it.summary?`<div class="sum">${esc(it.summary)}</div>`:''}<div class="src">${esc(it.feed)}${it.more?` · +${it.more} similar`:''}</div></div></div>`).join('')
   :'<div class="empty">Nothing in this window for your book. Widen the time window or level.</div>';
  const today=D.items.filter(it=>(now-new Date(it.published))/36e5<=24);
  const ps=D.positions.filter(p=>(!st.acct||p.account===st.acct)&&matchBook([p.symbol])&&(!st.q||(p.symbol+' '+p.company).toLowerCase().includes(st.q.toLowerCase())));
  document.getElementById('pcount').textContent=ps.length+' positions';
  document.getElementById('pos').innerHTML=ps.map(p=>{const mine=today.filter(i=>i.symbols.includes(p.symbol));
   const h=mine.filter(i=>i.level==='high').length,m=mine.filter(i=>i.level==='medium').length;const last=D.items.find(i=>i.symbols.includes(p.symbol));
   return `<tr class="pos" data-s="${esc(p.symbol)}"><td>${chip(p.symbol)}<div class="co">${esc(p.company)}${MULTI?` · <b>${esc(p.account)}</b>`:''}</div>${last?`<div class="latest">${fmtT(last.published)} · ${esc(last.label)}</div>`:''}</td>
   <td class="n">${p.side==='short'?'−':''}${esc(p.qty_fmt)}</td><td class="hide-sm">${esc(p.book)}</td>
   <td class="n">${h?`<span class="cnt high">${h}</span> `:''}${m?`<span class="cnt medium">${m}</span>`:''}${!h&&!m?'<span class="co">—</span>':''}</td></tr>`}).join('');
  const ev=D.events.filter(e=>matchBook(e.symbols)&&matchAcct(e.symbols.filter(s=>!s.startsWith('@'))));
  document.getElementById('events').innerHTML=ev.length?ev.map(e=>`<div class="ev"><b>${esc(e.date_fmt)}</b><div>${e.symbols.map(chip).join('')}<span class="lbl">${esc(e.label)}</span><div class="subj">${esc(e.subject)}</div></div></div>`).join('')
   :'<div class="empty">No board meetings or record dates found for your book in the next 14 days.</div>';
}
function inWinToday(iso){const k=x=>x.toLocaleDateString('en-CA',{timeZone:'Asia/Kolkata'});return k(new Date(iso))===k(now)}
document.getElementById('upd').textContent='Updated '+new Date(D.now).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false})+' IST · refreshes every '+D.refresh+'s';
const bad=Object.entries(D.health).filter(([k,v])=>!String(v).startsWith('ok'));
document.getElementById('health').innerHTML=bad.length?`<span class="bad" title="${esc(bad.map(([k,v])=>k+': '+v).join('\n'))}">● ${bad.length} source${bad.length>1?'s':''} not responding</span>`:`<span class="ok">● All ${Object.keys(D.health).length} sources OK</span>`;
document.getElementById('warn').innerHTML=D.warnings.length?`<div class="warn">${D.warnings.map(w=>`<div>⚠️ ${esc(w)}</div>`).join('')}</div>`:'';
const books=[...new Set(D.positions.map(p=>p.book).filter(Boolean))].sort();
document.getElementById('book').innerHTML+=books.map(b=>`<option>${esc(b)}</option>`).join('');
document.getElementById('ttl').textContent=D.title?' · '+D.title:'';
if(MULTI){const a=document.getElementById('acct');a.hidden=false;a.innerHTML+=Object.keys(D.accounts).map(x=>`<option>${esc(x)}</option>`).join('');
  a.value=st.acct;a.addEventListener('change',e=>{st.acct=e.target.value;render()})}
document.getElementById('q').addEventListener('input',e=>{st.q=e.target.value;render()});
document.getElementById('book').addEventListener('change',e=>{st.book=e.target.value;render()});
for(const id of['lvl','win','scope'])document.getElementById(id).addEventListener('click',e=>{if(e.target.dataset.v){st[id]=e.target.dataset.v;render()}});
document.addEventListener('click',e=>{const s=e.target.closest('[data-s]');if(s&&!e.target.closest('a')){st.q=st.q===s.dataset.s?'':s.dataset.s;render()}});
render();
setTimeout(()=>location.reload(),D.refresh*1000);
</script></body></html>"""


def build(positions, rows, events, warnings, health, now: dt.datetime, refresh_s: int,
          title: str = "") -> str:
    from .classify import cluster

    def row(r, dupes=()):
        return {"more": len(dupes),"id": r["id"], "published": r["published"], "symbols": json.loads(r["symbols"]),
                "level": r["level"], "label": r["label"], "subject": r["subject"],
                "company": r["company"], "summary": r["summary"], "url": r["url"], "feed": r["feed"]}
    data = {
        "now": now.isoformat(), "refresh": refresh_s, "title": title,
        "accounts": {a: {"symbols": sorted({p.symbol for p in positions if p.account == a}),
                         "books": sorted({p.book for p in positions if p.account == a and p.book})}
                     for a in sorted({p.account for p in positions})}, "warnings": warnings, "health": health,
        "positions": [{"symbol": p.symbol, "company": p.company, "side": p.side,
                       "qty_fmt": f"{p.quantity:,.0f}", "book": p.book, "trader": p.trader,
                       "account": p.account}
                      for p in sorted(positions, key=lambda p: (p.book, p.symbol, p.account))],
        "items": [row(r, d) for r, d in cluster(list(rows))],
        "events": [{"date_fmt": dt.date.fromisoformat(r["event_date"]).strftime("%a %d %b"),
                    "symbols": json.loads(r["symbols"]), "label": r["label"], "subject": r["subject"]}
                   for r in events],
    }
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return PAGE.replace("__DATA__", blob)
