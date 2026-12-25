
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
