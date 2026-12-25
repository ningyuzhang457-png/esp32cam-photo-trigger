#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读监听显示端 COM19 串口 → 手机网页（中文人话版）实时看断连卡在哪。
- 只读串口，绝不向显示端写任何字节，不用 mpremote（不会复位显示端）
- 手机浏览器打开 http://<本机IP>:8899
"""
import serial
import threading
import time
import json
import os
import collections
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

COM = 'COM19'
BAUD = 115200
HTTP_PORT = 8899

_lock = threading.Lock()
_lines = collections.deque(maxlen=6000)
_next_id = 1
_state = {'serial': False, 'last_read': 0.0, 'error': ''}
_photos = collections.deque(maxlen=24)   # (n, ts, b64)  显示端串口吐出的降采样照片
_photo_n = 0
PHOTO_DIR = '_photo_cache'


def _save_photo(n, ts, b64):
    try:
        os.makedirs(PHOTO_DIR, exist_ok=True)
        with open(os.path.join(PHOTO_DIR, '%d.json' % n), 'w', encoding='utf-8') as f:
            json.dump({'n': n, 'ts': ts, 'b64': b64}, f)
        names = sorted(int(x[:-5]) for x in os.listdir(PHOTO_DIR) if x.endswith('.json'))
        for old in names[:-40]:
            try:
                os.remove(os.path.join(PHOTO_DIR, '%d.json' % old))
            except Exception:
                pass
    except Exception:
        pass


def _load_photos():
    global _photo_n
    try:
        os.makedirs(PHOTO_DIR, exist_ok=True)
        names = sorted(int(x[:-5]) for x in os.listdir(PHOTO_DIR) if x.endswith('.json'))
        for n in names[-24:]:
            with open(os.path.join(PHOTO_DIR, '%d.json' % n), encoding='utf-8') as f:
                d = json.load(f)
            _photos.append((d['n'], d.get('ts', 0), d['b64']))
            if d['n'] > _photo_n:
                _photo_n = d['n']
    except Exception:
        pass


def _ingest_img(s, chunks):
    """解析 `@@IMG:<块号>:<b64>`；收齐 15 块（240x240 1位黑白，抖动）拼成一张照片。"""
    global _photo_n
    try:
        rest = s[6:]
        i = rest.find(':')
        if i <= 0:
            return
        idx = int(rest[:i])
        b64 = rest[i + 1:]
        if idx == 0:
            chunks.clear()
        chunks[idx] = b64
        if len(chunks) == 15:
            full = ''.join(chunks[k] for k in range(15))
            ts = round(time.time(), 3)
            with _lock:
                _photo_n += 1
                _photos.append((_photo_n, ts, full))
            _save_photo(_photo_n, ts, full)
            chunks.clear()
    except Exception:
        pass


def reader_thread():
    global _next_id
    while True:
        ser = None
        try:
            ser = serial.Serial(COM, BAUD, timeout=0.2)
            _state['serial'] = True
            _state['error'] = ''
            buf = b''
            chunks = {}
            while True:
                d = ser.read(4096)
                if d:
                    _state['last_read'] = time.time()
                    buf += d
                    while b'\n' in buf:
                        raw, buf = buf.split(b'\n', 1)
                        s = raw.decode('utf-8', 'replace').strip('\r')
                        if not s.strip():
                            continue
                        if s.startswith('@@IMG:'):
                            _ingest_img(s.strip(), chunks)
                            continue
                        with _lock:
                            _lines.append([_next_id, round(time.time(), 3), s])
                            _next_id += 1
        except Exception as e:
            _state['serial'] = False
            _state['error'] = repr(e)
        finally:
            try:
                if ser is not None:
                    ser.close()
            except Exception:
                pass
        time.sleep(1.0)


PAGE = r'''<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<meta http-equiv="Cache-Control" content="no-store">
<title>相机 ↔ 屏幕 连接监视</title>
<style>
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin:0; background:#0d1117; color:#c9d1d9; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
header { position:sticky; top:0; z-index:5; background:#161b22; border-bottom:1px solid #30363d; padding:10px 12px 8px; }
.title { font-size:14px; font-weight:600; color:#e6edf3; margin-bottom:8px; }
.state { font-size:17px; font-weight:700; padding:9px 12px; border-radius:8px; margin-bottom:8px; line-height:1.35; }
.state small { display:block; font-size:12px; font-weight:400; opacity:.85; margin-top:2px; }
.state.connected { background:#12261a; color:#7ee787; border:1px solid #1f5c2e; }
.state.lost { background:#2a1416; color:#ffa198; border:1px solid #7d2b2b; }
.state.retry { background:#2b2410; color:#d29922; border:1px solid #6b5518; }
.state.wait { background:#161b22; color:#8b949e; border:1px solid #30363d; }
.stats { display:flex; gap:14px; flex-wrap:wrap; font-size:12.5px; color:#8b949e; margin-bottom:8px; }
.stats b { color:#e6edf3; font-weight:600; }
.tabs { display:flex; gap:6px; }
.tabs button { background:#21262d; color:#8b949e; border:1px solid #30363d; border-radius:6px; padding:4px 12px; font-size:12.5px; }
.tabs button.on { background:#1f6feb; color:#fff; border-color:#1f6feb; }
main { padding:4px 0 60px; }
.ev { display:flex; gap:8px; padding:8px 12px; border-bottom:1px solid #161b22; font-size:14.5px; align-items:baseline; }
.ev .t { color:#6e7681; font-size:12px; flex:0 0 60px; font-variant-numeric:tabular-nums; }
.ev .x { flex:1; line-height:1.4; }
.ev .n { color:#8b949e; font-size:12px; flex:0 0 auto; }
.ev.ok .x { color:#7ee787; }
.ev.bad .x { color:#ffa198; }
.ev.warn .x { color:#d29922; }
.ev.info .x { color:#c9d1d9; }
.ev .raw { display:none; color:#8b949e; font-family:ui-monospace,Consolas,monospace; font-size:11px; margin-top:2px; }
.rawtext { color:#8b949e; font-family:ui-monospace,Consolas,monospace; font-size:11px; }
#rawbox .ln { font-family:ui-monospace,Consolas,monospace; font-size:11.5px; padding:1px 10px; line-height:1.5; color:#c9d1d9; word-break:break-all; }
#photoview { padding:10px 12px 12px; border-bottom:1px solid #30363d; background:#0f1319; }
.ph-head { display:flex; justify-content:space-between; align-items:baseline; font-size:13px; color:#8b949e; margin-bottom:8px; }
.ph-head b { color:#e6edf3; }
#ph-big { display:block; margin:0 auto; width:min(94vw, 440px); height:auto; image-rendering: auto; border-radius:10px; border:1px solid #30363d; background:#000; cursor:pointer; }
#ph-actions { text-align:center; margin-top:6px; }
#ph-latest { background:#21262d; color:#58a6ff; border:1px solid #30363d; border-radius:6px; padding:5px 16px; font-size:12.5px; }
#ph-strip { display:flex; gap:6px; overflow-x:auto; margin-top:8px; padding-bottom:4px; }
.ph-item { flex:0 0 auto; text-align:center; cursor:pointer; }
.ph-item canvas { width:58px; height:58px; image-rendering: auto; border-radius:6px; border:2px solid transparent; background:#000; display:block; }
.ph-item.sel canvas { border-color:#1f6feb; }
.ph-item span { font-size:10px; color:#8b949e; display:block; margin-top:2px; }
#photo-overlay { display:none; position:fixed; inset:0; z-index:20; background:rgba(0,0,0,.94); align-items:center; justify-content:center; flex-direction:column; gap:12px; }
#photo-overlay.on { display:flex; }
#ph-full { width:min(98vw, 600px); height:auto; image-rendering: auto; border-radius:8px; border:1px solid #30363d; }
#ph-close { color:#c9d1d9; font-size:13px; }
</style>
</head>
<body>
<header>
  <div class="title">📷 相机 ↔ 屏幕 · 连接监视（实时）</div>
  <div id="state" class="state wait">正在读串口…</div>
  <div class="stats">
    <span>收到照片 <b id="photos">0</b> 张</span>
    <span>最近一张 <b id="lastphoto">—</b></span>
    <span>最近变化 <b id="age">—</b></span>
  </div>
  <div class="tabs">
    <button id="btn-human" class="on">人话</button>
    <button id="btn-raw">原始日志</button>
  </div>
</header>
<section id="photoview">
  <div class="ph-head"><span>📸 <b>照片</b></span><span id="ph-info">还没收到</span></div>
  <canvas id="ph-big" width="240" height="240"></canvas>
  <div id="ph-actions"><button id="ph-latest" style="display:none">看最新一张</button></div>
  <div id="ph-strip"></div>
</section>
<div id="photo-overlay"><canvas id="ph-full" width="240" height="240"></canvas><div id="ph-close">点一下关闭</div></div>
<main id="human"></main>
<main id="rawbox" style="display:none"></main>
<script>
var RULES = [
  [/^\[net\] wifi ok ip=(\S+)/, function(m){ return ['已连上相机热点（IP '+m[1]+'）','ok','connected']; }],
  [/^\[net\] tcp ok (\d+)ms/, function(m){ return ['跟相机通了（'+m[1]+' 毫秒）','ok',null]; }],
  [/^connected to /, function(m){ return ['已连上相机，开始等它说话','ok','connected']; }],
  [/^同步板上设置给相机:\s*(.*)$/, function(m){ return ['把设置发给相机：'+m[1],'info',null]; }],
  [/^<< 相机确认模式 = (\S+)/, function(m){ return ['相机回答：模式 = '+m[1],'info',null]; }],
  [/^<< 相机确认亮度 = (\S+)/, function(m){ return ['相机回答：闪光 = '+m[1],'info',null]; }],
  [/^>> 收到照片，10秒内第 (\d+) 张/, function(m){ return ['收到一张照片（第 '+m[1]+' 张）','ok','photo']; }],
  [/^stream error: OSError connection closed/, function(m){ return ['相机那头把连接断了','bad','lost:相机那头把连接断了']; }],
  [/^stream error: OSError 相机沉默/, function(m){ return ['相机 18 秒没回话 → 判定掉线','bad','lost:相机不回话了']; }],
  [/^stream error: OSError 连上但相机不回话/, function(m){ return ['连上了，但相机一直不说话 → 判定掉线','bad','lost:相机连上但不说话']; }],
  [/^\[net\] tcp FAIL OSError\(116,\).*?(\d+)ms/, function(m){ return ['连相机没反应（'+m[1]+' 毫秒超时）','warn','retry:相机没接受连接（超时）']; }],
  [/^\[net\] tcp FAIL OSError\(104,\).*?(\d+)ms/, function(m){ return ['相机拒绝连接（它没在监听）','warn','retry:相机拒绝连接（没在监听）']; }],
  [/^\[net\] tcp FAIL /, function(m){ return ['连相机失败（'+m[0].replace(/^\[net\] /,'')+'）','warn','retry:连相机失败']; }],
  [/^wifi 失败/, function(m){ return ['连不上相机热点，5 秒后再试','warn','retry:连不上相机热点']; }],
  [/^\[net\] wifi dropped/, function(m){ return ['重试时 WiFi 闪断了一下，正在重新连热点','warn',null]; }],
  [/^\[net\] associating/, function(m){ return ['正在连相机热点…','info',null]; }],
  [/^>> 离线，拍照无效/, function(m){ return ['现在是离线状态，按拍照键没反应','warn',null]; }],
  [/^ESP-ROM|^rst:0x/, function(m){ return ['显示端重启了（刚重新通电/复位）','info','idle']; }],
  [/^LCD ready/, function(m){ return ['屏幕初始化完成','info',null]; }],
  [/^读到设置/, function(m){ return ['读出了板子里存的设置','info',null]; }],
  [/^\[net\] relink|^relink /, function(m){ return ['重新连接 WiFi…','info',null]; }],
];
function solve(s){
  if (/^\[net\] tcp retry \(keep wifi\)/.test(s)) return null;   // 重复的噪声，不显示
  for (var i=0;i<RULES.length;i++){
    var m = s.match(RULES[i][0]);
    if (m) return RULES[i][1](m);
  }
  return ['（其他）'+s,'info',null];
}
function hhmmss(ts){
  var d = new Date(ts*1000), p = function(n){return String(n).padStart(2,'0');};
  return p(d.getHours())+':'+p(d.getMinutes())+':'+p(d.getSeconds());
}
var phList = [];         // [{n, ts, b64}] 由旧到新
var phSel = 0;           // 当前大图显示的照片号
var phKnownN = 0;        // 收到过的最新照片号
var phFetching = false;
var phBig = document.getElementById('ph-big');
var phBigCtx = phBig.getContext('2d');
var phFull = document.getElementById('ph-full');
var phFullCtx = phFull.getContext('2d');
var phInfo = document.getElementById('ph-info');
var phStrip = document.getElementById('ph-strip');
var phLatestBtn = document.getElementById('ph-latest');
var phOverlay = document.getElementById('photo-overlay');

function photoImageData(b64, w, h){
  /* 显示端发来的是 240×120 1 位黑白（每行 30 字节，bit7=行首像素，1=白）；
     竖直把每行复制成两行，拉到 240×240 显示 */
  var bin = atob(b64);
  var sh = h >> 1;
  var img = new ImageData(w, h);
  var d = img.data;
  var stride = (w + 7) >> 3;
  for (var y = 0; y < sh; y++){
    var rbase = y * stride;
    var dy0 = (y * 2) * w, dy1 = dy0 + w;
    for (var x = 0; x < w; x++){
      var bit = (bin.charCodeAt(rbase + (x >> 3)) >> (7 - (x & 7))) & 1;
      var g = bit ? 255 : 0;
      var k0 = (dy0 + x) << 2, k1 = (dy1 + x) << 2;
      d[k0] = g; d[k0+1] = g; d[k0+2] = g; d[k0+3] = 255;
      d[k1] = g; d[k1+1] = g; d[k1+2] = g; d[k1+3] = 255;
    }
  }
  return img;
}
function phFind(n){
  for (var i=0;i<phList.length;i++){ if (phList[i].n === n) return phList[i]; }
  return null;
}
function phSelect(n){
  var p = phFind(n);
  if (!p) return;
  phSel = n;
  var img = photoImageData(p.b64, 240, 240);
  phBigCtx.putImageData(img, 0, 0);
  phFullCtx.putImageData(img, 0, 0);
  phInfo.textContent = '第 ' + p.n + ' 张 · ' + hhmmss(p.ts);
  phLatestBtn.style.display = (n === phKnownN) ? 'none' : '';
  var items = phStrip.children;
  for (var i=0;i<items.length;i++){
    items[i].className = 'ph-item' + (items[i].getAttribute('data-n') == String(n) ? ' sel' : '');
  }
}
function phRebuildStrip(){
  var html = '';
  while (phStrip.firstChild) phStrip.removeChild(phStrip.firstChild);
  for (var i=0;i<phList.length;i++){
    (function(p){
      var d = document.createElement('div');
      d.className = 'ph-item';
      d.setAttribute('data-n', p.n);
      var c = document.createElement('canvas'); c.width = 240; c.height = 240;
      c.getContext('2d').putImageData(photoImageData(p.b64, 240, 240), 0, 0);
      var s = document.createElement('span'); s.textContent = String(p.n);
      d.appendChild(c); d.appendChild(s);
      d.onclick = function(){ phSelect(p.n); };
      phStrip.appendChild(d);
    })(phList[i]);
  }
}
function phPush(p){
  if (phFind(p.n)) return false;
  phList.push(p);
  phList.sort(function(a,b){ return a.n - b.n; });
  while (phList.length > 16) phList.shift();
  if (p.n > phKnownN) phKnownN = p.n;
  phRebuildStrip();
  return true;
}
function phCheckNew(){
  if (phFetching) return;
  phFetching = true;
  var wasLatest = (phSel === 0 || phSel >= phKnownN);
  fetch('/api/photos?after=' + phKnownN, {cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    phFetching = false;
    var ps = j.photos || [];
    if (!ps.length){ if (j.photo_n > phKnownN) phKnownN = j.photo_n; return; }
    for (var i=0;i<ps.length;i++) phPush(ps[i]);
    if (wasLatest) phSelect(phKnownN);
  }).catch(function(){ phFetching = false; });
}
function phInit(){
  fetch('/api/photos?limit=12', {cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
    var ps = j.photos || [];
    for (var i=0;i<ps.length;i++) phList.push(ps[i]);
    phList.sort(function(a,b){ return a.n - b.n; });
    if (j.photo_n) phKnownN = j.photo_n;
    if (phList.length) phKnownN = Math.max(phKnownN, phList[phList.length-1].n);
    phRebuildStrip();
    if (phList.length) phSelect(phKnownN);
    else if (j.photo_n) phCheckNew();
  }).catch(function(){ setTimeout(phInit, 1500); });
}
phBig.onclick = function(){ if (phSel) phOverlay.classList.add('on'); };
phOverlay.onclick = function(){ phOverlay.classList.remove('on'); };
phLatestBtn.onclick = function(){ if (phKnownN) phSelect(phKnownN); };
phInit();
var st = {mode:'idle', detail:'', ts:0};
var photoN = 0, lastPhoto = 0, lastLineTs = 0;
var lastEv = null;            // {text, el, ts, n}
var humanEl = document.getElementById('human');
var rawEl = document.getElementById('rawbox');
var stateEl = document.getElementById('state');

function setState(mode, detail, ts){
  st = {mode:mode, detail:detail||'', ts:ts||Date.now()/1000};
  paintState();
}
function paintState(){
  var txt = '', sub = '';
  if (st.mode === 'connected'){ txt = '✅ 已连上相机'; sub = '从 ' + hhmmss(st.ts) + ' 开始连接正常'; }
  else if (st.mode === 'lost'){ txt = '❌ 断了 · ' + (st.detail.replace('lost:','') || '连接中断'); sub = '发生在 ' + hhmmss(st.ts); }
  else if (st.mode === 'retry'){ txt = '⏳ 连不上相机，正在自动重试'; sub = st.detail.replace('retry:','') + ' · ' + hhmmss(st.ts); }
  else { txt = '⏳ 正在等待显示端消息…'; sub = '按一下 A / 触发自动拍照，这里马上有动静'; }
  stateEl.innerHTML = txt + '<small>' + sub + '</small>';
  stateEl.className = 'state ' + (st.mode === 'lost' ? 'lost' : st.mode === 'retry' ? 'retry' : st.mode === 'connected' ? 'connected' : 'wait');
}
function onLine(id, ts, s){
  lastLineTs = ts;
  // raw
  var r = document.createElement('div');
  r.className = 'ln';
  r.textContent = hhmmss(ts) + '  ' + s;
  rawEl.appendChild(r);
  if (rawEl.children.length > 800) rawEl.removeChild(rawEl.firstChild);

  var ev = solve(s);
  if (!ev) return;
  var text = ev[0], kind = ev[1], stc = ev[2];
  // 合并 6 秒内重复的同类事件
  if (lastEv && lastEv.text === text && ts - lastEv.ts < 6){
    lastEv.n += 1; lastEv.ts = ts;
    lastEv.nEl.textContent = '×' + lastEv.n;
    lastEv.tEl.textContent = hhmmss(ts);
    return;
  }
  var d = document.createElement('div');
  d.className = 'ev ' + kind;
  var tEl = document.createElement('span'); tEl.className = 't'; tEl.textContent = hhmmss(ts);
  var xEl = document.createElement('span'); xEl.className = 'x'; xEl.textContent = text;
  var nEl = document.createElement('span'); nEl.className = 'n';
  d.appendChild(tEl); d.appendChild(xEl); d.appendChild(nEl);
  humanEl.appendChild(d);
  if (humanEl.children.length > 400) humanEl.removeChild(humanEl.firstChild);
  lastEv = {text:text, ts:ts, n:1, nEl:nEl, tEl:tEl};
  if (kind === 'ok' && (stc === null || stc === 'connected')) { if (st.mode !== 'connected') setState('connected','',ts); }
  else if (stc === 'photo' || kind === 'ok') { if (st.mode === 'idle') setState('connected','',ts); }
  if (stc === 'photo'){
    photoN += 1;
    lastPhoto = ts;
    document.getElementById('photos').textContent = String(photoN);
    document.getElementById('lastphoto').textContent = hhmmss(ts);
  }
  if (stc && stc.indexOf('lost:') === 0) setState('lost', stc, ts);
  if (stc && stc.indexOf('retry:') === 0) setState('retry', stc, ts);
  if (stc === 'idle') setState('idle', '', ts);
  if (stc === 'connected' && st.mode !== 'connected') setState('connected','',ts);
}
function refreshAges(){
  var now = Date.now()/1000;
  var a = document.getElementById('age');
  if (lastLineTs > 0){
    var s = Math.max(0, Math.round(now - lastLineTs));
    a.textContent = s < 2 ? '刚刚' : (s < 60 ? s + ' 秒前' : Math.floor(s/60) + ' 分钟前');
  }
}
var after = 0;
function poll(){
  fetch('/api/logs?after=' + after, {cache:'no-store'}).then(function(r){ return r.json(); }).then(function(j){
    if (j.lines && j.lines.length){
      var near = (window.innerHeight + window.scrollY) >= (document.body.scrollHeight - 140);
      for (var i=0;i<j.lines.length;i++){
        onLine(j.lines[i][0], j.lines[i][1], j.lines[i][2]);
      }
      after = j.next;
      if (near) window.scrollTo(0, document.body.scrollHeight);
    }
    if (j.photo_n && j.photo_n > phKnownN) phCheckNew();
    refreshAges();
    setTimeout(poll, 600);
  }).catch(function(){
    setTimeout(poll, 1500);
  });
}
document.getElementById('btn-human').onclick = function(){
  humanEl.style.display=''; rawEl.style.display='none';
  this.classList.add('on'); document.getElementById('btn-raw').classList.remove('on');
};
document.getElementById('btn-raw').onclick = function(){
  humanEl.style.display='none'; rawEl.style.display='';
  this.classList.add('on'); document.getElementById('btn-human').classList.remove('on');
};
paintState();
poll();
</script>
</body>
</html>'''


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/':
            body = PAGE.encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/api/logs':
            q = parse_qs(u.query)
            try:
                after = int(q.get('after', ['0'])[0])
            except ValueError:
                after = 0
            with _lock:
                if after <= 0:
                    items = list(_lines)[-1000:]
                else:
                    items = [it for it in _lines if it[0] > after]
                nxt = _lines[-1][0] if _lines else 0
                pn = _photo_n
                pts = _photos[-1][1] if _photos else 0
            payload = {
                'serial': _state['serial'],
                'next': nxt,
                'lines': items,
                'photo_n': pn,
                'photo_ts': pts,
            }
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/api/photo':
            q = parse_qs(u.query)
            want = q.get('n', [None])[0]
            with _lock:
                item = None
                if want is not None:
                    try:
                        wn = int(want)
                    except ValueError:
                        wn = -1
                    for p in _photos:
                        if p[0] == wn:
                            item = p
                            break
                else:
                    item = _photos[-1] if _photos else None
            if item is None:
                payload = {'photo': None}
            else:
                payload = {'photo': {
                    'n': item[0], 'ts': item[1],
                    'w': 240, 'h': 240, 'b64': item[2],
                }}
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/api/photos':
            q = parse_qs(u.query)
            try:
                limit = int(q.get('limit', ['12'])[0])
            except ValueError:
                limit = 12
            limit = max(1, min(limit, 24))
            after = 0
            if 'after' in q:
                try:
                    after = int(q['after'][0])
                except ValueError:
                    after = 0
            with _lock:
                items = [p for p in _photos if p[0] > after][-limit:]
                pn = _photo_n
            photos = [{'n': p[0], 'ts': p[1], 'w': 240, 'h': 240, 'b64': p[2]} for p in items]
            payload = {'photos': photos, 'photo_n': pn}
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/api/meta':
            payload = {
                'serial': _state['serial'],
                'last_read': _state['last_read'],
                'error': _state['error'],
                'total': len(_lines),
            }
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


def main():
    _load_photos()
    threading.Thread(target=reader_thread, daemon=True).start()
    srv = ThreadingHTTPServer(('0.0.0.0', HTTP_PORT), Handler)
    try:
        ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        ip = '127.0.0.1'
    print('LISTEN http://%s:%d' % (ip, HTTP_PORT), flush=True)
    print('COM =', COM, BAUD, flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
