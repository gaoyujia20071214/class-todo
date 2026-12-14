#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""班级待办 · 完全隔离版服务器
   每个同学凭自己的令牌（token）只能看自己的待办，看不到其他人的任何数据。
   - 无登录 = 只能看到"登录"页面
   - 令牌 = 12 位随机串，由班长在管理页生成并分发
   - 管理页需要 ADMIN_TOKEN
"""
import hashlib, json, os, re, secrets, secrets as _sec, threading
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse, parse_qs

TZ = timezone(timedelta(hours=8))
ROOT = Path(os.environ.get("DATA_DIR") or (Path(__file__).resolve().parent / "data"))
USERS = ROOT / "users"
_BASE = Path(__file__).resolve().parent
_STATIC = Path(os.environ.get("STATIC_DIR") or (_BASE / "static"))
if not _STATIC.is_dir():
    _STATIC = _BASE          # 文件被拍平到根目录时的回退
STATIC = _STATIC
USERS.mkdir(parents=True, exist_ok=True)

ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN") or ""
# 如果没设，就固定一个，班长首次看得到
ADMIN_FILE = ROOT / ".admin_token"
if not ADMIN_TOKEN:
    if ADMIN_FILE.exists():
        ADMIN_TOKEN = ADMIN_FILE.read_text(encoding="utf-8").strip()
    else:
        ADMIN_TOKEN = secrets.token_urlsafe(12)
        ADMIN_FILE.write_text(ADMIN_TOKEN, encoding="utf-8")

LOCK = threading.Lock()


# ---------------- 存储 ----------------
def udir(name):
    safe = re.sub(r"[^\w\u4e00-\u9fa5.-]", "_", (name or "").strip())[:40]
    return USERS / (safe or "anon")


def load_user(name):
    f = udir(name) / "data.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"name": name, "class": "", "tasks": [], "stats": {},
            "last_sync": None, "token": ""}


def save_user(name, obj):
    d = udir(name)
    d.mkdir(parents=True, exist_ok=True)
    obj["updated"] = datetime.now(TZ).isoformat(timespec="seconds")
    (d / "data.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                                 encoding="utf-8")


def all_users_meta():
    out = []
    if not USERS.exists():
        return out
    for p in sorted(USERS.iterdir()):
        f = p / "data.json"
        if not f.exists():
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "name": j.get("name", p.name), "cls": j.get("class", ""),
            "token": j.get("token", ""), "total": len(j.get("tasks", [])),
            "last_sync": j.get("last_sync"), "updated": j.get("updated"),
        })
    out.sort(key=lambda x: x["name"])
    return out


def ensure_token(name):
    """给用户分配令牌（幂等）"""
    u = load_user(name)
    if not u.get("token"):
        u["token"] = secrets.token_urlsafe(9)
        u["name"] = name
        save_user(name, u)
    return u["token"]


def find_by_token(tok):
    """按令牌找用户；返回 (name, user) 或 (None, None)"""
    if not tok:
        return None, None
    if not USERS.exists():
        return None, None
    for p in USERS.iterdir():
        f = p / "data.json"
        if not f.exists():
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if j.get("token") and secrets.compare_digest(str(j["token"]), str(tok)):
            return j.get("name", p.name), j
    return None, None


# ---------------- 页面 ----------------
LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>我的待办</title>
<meta name="theme-color" content="#0a0f19">
<link rel="apple-touch-icon" href="/icon-192.png">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;
background:radial-gradient(1100px 560px at 15% -10%,#1e3a5f 0%,transparent 56%),
radial-gradient(820px 460px at 88% -4%,#3b1f5e 0%,transparent 52%),#0a0f19;
color:#e6edf7;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px}
.box{width:100%;max-width:400px;background:rgba(255,255,255,.055);
border:1px solid rgba(255,255,255,.1);border-radius:20px;padding:34px 28px;backdrop-filter:blur(10px)}
h1{font-size:23px;font-weight:800;margin-bottom:8px;
background:linear-gradient(92deg,#7dd3fc,#a78bfa);-webkit-background-clip:text;
background-clip:text;color:transparent}
p{font-size:12.5px;color:#8ba3c7;line-height:1.75;margin-bottom:22px}
label{display:block;font-size:12px;color:#93a7c6;margin-bottom:7px}
input{width:100%;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.13);
border-radius:12px;padding:13px 15px;color:#e6edf7;outline:none;font-size:15px;
letter-spacing:1px;font-family:ui-monospace,Menlo,monospace}
input:focus{border-color:#38bdf8;background:rgba(255,255,255,.1)}
button{width:100%;margin-top:16px;background:linear-gradient(92deg,#0284c7,#7c3aed);
border:0;color:#fff;padding:13px;border-radius:12px;cursor:pointer;
font-weight:700;font-size:15px}
button:active{transform:scale(.985)}
.err{color:#f87171;font-size:12.5px;margin-top:12px;min-height:18px;text-align:center}
.tip{margin-top:20px;padding-top:16px;border-top:1px solid rgba(255,255,255,.08);
font-size:11.5px;color:#5f7492;line-height:1.8}
</style></head><body>
<div class="box">
  <h1>我的待办</h1>
  <p>输入班长发给你的访问码，<br>只能看到你自己的待办清单。</p>
  <label>访问码</label>
  <input id="tk" placeholder="粘贴访问码" autocomplete="off" autocapitalize="off" spellcheck="false">
  <button id="go">进入</button>
  <div class="err" id="er"></div>
  <div class="tip">访问码只对应你一个人。<br>浏览器会记住，下次直接打开即可。</div>
</div>
<script>
const $=i=>document.getElementById(i);
// 已存则直接进
const saved=localStorage.getItem('todo_token');
if(saved){location.replace('/me?t='+encodeURIComponent(saved));}
$('go').onclick=()=>{
  const v=$('tk').value.trim();
  if(!v){$('er').textContent='请输入访问码';return}
  localStorage.setItem('todo_token',v);
  location.href='/me?t='+encodeURIComponent(v);
};
$('tk').onkeydown=e=>{if(e.key==='Enter')$('go').click()};
</script></body></html>
"""

ME_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>我的待办</title>
<link rel="manifest" href="/static/manifest.json">
<meta name="theme-color" content="#0a0f19">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="我的待办">
<link rel="apple-touch-icon" href="/icon-192.png">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:"Microsoft YaHei","PingFang SC",system-ui,sans-serif;
background:radial-gradient(1100px 560px at 12% -12%,#1e3a5f 0%,transparent 56%),
radial-gradient(820px 460px at 92% -4%,#3b1f5e 0%,transparent 52%),#0a0f19;
color:#e6edf7;min-height:100vh;padding:20px 15px 40px}
.wrap{max-width:760px;margin:0 auto}
.hd{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:18px}
h1{font-size:23px;font-weight:800;
background:linear-gradient(92deg,#7dd3fc,#a78bfa 62%,#f0abfc);
-webkit-background-clip:text;background-clip:text;color:transparent}
.sub{font-size:12px;color:#7f93b3;margin-top:6px;line-height:1.7}
.out{background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.1);
color:#9fb3cd;padding:7px 13px;border-radius:18px;cursor:pointer;font-size:12px;white-space:nowrap}
.sums{display:grid;grid-template-columns:repeat(4,1fr);gap:9px;margin-bottom:16px}
.sum{background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.08);
border-radius:13px;padding:13px 8px;text-align:center}
.sum b{display:block;font-size:25px;line-height:1.15;font-variant-numeric:tabular-nums}
.sum span{font-size:11px;color:#8ba3c7}
.s1 b{color:#f87171}.s2 b{color:#fbbf24}.s3 b{color:#38bdf8}.s4 b{color:#4ade80}
.box{display:flex;gap:8px;margin-bottom:14px}
.box input{flex:1;background:rgba(255,255,255,.07);border:1px solid rgba(255,255,255,.12);
border-radius:20px;padding:11px 16px;color:#e6edf7;outline:none;font-size:13.5px}
.box input:focus{border-color:#38bdf8}
.box button{background:linear-gradient(92deg,#0284c7,#7c3aed);border:0;color:#fff;
padding:0 20px;border-radius:20px;cursor:pointer;font-weight:700;font-size:13.5px}
.bar{display:flex;gap:7px;flex-wrap:wrap;margin-bottom:14px}
.bar button{background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.1);
color:#c7d5ea;padding:7px 14px;border-radius:18px;cursor:pointer;font-size:12.5px}
.bar button.on{background:linear-gradient(92deg,#0284c7,#7c3aed);border-color:transparent;color:#fff;font-weight:600}
.grp{font-size:12.5px;color:#8ba3c7;margin:20px 0 9px;padding-left:10px;border-left:3px solid #7c3aed}
.card{display:flex;gap:11px;align-items:flex-start;background:rgba(255,255,255,.05);
border:1px solid rgba(255,255,255,.085);border-radius:13px;padding:13px 15px;margin-bottom:8px;
animation:in .2s ease both}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.card:hover{border-color:rgba(125,211,252,.4);background:rgba(255,255,255,.075)}
.card.done{opacity:.4}.card.done .tt{text-decoration:line-through}
.ck{appearance:none;width:21px;height:21px;flex:0 0 21px;border:2px solid #5b7296;
border-radius:6px;cursor:pointer;margin-top:2px;position:relative;transition:.15s}
.ck:checked{background:#4ade80;border-color:#4ade80}
.ck:checked::after{content:"✓";position:absolute;left:2px;top:-3px;color:#0a0f19;font-weight:800;font-size:15px}
.bd{flex:1;min-width:0}
.tt{font-size:14.5px;line-height:1.55;word-break:break-word}
.hot{display:inline-block;font-size:10px;font-weight:700;color:#fff;
background:linear-gradient(92deg,#dc2626,#f97316);padding:1px 7px;border-radius:8px;margin-right:6px}
.mt{margin-top:7px;display:flex;gap:9px;flex-wrap:wrap;align-items:center;font-size:11.5px;color:#8ba3c7}
.tag{padding:2px 8px;border-radius:9px;font-weight:600}
.tag.QQ{background:#0c4a6e;color:#7dd3fc}
.tag.微信{background:#14532d;color:#86efac}
.tag.手动{background:#4c1d95;color:#ddd6fe}
.due{color:#fbbf24}.late{color:#f87171;font-weight:700}
.empty{text-align:center;padding:46px 18px;color:#7f93b3;
border:1px dashed rgba(255,255,255,.14);border-radius:15px;line-height:1.9;font-size:13px}
.empty b{color:#a78bfa}
footer{text-align:center;color:#4d5f7a;font-size:11px;margin-top:22px;line-height:1.9}
@media(max-width:640px){h1{font-size:20px}.sums{grid-template-columns:repeat(2,1fr)}
.sum b{font-size:22px}.tt{font-size:14px}}
</style></head><body><div class="wrap">
<div class="hd"><div><h1 id="ttl">我的待办</h1>
<div class="sub" id="sub">只显示你自己的清单</div></div>
<button class="out" id="out">退出</button></div>
<div class="sums">
<div class="sum s1"><b id="s1">0</b><span>已逾期</span></div>
<div class="sum s2"><b id="s2">0</b><span>今天</span></div>
<div class="sum s3"><b id="s3">0</b><span>待处理</span></div>
<div class="sum s4"><b id="s4">0</b><span>已完成</span></div>
</div>
<div class="box"><input id="nt" placeholder="加一条待办…"><button id="ab">添加</button></div>
<div class="bar" id="bar">
<button data-f="all" class="on">全部</button><button data-f="open">待处理</button>
<button data-f="today">今天</button><button data-f="overdue">逾期</button>
<button data-f="done">完成</button><button data-f="QQ">QQ</button><button data-f="微信">微信</button>
</div>
<div id="list"></div>
<footer>数据仅自己可见 · 不上传聊天原文</footer>
</div>
<script>
const $=i=>document.getElementById(i);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const TK=localStorage.getItem('todo_token')||new URLSearchParams(location.search).get('t')||'';
if(!TK){location.replace('/')}
let filter='all',tasks=[],me={};
function dstat(due){
  if(!due)return{k:'none',txt:''};
  const d=new Date(due);if(isNaN(d))return{k:'none',txt:due};
  const now=new Date(),t0=new Date(now.getFullYear(),now.getMonth(),now.getDate());
  const dd=new Date(d.getFullYear(),d.getMonth(),d.getDate());
  const day=Math.round((dd-t0)/86400000);
  const hm=String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0');
  if(d<now)return{k:'overdue',txt:(d.getMonth()+1)+'-'+(d.getDate())+' '+hm+' 逾期'};
  if(day===0)return{k:'today',txt:'今天 '+hm};
  if(day===1)return{k:'tomorrow',txt:'明天 '+hm};
  return{k:'future',txt:(d.getMonth()+1)+'-'+(d.getDate())+' '+hm};
}
async function load(){
  try{
    const r=await fetch('/api/me?t='+encodeURIComponent(TK),{cache:'no-store'});
    if(r.status===401){localStorage.removeItem('todo_token');location.replace('/');return}
    const d=await r.json();
    me=d;tasks=d.tasks||[];
    if(d.name){$('ttl').textContent=d.name+' 的待办';
      $('sub').textContent='只显示你自己的清单'+(d['class']?' · '+d['class']:'');}
    render();
  }catch(e){}
}
function render(){
  let over=0,today=0,open_=0,done=0;
  tasks.forEach(t=>{if(t.done){done++;return}open_++;
    const s=dstat(t.due);if(s.k==='overdue')over++;else if(s.k==='today')today++;});
  $('s1').textContent=over;$('s2').textContent=today;
  $('s3').textContent=open_;$('s4').textContent=done;
  const shown=tasks.filter(t=>{
    if(filter==='all')return true;
    if(filter==='open')return !t.done;
    if(filter==='done')return t.done;
    if(filter==='today')return !t.done&&dstat(t.due).k==='today';
    if(filter==='overdue')return !t.done&&dstat(t.due).k==='overdue';
    return (t.src||'').includes(filter);
  });
  const G={overdue:[],today:[],tomorrow:[],future:[],none:[],done:[]};
  shown.forEach(t=>{t.done?G.done.push(t):G[dstat(t.due).k].push(t)});
  const GN={overdue:'⚠ 已逾期',today:'⚡ 今天必须做',tomorrow:'🟡 明天',
            future:'📅 接下来',none:'📋 未定时间',done:'✅ 已完成'};
  let h='';
  for(const k of ['overdue','today','tomorrow','future','none','done']){
    const g=G[k];if(!g.length)continue;
    h+='<div class="grp">'+GN[k]+' ('+g.length+')</div>';
    g.forEach(t=>{
      const s=dstat(t.due),src=(t.src||'').split('·')[0];
      h+='<div class="card'+(t.done?' done':'')+'">'+
        '<input type="checkbox" class="ck" '+(t.done?'checked':'')+' data-i="'+esc(t.id||'')+'">'+
        '<div class="bd"><div class="tt">'+(t.pri>=5?'<span class="hot">紧急</span>':'')+esc(t.title||'')+'</div>'+
        '<div class="mt">'+(src?'<span class="tag '+esc(src)+'">'+esc(src)+'</span>':'')+
        (s.txt?'<span class="'+(s.k==='overdue'?'late':'due')+'">'+esc(s.txt)+'</span>':'')+
        '</div></div></div>';
    });
  }
  $('list').innerHTML=h||'<div class="empty">还没有待办。<br>双击电脑上的 <b>待办同步.exe</b> 同步一次。</div>';
  document.querySelectorAll('.ck').forEach(c=>{
    c.onchange=async()=>{
      await fetch('/api/toggle',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({t:TK,id:c.dataset.i})});
      load();
    };
  });
}
$('bar').onclick=e=>{const b=e.target.closest('button');if(!b)return;
  filter=b.dataset.f;
  document.querySelectorAll('#bar button').forEach(x=>x.classList.toggle('on',x===b));
  render();};
$('ab').onclick=async()=>{
  const v=$('nt').value.trim();if(!v)return;
  await fetch('/api/add',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({t:TK,title:v})});
  $('nt').value='';load();};
$('nt').onkeydown=e=>{if(e.key==='Enter')$('ab').click()};
$('out').onclick=()=>{localStorage.removeItem('todo_token');location.replace('/')};
load();setInterval(load,3000);
if('serviceWorker' in navigator&&location.protocol.startsWith('http'))
  navigator.serviceWorker.register('/sw.js').catch(()=>{});
</script></body></html>
"""

ADMIN_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>管理 · 访问码分发</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei",system-ui,sans-serif;background:#0a0f19;color:#e6edf7;padding:22px 16px}
.wrap{max-width:820px;margin:0 auto}
h1{font-size:21px;margin-bottom:6px;color:#7dd3fc}
.sub{font-size:12px;color:#7f93b3;margin-bottom:18px;line-height:1.8}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:10px 8px;text-align:left;border-bottom:1px solid rgba(255,255,255,.08)}
th{color:#8ba3c7;font-size:11.5px;font-weight:600}
td{color:#d5e0ee}
code{background:rgba(125,211,252,.13);color:#7dd3fc;padding:3px 8px;border-radius:6px;
font-family:ui-monospace,monospace;font-size:12px;user-select:all}
.empty{text-align:center;padding:40px;color:#7f93b3;font-size:13px}
.tip{margin-top:20px;padding:14px;background:rgba(255,255,255,.05);
border:1px solid rgba(255,255,255,.08);border-radius:12px;font-size:12px;color:#8ba3c7;line-height:1.9}
</style></head><body><div class="wrap">
<h1>访问码分发</h1>
<div class="sub">把每个人的访问码单独发给他。<br>对方只能看到自己那一份，看不到别人。</div>
<div id="tb"></div>
<div class="tip">
发给同学的说法示例：<br><br>
「在浏览器打开 <b style="color:#7dd3fc" id="host"></b>，<br>
输入访问码 <b style="color:#a78bfa">xxxxx</b> 就能看到你的待办。」
</div>
</div>
<script>
const $=i=>document.getElementById(i);
$('host').textContent=location.origin;
async function load(){
  const r=await fetch('/api/admin/users',{cache:'no-store'});
  if(r.status===401){document.body.innerHTML='<div class="wrap"><h1>无权限</h1><div class="sub">请在地址后加 ?k=管理令牌</div></div>';return}
  const d=await r.json();const us=d.users||[];
  if(!us.length){$('tb').innerHTML='<div class="empty">还没有人同步过。<br>等同学运行待办同步.exe 之后，这里会出现他们的访问码。</div>';return}
  $('tb').innerHTML='<table><tr><th>名字</th><th>班级</th><th>访问码</th><th>待办</th><th>最后同步</th></tr>'+
    us.map(u=>'<tr><td>'+u.name+'</td><td>'+(u.cls||'-')+'</td>'+
    '<td><code>'+u.token+'</code></td><td>'+u.total+'</td>'+
    '<td style="color:#7f93b3;font-size:11.5px">'+(u.last_sync||'-')+'</td></tr>').join('')+'</table>';
}
load();
</script></body></html>
"""


class H(BaseHTTPRequestHandler):
    def _send(self, body, ctype, code=200):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", code)

    def _admin_ok(self, qs):
        k = (qs.get("k") or [""])[0]
        return bool(k) and secrets.compare_digest(k, ADMIN_TOKEN)

    def do_GET(self):
        u = urlparse(self.path)
        p, qs = u.path, parse_qs(u.query)

        if p in ("/", "/index.html"):
            self._send(LOGIN_PAGE, "text/html; charset=utf-8")
        elif p == "/me":
            self._send(ME_PAGE, "text/html; charset=utf-8")
        elif p == "/admin":
            if not self._admin_ok(qs):
                self._send(ADMIN_PAGE if False else "<h1>401</h1>", "text/html; charset=utf-8", 401)
            else:
                self._send(ADMIN_PAGE, "text/html; charset=utf-8")

        elif p == "/api/me":
            tok = (qs.get("t") or [""])[0]
            with LOCK:
                nm, j = find_by_token(tok)
            if not nm:
                self._json({"ok": False}, 401); return
            # 只返回本人数据，剥离敏感字段
            self._json({"name": j.get("name"), "class": j.get("class", ""),
                        "tasks": j.get("tasks", []),
                        "stats": j.get("stats", {}),
                        "last_sync": j.get("last_sync")})

        elif p == "/api/admin/users":
            if not self._admin_ok(qs):
                self._json({"ok": False}, 401); return
            with LOCK:
                self._json({"users": all_users_meta()})

        elif p == "/healthz":
            self._json({"ok": True, "users": len(all_users_meta())})
        elif p == "/static/manifest.json":
            f = STATIC / "manifest.json"
            self._send(f.read_bytes() if f.exists() else b"{}",
                       "application/manifest+json; charset=utf-8")
        elif p == "/sw.js":
            f = STATIC / "sw.js"
            self._send(f.read_bytes() if f.exists() else b"",
                       "application/javascript; charset=utf-8")
        elif p in ("/icon-192.png", "/icon-512.png"):
            f = STATIC / p.lstrip("/")
            if f.exists():
                self._send(f.read_bytes(), "image/png")
            else:
                self._send(b"", "text/plain", 404)
        else:
            self._send(b"404", "text/plain", 404)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_POST(self):
        p = urlparse(self.path).path
        n = int(self.headers.get("Content-Length", "0") or 0)
        try:
            d = json.loads(self.rfile.read(n).decode("utf-8", "ignore") if n else "{}")
        except Exception:
            d = {}

        # 采集端上报：首次自动分配令牌并回传
        if p == "/api/push":
            name = (d.get("user") or "").strip()
            if not name:
                self._json({"ok": False, "err": "no user"}, 400); return
            with LOCK:
                cur = load_user(name)
                cur["name"] = name
                if d.get("class"):
                    cur["class"] = d["class"]
                if not cur.get("token"):
                    cur["token"] = secrets.token_urlsafe(9)
                old = {t.get("id"): t.get("done") for t in cur.get("tasks", [])}
                tasks = d.get("tasks", [])
                for t in tasks:
                    if old.get(t.get("id")):
                        t["done"] = True
                cur["tasks"] = tasks
                cur["stats"] = d.get("stats", {})
                cur["last_sync"] = d.get("last_sync") or datetime.now(TZ).isoformat(timespec="seconds")
                save_user(name, cur)
                tok = cur["token"]
            self._json({"ok": True, "tasks": len(tasks), "token": tok})

        elif p == "/api/toggle":
            tok = d.get("t", "")
            with LOCK:
                nm, u2 = find_by_token(tok)
                if not nm:
                    self._json({"ok": False}, 401); return
                for t in u2.get("tasks", []):
                    if t.get("id") == d.get("id"):
                        t["done"] = not t.get("done"); break
                save_user(nm, u2)
            self._json({"ok": True})

        elif p == "/api/add":
            tok = d.get("t", "")
            title = (d.get("title") or "").strip()
            with LOCK:
                nm, u2 = find_by_token(tok)
                if not nm:
                    self._json({"ok": False}, 401); return
                if title:
                    u2.setdefault("tasks", []).append({
                        "id": "m%x" % (abs(hash(title)) & 0xFFFFFFFF),
                        "title": title[:150], "src": "手动", "due": "",
                        "pri": 3, "done": False})
                    save_user(nm, u2)
            self._json({"ok": True})

        else:
            self._json({"ok": False}, 404)

    def log_message(self, *a):
        pass


def main():
    port = int(os.environ.get("PORT", "8770"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), H)
    print("隔离版服务已启动  端口 %d" % port)
    print("管理令牌: %s" % ADMIN_TOKEN)
    print("管理页: /admin?k=%s" % ADMIN_TOKEN)
    srv.serve_forever()


if __name__ == "__main__":
    main()
