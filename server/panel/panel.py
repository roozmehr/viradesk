#!/usr/bin/env python3
"""ViraDesk server panel - Powered by Roozmehr.

Single-file, standard-library-only web panel for a ViraDesk (RustDesk OSS)
server running in MikroTik containers. Reads:
  * MikroTik REST API (read-only user): relay queue rate/bytes, connection
    tracking for hbbs/hbbr ports, router resources, containers
  * hbbs SQLite database (read-only): registered devices
Stores its own history in PDATA/history.db.
"""
import base64, hashlib, hmac, html, json, os, secrets, sqlite3, ssl, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http import cookies

ENV = os.environ.get
MT_URL = ENV("MT_URL", "http://172.31.250.1:8000").rstrip("/")
MT_USER = ENV("MT_USER", "vdpanel")
MT_PASS = ENV("MT_PASS", "")
HBBS_IP = ENV("HBBS_IP", "172.31.250.2")
HBBR_IP = ENV("HBBR_IP", "172.31.250.3")
QUEUE = ENV("QUEUE_NAME", "ViraDesk relay")
DB_PATH = ENV("HBBS_DB", "/data/db_v2.sqlite3")
PDATA = ENV("PDATA", "/pdata")
PORT = int(ENV("PORT", "8090"))
INTERVAL = int(ENV("INTERVAL", "30"))
KEEP_DAYS = int(ENV("KEEP_DAYS", "90"))
VETH_HBBR = ENV("VETH_HBBR", "veth-hbbr")
VETH_HBBS = ENV("VETH_HBBS", "veth-hbbs")

os.makedirs(PDATA, exist_ok=True)
STATE = {"ok": False, "error": "در حال جمع‌آوری اولین داده‌ها...", "t": 0}
LOCK = threading.Lock()

# ---------------------------------------------------------------- MikroTik
_ctx = ssl.create_default_context()
_ctx.check_hostname = False
_ctx.verify_mode = ssl.CERT_NONE


def mt(path, body=None):
    url = MT_URL + "/rest" + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if data else "GET")
    tok = base64.b64encode(f"{MT_USER}:{MT_PASS}".encode()).decode()
    req.add_header("Authorization", "Basic " + tok)
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=15, context=_ctx) as r:
        return json.loads(r.read().decode() or "null")


def conns(ip, port):
    """Tracked connections whose reply source is ip:port (RouterOS 7.25+ keeps
    address and port in separate fields; older versions use "ip:port")."""
    path = "/ip/firewall/connection/print"
    try:
        r = mt(path, {".query": [f"reply-src-address={ip}", f"reply-src-port={port}"]}) or []
        if not r:
            r = mt(path, {".query": [f"reply-src-address={ip}:{port}"]}) or []
        return r
    except urllib.error.HTTPError:
        allc = mt("/ip/firewall/connection") or []
        out = []
        for c in allc:
            rs = c.get("reply-src-address", "")
            if rs == f"{ip}:{port}" or (rs == ip and str(c.get("reply-src-port")) == str(port)):
                out.append(c)
        return out


def src_of(c):
    a = str(c.get("src-address", ""))
    p = c.get("src-port")
    return f"{a}:{p}" if p and ":" not in a else a


def num(v):
    try:
        return int(str(v).split("/")[0])
    except Exception:
        return 0


def pair(v):
    a, _, b = str(v or "0/0").partition("/")
    try:
        return int(a or 0), int(b or 0)
    except ValueError:
        return 0, 0


def host(addr):
    a = str(addr or "")
    if a.count(":") == 0:
        return a
    if a.startswith("["):
        return a[1:].split("]")[0]
    return a.rsplit(":", 1)[0] if a.count(":") == 1 else a


# ---------------------------------------------------------------- hbbs db
def norm_ip(ip):
    ip = str(ip or "")
    return ip[7:] if ip.startswith("::ffff:") else ip


def devices():
    if not os.path.exists(DB_PATH):
        return []
    db = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    try:
        cols = [r[1] for r in db.execute("PRAGMA table_info(peer)")]
        want = [c for c in ("id", "created_at", "info", "note", "status") if c in cols]
        rows = db.execute(f"SELECT {','.join(want)} FROM peer ORDER BY created_at DESC").fetchall()
    finally:
        db.close()
    out = []
    for r in rows:
        d = dict(zip(want, r))
        ip = ""
        try:
            ip = norm_ip(json.loads(d.get("info") or "{}").get("ip", ""))
        except Exception:
            pass
        out.append({"id": d.get("id"), "created": str(d.get("created_at") or ""), "ip": ip,
                    "note": d.get("note") or ""})
    return out


# ---------------------------------------------------------------- history
def hdb():
    db = sqlite3.connect(os.path.join(PDATA, "history.db"), timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS s(ts INTEGER PRIMARY KEY, up INTEGER, down INTEGER,
                  rate_up INTEGER, rate_down INTEGER, sessions INTEGER, online INTEGER)""")
    return db


def history():
    db = hdb()
    try:
        now = int(time.time())
        rows = db.execute("SELECT ts,up,down,rate_up,rate_down,sessions,online FROM s WHERE ts>? ORDER BY ts",
                          (now - 86400,)).fetchall()
        day = [{"t": r[0], "ru": r[3], "rd": r[4], "s": r[5], "o": r[6]} for r in rows]
        all_rows = db.execute("SELECT ts,up+down FROM s WHERE ts>? ORDER BY ts",
                              (now - 31 * 86400,)).fetchall()
    finally:
        db.close()
    daily, prev = {}, None
    for ts, tot in all_rows:
        key = time.strftime("%Y-%m-%d", time.localtime(ts))
        if prev is not None:
            delta = tot - prev if tot >= prev else tot  # queue counter reset
            daily[key] = daily.get(key, 0) + max(delta, 0)
        prev = tot
    return day, [{"d": k, "b": v} for k, v in sorted(daily.items())]


# ---------------------------------------------------------------- collector
def collect():
    q = mt("/queue/simple?name=" + urllib.parse.quote(QUEUE)) or []
    q = q[0] if q else {}
    rate_up, rate_down = pair(q.get("rate"))
    up, down = pair(q.get("bytes"))
    lim_up, lim_down = pair(q.get("max-limit"))

    relay = [c for c in conns(HBBR_IP, 21117) if c.get("tcp-state", "established") == "established"]
    hb = conns(HBBS_IP, 21116)
    udp = [c for c in hb if c.get("protocol", "udp") == "udp"]
    tcp_hbbs = [c for c in hb if c.get("protocol") == "tcp" and c.get("tcp-state") == "established"]
    online_ips = {}
    for c in udp + tcp_hbbs:
        h = host(c.get("src-address"))
        online_ips[h] = online_ips.get(h, 0) + 1
    clients = [{"src": src_of(c), "proto": c.get("protocol", ""),
                "bytes": num(c.get("orig-bytes", 0)) + num(c.get("repl-bytes", 0)),
                "timeout": c.get("timeout", "")} for c in udp + tcp_hbbs]

    rc = []
    for c in relay:
        ou, ru = pair(f"{c.get('orig-bytes', 0)}/{c.get('repl-bytes', 0)}")
        rc.append({"src": src_of(c), "bytes": ou + ru,
                   "rate": num(c.get("orig-rate", 0)) + num(c.get("repl-rate", 0)),
                   "timeout": c.get("timeout", "")})
    rc.sort(key=lambda x: -x["rate"])

    res = {}
    try:
        res = mt("/system/resource") or {}
    except Exception:
        pass
    cont = []
    try:
        for c in mt("/container") or []:
            st = c.get("status") or ("running" if c.get("running") == "true" else "stopped")
            cont.append({"name": c.get("name") or c.get("comment") or c.get("tag", ""),
                         "status": st, "image": c.get("tag") or c.get("remote-image", "")})
    except Exception:
        pass

    devs = []
    dev_err = ""
    try:
        devs = devices()
    except Exception as e:  # db locked / missing
        dev_err = str(e)
    for d in devs:
        d["online"] = d["ip"] in online_ips if d["ip"] else False

    sessions = (len(rc) + 1) // 2
    db = hdb()
    try:
        db.execute("INSERT OR REPLACE INTO s VALUES(?,?,?,?,?,?,?)",
                   (int(time.time()), up, down, rate_up, rate_down, sessions, len(online_ips)))
        db.execute("DELETE FROM s WHERE ts<?", (int(time.time()) - KEEP_DAYS * 86400,))
        db.commit()
    finally:
        db.close()

    return {
        "ok": True, "error": "", "t": int(time.time()),
        "relay": {"rate_up": rate_up, "rate_down": rate_down, "bytes_up": up, "bytes_down": down,
                  "limit_up": lim_up, "limit_down": lim_down, "queue_found": bool(q),
                  "conns": rc, "sessions": sessions},
        "online": {"ips": len(online_ips), "udp": len(udp), "tcp": len(tcp_hbbs), "clients": clients},
        "devices": devs, "devices_error": dev_err,
        "router": {"uptime": res.get("uptime", ""), "cpu": res.get("cpu-load", ""),
                   "free": num(res.get("free-memory", 0)), "total": num(res.get("total-memory", 0)),
                   "version": res.get("version", ""), "board": res.get("board-name", "")},
        "containers": cont,
    }


LIVE = {"t": 0, "data": None}
LIVE_LOCK = threading.Lock()


def traffic(iface):
    r = mt("/interface/monitor-traffic", {"interface": iface, "once": ""})
    r = r[0] if isinstance(r, list) and r else (r or {})
    return num(r.get("rx-bits-per-second", 0)), num(r.get("tx-bits-per-second", 0))


def live():
    """Real-time speeds, cached ~1.5 s so several open tabs don't hammer the router."""
    with LIVE_LOCK:
        if LIVE["data"] and time.time() - LIVE["t"] < 1.5:
            return LIVE["data"]
        d = {"t": time.time(), "ok": True}
        try:
            rr, rt = traffic(VETH_HBBR)
            sr, st = traffic(VETH_HBBS)
            # rx on the veth = sent by the container, tx = sent to the container
            d.update({"relay_out": rr, "relay_in": rt, "id_out": sr, "id_in": st, "src": "iface"})
        except Exception as e:
            try:
                q = (mt("/queue/simple?name=" + urllib.parse.quote(QUEUE)) or [{}])[0]
                up, down = pair(q.get("rate"))
                d.update({"relay_out": down, "relay_in": up, "id_out": 0, "id_in": 0, "src": "queue"})
            except Exception as e2:
                d = {"t": time.time(), "ok": False, "error": str(e2 or e)}
        LIVE.update({"t": time.time(), "data": d})
        return d


def loop():
    while True:
        try:
            data = collect()
        except urllib.error.HTTPError as e:
            data = {"ok": False, "error": f"خطای API میکروتیک: HTTP {e.code}", "t": int(time.time())}
        except Exception as e:
            data = {"ok": False, "error": f"خطا در اتصال به میکروتیک: {e}", "t": int(time.time())}
        with LOCK:
            STATE.clear()
            STATE.update(data)
        time.sleep(INTERVAL)


# ---------------------------------------------------------------- auth
AUTH_FILE = os.path.join(PDATA, "auth.json")
SECRET_FILE = os.path.join(PDATA, "secret.key")
if not os.path.exists(SECRET_FILE):
    with open(SECRET_FILE, "w") as f:
        f.write(secrets.token_hex(32))
SECRET = open(SECRET_FILE).read().strip().encode()
FAILS = {}


def has_password():
    return os.path.exists(AUTH_FILE)


def set_password(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200000).hex()
    with open(AUTH_FILE, "w") as f:
        json.dump({"salt": salt, "hash": h}, f)


def check_password(pw):
    try:
        a = json.load(open(AUTH_FILE))
    except Exception:
        return False
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), a["salt"].encode(), 200000).hex()
    return hmac.compare_digest(h, a["hash"])


def make_token():
    exp = str(int(time.time()) + 7 * 86400)
    sig = hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_token(tok):
    try:
        exp, sig = tok.split(".")
        ok = hmac.compare_digest(sig, hmac.new(SECRET, exp.encode(), hashlib.sha256).hexdigest())
        return ok and int(exp) > time.time()
    except Exception:
        return False


# ---------------------------------------------------------------- web
CSS = """
*{box-sizing:border-box}body{margin:0;font-family:Vazirmatn,Tahoma,'Segoe UI',sans-serif;background:#F1F3F6;color:#1B1F24}
header{background:linear-gradient(90deg,#1B1F24,#2A2F36);color:#fff;padding:14px 22px;display:flex;align-items:center;gap:12px}
header .logo{width:34px;height:34px}header h1{font-size:18px;margin:0}header small{color:#9AA3AF}
header .sp{flex:1}header a{color:#FFA23A;text-decoration:none;font-size:13px}
main{max-width:1200px;margin:0 auto;padding:18px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:12px}
.card{background:#fff;border-radius:14px;padding:14px 16px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.card .k{color:#6B7280;font-size:12px}.card .v{font-size:24px;font-weight:700;margin-top:4px;direction:ltr;text-align:right}
.card .s{color:#6B7280;font-size:12px;margin-top:2px;direction:ltr;text-align:right}
.b{border-top:4px solid #1A5FD6}.o{border-top:4px solid #F57C00}.g{border-top:4px solid #8A94A6}
h2{font-size:15px;margin:22px 0 10px;color:#2A2F36}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:14px;overflow:hidden;font-size:13px}
th,td{padding:8px 10px;border-bottom:1px solid #EEF0F3;text-align:right}th{background:#F7F8FA;color:#6B7280;font-weight:600}
td.l{direction:ltr;text-align:right;font-family:Consolas,monospace}
.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#CBD2DC;margin-left:6px}.on{background:#22C55E}
.err{background:#FFF4E5;color:#9A4A00;border:1px solid #FFD49A;padding:10px 14px;border-radius:10px;margin-bottom:12px}
svg{width:100%;height:190px;background:#fff;border-radius:14px;direction:ltr}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:800px){.row2{grid-template-columns:1fr}}
input{padding:8px 10px;border:1px solid #D5DAE1;border-radius:8px;font:inherit;width:100%}
.btn{background:#1A5FD6;color:#fff;border:0;border-radius:8px;padding:9px 16px;font:inherit;cursor:pointer}
.login{max-width:360px;margin:12vh auto;background:#fff;padding:26px;border-radius:16px;box-shadow:0 2px 10px rgba(0,0,0,.08)}
.login h1{font-size:20px;margin:8px 0 18px;text-align:center}.login p{color:#6B7280;font-size:13px}
footer{text-align:center;color:#8A94A6;font-size:12px;padding:18px}
.tag{font-size:11px;padding:2px 8px;border-radius:20px;background:#E8F0FE;color:#1A5FD6}.tag.x{background:#FDECEC;color:#C62828}
"""

LOGO = """<svg class="logo" viewBox="0 0 1024 1024" xmlns="http://www.w3.org/2000/svg"><defs>
<linearGradient id="lb" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#3D82F5"/><stop offset="1" stop-color="#1447A6"/></linearGradient>
<linearGradient id="lo" x1="1" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFA23A"/><stop offset="1" stop-color="#F57C00"/></linearGradient></defs>
<rect width="1024" height="1024" rx="228" fill="#2A2F36"/><rect x="186" y="196" width="652" height="472" rx="70" fill="#262B33" stroke="#8A94A6" stroke-width="34"/>
<rect x="362" y="742" width="300" height="38" rx="19" fill="#8A94A6"/><path d="M378 322 L512 552" stroke="url(#lb)" stroke-width="104" stroke-linecap="round"/>
<path d="M646 322 L512 552" stroke="url(#lo)" stroke-width="104" stroke-linecap="round"/><circle cx="512" cy="552" r="26" fill="#F1F3F6"/></svg>"""


def page(title, body):
    return f"""<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>{CSS}</style></head><body>{body}<footer>ViraDesk Server Panel — Powered by Roozmehr</footer></body></html>"""


def login_page(setup=False, msg=""):
    t = "تعیین رمز پنل" if setup else "ورود به پنل ViraDesk"
    extra = ('<p>اولین ورود است. یک رمز قوی (حداقل ۸ کاراکتر) برای پنل انتخاب کن.</p>'
             '<input type="password" name="pw2" placeholder="تکرار رمز" style="margin-top:8px">') if setup else ""
    m = f'<div class="err">{html.escape(msg)}</div>' if msg else ""
    return page(t, f"""<form class="login" method="post" action="{'/setup' if setup else '/login'}">
<div style="text-align:center">{LOGO.replace('class="logo"', 'style="width:64px;height:64px"')}</div>
<h1>{t}</h1>{m}<input type="password" name="pw" placeholder="رمز" autofocus>{extra}
<button class="btn" style="width:100%;margin-top:14px">{'ذخیره' if setup else 'ورود'}</button></form>""")


DASH = """<header>__LOGO__<div><h1>پنل سرور ViraDesk</h1><small id="upd">...</small></div>
<div class="sp"></div><a href="/logout">خروج</a></header><main>
<div id="err"></div>
<div class="grid">
<div class="card b"><div class="k">دستگاه‌های ثبت‌شده</div><div class="v" id="c_dev">-</div><div class="s" id="c_dev2"></div></div>
<div class="card b"><div class="k">آنلاین (IP فعال)</div><div class="v" id="c_on">-</div><div class="s" id="c_on2"></div></div>
<div class="card o"><div class="k">جلسات relay فعال</div><div class="v" id="c_ses">-</div><div class="s" id="c_ses2"></div></div>
<div class="card o"><div class="k">relay (طبق Queue)</div><div class="v" id="c_rate">-</div><div class="s" id="c_lim"></div></div>
<div class="card g"><div class="k">مصرف امروز</div><div class="v" id="c_today">-</div><div class="s" id="c_month"></div></div>
<div class="card g"><div class="k">سرور</div><div class="v" id="c_cpu">-</div><div class="s" id="c_ram"></div></div>
</div>
<h2>سرعت لحظه‌ای <span class="tag" id="lv_dot">زنده</span></h2>
<div class="card" style="padding:12px 16px"><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin-bottom:8px">
<div><div class="k" style="color:#6B7280;font-size:12px">relay — دریافت از کاربران</div><div class="v" id="lv_rin" style="font-size:22px;font-weight:700;color:#1A5FD6;direction:ltr;text-align:right">-</div></div>
<div><div class="k" style="color:#6B7280;font-size:12px">relay — ارسال به کاربران</div><div class="v" id="lv_rout" style="font-size:22px;font-weight:700;color:#F57C00;direction:ltr;text-align:right">-</div></div>
<div><div class="k" style="color:#6B7280;font-size:12px">سرور ID (hbbs)</div><div class="v" id="lv_id" style="font-size:22px;font-weight:700;color:#4B5563;direction:ltr;text-align:right">-</div></div>
<div><div class="k" style="color:#6B7280;font-size:12px">مجموع</div><div class="v" id="lv_tot" style="font-size:22px;font-weight:700;direction:ltr;text-align:right">-</div></div>
</div><svg id="ch_live" style="height:170px"></svg><div style="color:#8A94A6;font-size:11px">۲ دقیقهٔ اخیر · هر ۲ ثانیه · آبی: دریافت relay · نارنجی: ارسال relay · طوسی: سرور ID</div></div>
<div class="row2"><div><h2>سرعت relay در ۲۴ ساعت اخیر (Mb/s)</h2><svg id="ch_rate"></svg></div>
<div><h2>مصرف روزانه در ۳۰ روز اخیر (GB)</h2><svg id="ch_daily"></svg></div></div>
<h2>کلاینت‌های متصل به سرور ID (hbbs)</h2><table><thead><tr><th>آدرس</th><th>پروتکل</th><th>حجم</th></tr></thead><tbody id="t_cli"></tbody></table>
<h2>اتصال‌های relay فعال</h2><p style="color:#6B7280;font-size:12px;margin:-4px 0 8px">اتصال‌های مستقیم (P2P) از سرور عبور نمی‌کنند و فقط اتصال‌هایی که از relay رد می‌شوند اینجا دیده می‌شوند.</p><table><thead><tr><th>آدرس کاربر</th><th>سرعت</th><th>حجم</th></tr></thead><tbody id="t_rel"></tbody></table>
<h2>کانتینرها</h2><table><thead><tr><th>نام</th><th>وضعیت</th><th>ایمیج</th></tr></thead><tbody id="t_cont"></tbody></table>
<h2>دستگاه‌ها</h2><input id="q" placeholder="جستجوی شناسه یا IP..." style="margin-bottom:8px">
<table><thead><tr><th>شناسه</th><th>IP</th><th>تاریخ ثبت</th><th>وضعیت</th></tr></thead><tbody id="t_dev"></tbody></table>
</main><script>
const $=i=>document.getElementById(i);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fa=n=>Number(n).toLocaleString('fa-IR');
function bytes(b){const u=['B','KB','MB','GB','TB'];let i=0;b=Number(b)||0;while(b>=1024&&i<4){b/=1024;i++}return b.toFixed(i?1:0)+' '+u[i]}
function bps(b){b=Number(b)||0;return b>=1e6?(b/1e6).toFixed(2)+' Mb/s':(b/1e3).toFixed(0)+' kb/s'}
function chart(el,pts,lab,color,bar){const W=Math.max(el.clientWidth,300),H=190,P=28;el.setAttribute('viewBox',`0 0 ${W} ${H}`);
 if(!pts.length){el.innerHTML='<text x="300" y="100" text-anchor="middle" fill="#9AA3AF" font-size="13">هنوز داده‌ای ثبت نشده</text>';return}
 const mx=Math.max(...pts,0.001);let s=`<line x1="${P}" y1="${H-P}" x2="${W-6}" y2="${H-P}" stroke="#E5E7EB"/>`;
 s+=`<text x="${P}" y="14" font-size="10" fill="#9AA3AF">max ${mx.toFixed(2)}</text>`;
 const n=pts.length,dx=(W-P-10)/Math.max(n-(bar?0:1),1);
 if(bar){pts.forEach((v,i)=>{const h=(H-2*P)*v/mx;s+=`<rect x="${P+i*dx+2}" y="${H-P-h}" width="${Math.max(dx-4,2)}" height="${h}" rx="3" fill="${color}"><title>${lab[i]}: ${v.toFixed(2)}</title></rect>`});
  [0,n-1].forEach(i=>s+=`<text x="${P+i*dx+dx/2}" y="${H-10}" font-size="10" fill="#9AA3AF" text-anchor="middle">${lab[i]}</text>`)}
 else{const d=pts.map((v,i)=>`${i?'L':'M'}${(P+i*dx).toFixed(1)},${(H-P-(H-2*P)*v/mx).toFixed(1)}`).join(' ');
  s+=`<path d="${d} L${P+(n-1)*dx},${H-P} L${P},${H-P}Z" fill="${color}" opacity=".12"/><path d="${d}" fill="none" stroke="${color}" stroke-width="2"/>`;
  [0,n-1].forEach(i=>s+=`<text x="${P+i*dx}" y="${H-10}" font-size="10" fill="#9AA3AF" text-anchor="middle">${lab[i]}</text>`)}
 el.innerHTML=s}
let DEV=[];
function devs(){const q=$('q').value.trim().toLowerCase();
 $('t_dev').innerHTML=DEV.filter(d=>!q||String(d.id).toLowerCase().includes(q)||String(d.ip).includes(q)).slice(0,500).map(d=>
 `<tr><td class="l">${esc(d.id)}</td><td class="l">${esc(d.ip)}</td><td class="l">${esc(d.created)}</td><td><span class="dot ${d.online?'on':''}"></span>${d.online?'آنلاین':'—'}</td></tr>`).join('')||'<tr><td colspan="4">دستگاهی نیست</td></tr>'}
$('q').oninput=devs;
async function load(){try{const r=await fetch('/api/stats');if(r.status==401){location='/login';return}const j=await r.json();
 $('err').innerHTML=j.ok?'':`<div class="err">${esc(j.error)}</div>`;
 $('upd').textContent='آخرین به‌روزرسانی: '+new Date(j.t*1000).toLocaleTimeString('fa-IR');
 if(j.ok){const R=j.relay;DEV=j.devices||[];
  $('c_dev').textContent=fa(DEV.length);$('c_dev2').textContent=j.devices_error?('db: '+j.devices_error):'';
  $('c_on').textContent=fa(j.online.ips);$('c_on2').textContent=j.online.udp+' UDP · '+j.online.tcp+' TCP';
  $('t_cli').innerHTML=(j.online.clients||[]).map(c=>`<tr><td class="l">${esc(c.src)}</td><td class="l">${esc(c.proto)}</td><td class="l">${bytes(c.bytes)}</td></tr>`).join('')||'<tr><td colspan="3">کلاینتی وصل نیست</td></tr>';
  $('c_ses').textContent=fa(R.sessions);$('c_ses2').textContent=R.conns.length+' TCP';
  $('c_rate').textContent=bps(R.rate_up+R.rate_down);$('c_lim').textContent=R.queue_found?('limit '+bps(R.limit_down)):'queue not found';
  $('c_cpu').textContent='CPU '+j.router.cpu+'%';$('c_ram').textContent='RAM free '+bytes(j.router.free)+' / '+bytes(j.router.total)+' · up '+j.router.uptime;
  $('t_rel').innerHTML=R.conns.map(c=>`<tr><td class="l">${esc(c.src)}</td><td class="l">${bps(c.rate)}</td><td class="l">${bytes(c.bytes)}</td></tr>`).join('')||'<tr><td colspan="3">اتصال relay فعالی نیست</td></tr>';
  $('t_cont').innerHTML=(j.containers||[]).map(c=>`<tr><td>${esc(c.name)}</td><td><span class="tag ${/run/.test(c.status)?'':'x'}">${esc(c.status)}</span></td><td class="l">${esc(c.image)}</td></tr>`).join('');
  devs()}
 const H=j.history||{day:[],daily:[]};
 chart($('ch_rate'),H.day.map(p=>(p.ru+p.rd)/1e6),H.day.map(p=>new Date(p.t*1000).toLocaleTimeString('fa-IR',{hour:'2-digit',minute:'2-digit'})),'#1A5FD6');
 chart($('ch_daily'),H.daily.map(p=>p.b/1073741824),H.daily.map(p=>p.d.slice(5)),'#F57C00',true);
 const today=H.daily.length?H.daily[H.daily.length-1].b:0,month=H.daily.reduce((a,p)=>a+p.b,0);
 $('c_today').textContent=bytes(today);$('c_month').textContent='30 days: '+bytes(month);
}catch(e){$('err').innerHTML=`<div class="err">${esc(e)}</div>`}}
const LV=[];
function liveChart(){const el=$('ch_live'),W=Math.max(el.clientWidth,300),H=170,P=26;el.setAttribute('viewBox',`0 0 ${W} ${H}`);
 if(!LV.length){el.innerHTML='';return}
 const mx=Math.max(1e5,...LV.map(p=>Math.max(p.a,p.b,p.c)));const n=120,dx=(W-P-8)/(n-1),off=n-LV.length;
 const line=(k,c)=>{const d=LV.map((p,i)=>`${i?'L':'M'}${(P+(off+i)*dx).toFixed(1)},${(H-P-(H-2*P)*p[k]/mx).toFixed(1)}`).join(' ');return `<path d="${d}" fill="none" stroke="${c}" stroke-width="2"/>`};
 el.innerHTML=`<line x1="${P}" y1="${H-P}" x2="${W-8}" y2="${H-P}" stroke="#E5E7EB"/><text x="${P}" y="14" font-size="10" fill="#9AA3AF">max ${bps(mx)}</text>`+line('c','#9AA3AF')+line('a','#1A5FD6')+line('b','#F57C00')}
async function tick(){if(document.hidden)return;try{const r=await fetch('/api/live');if(r.status==401){location='/login';return}const d=await r.json();
 if(!d.ok){$('lv_dot').className='tag x';$('lv_dot').textContent='خطا';return}
 $('lv_dot').className='tag';$('lv_dot').textContent='زنده';
 $('lv_rin').textContent=bps(d.relay_in);$('lv_rout').textContent=bps(d.relay_out);$('lv_id').textContent=bps(d.id_in+d.id_out);
 $('lv_tot').textContent=bps(d.relay_in+d.relay_out+d.id_in+d.id_out);
 LV.push({a:d.relay_in,b:d.relay_out,c:d.id_in+d.id_out});if(LV.length>120)LV.shift();liveChart()}catch(e){$('lv_dot').className='tag x';$('lv_dot').textContent='قطع'}}
load();setInterval(load,15000);tick();setInterval(tick,2000);
</script>"""


class H(BaseHTTPRequestHandler):
    server_version = "ViraDeskPanel"

    def log_message(self, *a):
        pass

    def authed(self):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return "vd" in c and valid_token(c["vd"].value)

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def redirect(self, to, extra=None):
        h = {"Location": to}
        h.update(extra or {})
        self.send(302, "", extra=h)

    def form(self):
        n = min(int(self.headers.get("Content-Length", 0) or 0), 4096)
        return dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/login":
            return self.send(200, login_page(setup=not has_password()))
        if p == "/logout":
            return self.redirect("/login", {"Set-Cookie": "vd=; Path=/; Max-Age=0"})
        if not has_password():
            return self.redirect("/login")
        if not self.authed():
            return self.send(401, '{"error":"auth"}', "application/json") if p.startswith("/api") \
                else self.redirect("/login")
        if p == "/api/stats":
            with LOCK:
                data = dict(STATE)
            try:
                day, daily = history()
                data["history"] = {"day": day, "daily": daily}
            except Exception as e:
                data["history"] = {"day": [], "daily": [], "error": str(e)}
            return self.send(200, json.dumps(data), "application/json")
        if p == "/api/live":
            return self.send(200, json.dumps(live()), "application/json")
        if p == "/":
            return self.send(200, page("پنل ViraDesk", DASH.replace("__LOGO__", LOGO)))
        self.send(404, "not found", "text/plain")

    def do_POST(self):
        p = self.path.split("?")[0]
        f = self.form()
        ip = self.client_address[0]
        if p == "/setup":
            if has_password():
                return self.redirect("/login")
            pw = f.get("pw", "")
            if len(pw) < 8 or pw != f.get("pw2"):
                return self.send(200, login_page(True, "رمز باید حداقل ۸ کاراکتر و هر دو یکسان باشند."))
            set_password(pw)
            return self.redirect("/", {"Set-Cookie": f"vd={make_token()}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800"})
        if p == "/login":
            fails = [t for t in FAILS.get(ip, []) if t > time.time() - 600]
            if len(fails) >= 8:
                return self.send(429, login_page(False, "تلاش زیاد؛ ۱۰ دقیقه بعد دوباره امتحان کن."))
            if has_password() and check_password(f.get("pw", "")):
                FAILS.pop(ip, None)
                return self.redirect("/", {"Set-Cookie": f"vd={make_token()}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800"})
            FAILS[ip] = fails + [time.time()]
            time.sleep(1)
            return self.send(200, login_page(not has_password(), "رمز اشتباه است."))
        self.send(404, "not found", "text/plain")


import urllib.parse  # noqa: E402

if __name__ == "__main__":
    threading.Thread(target=loop, daemon=True).start()
    print(f"ViraDesk panel on :{PORT}  (MikroTik {MT_URL}, hbbs db {DB_PATH})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
