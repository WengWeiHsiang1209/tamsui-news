/**
 * 淡水河流域水利圖｜值勤中繼站（Google Apps Script）
 *
 * 功能：
 *   1. 每 5 分鐘抓消防署 EMIC 災情通報（只留積淹水）
 *   2. 每 10 分鐘抓 Google 新聞、PTT 的淹水關鍵字
 *   3. 接收同事從地圖送出的「共用通報」
 *   4. 地圖用 GET 讀取最近 24 小時的資料
 *
 * 安裝：執行一次 setup()，再部署為網頁應用程式（執行身分：我；存取權：所有人）。
 */

const SHEET_ID = '1rzDHZPTqG5EUzAu-6jMhCHPHvYcyMBVbJlJ4iB5lJE0';   // 資料存放的試算表

// ===== 可調整的設定 =====
const CFG = {
  counties: ['臺北市', '新北市', '基隆市', '桃園市'],   // EMIC 只留這些縣市
  newsQuery: '(淹水 OR 積水 OR 水淹) (臺北 OR 台北 OR 新北 OR 基隆 OR 桃園)',
  pttBoards: ['Gossiping'],                               // 要搜尋的 PTT 看板
  pttWords: ['淹水', '積水'],
  threadsWords: ['淹水', '積水', '水淹'],                 // Threads 關鍵字（需 THREADS_TOKEN）
  keepHours: 48,                                          // 試算表保留多久
  serveHours: 24,                                         // 地圖讀取多久內的資料
  freshHours: 12                                          // 新聞、PTT 只收多久內發布的
};
const FLOODW = /淹水|積水|水淹|積淹|淹到|泡水|汪洋|成河|涉水/;
// 娛樂、體育等版面常拿天氣當比喻，整則不收
const OFFN = /娛樂|影劇|影音|星聞|星光|體育|運動|時尚|美妝|演唱會|開唱|合體|開賣|售票|搶票|男神|女神|偶像|粉絲|韓流|韓星|藝人|明星|票房|電影|影集|劇集|首映|簽唱|見面會|球賽|賽事|專輯|綜藝/;
const COLS = ['id', 't', 'src', 'kind', 'county', 'town', 'lat', 'lon', 'txt', 'url', 'off', 'who'];

// ===== 安裝：建立工作表與排程（只要執行一次）=====
function setup() {
  sheet_();
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('runEMIC').timeBased().everyMinutes(5).create();
  ScriptApp.newTrigger('runNews').timeBased().everyMinutes(10).create();
  ScriptApp.newTrigger('runPTT').timeBased().everyMinutes(10).create();
  runEMIC(); runNews(); runPTT();
  Logger.log('安裝完成。狀態：' + JSON.stringify(status_()));
}

// ===== 讀取（地圖呼叫）=====
function doGet(e) {
  const since = Date.now() - CFG.serveHours * 3600e3;
  const items = rows_().filter(r => r.t >= since).sort((a, b) => b.t - a.t);
  return json_({ ok: true, now: Date.now(), needCode: !!code_(), status: status_(), items: items });
}

// ===== 共用通報（地圖送出）=====
function doPost(e) {
  let d;
  try { d = JSON.parse(e.postData.contents); } catch (err) { return json_({ ok: false, err: '格式錯誤' }); }
  if (code_() && String(d.code || '') !== code_()) return json_({ ok: false, err: '通行碼錯誤' });
  if (d.del) return del_(String(d.del), String(d.who || ''));
  const lat = +d.lat, lon = +d.lon;
  if (!(lat > 24 && lat < 26 && lon > 120.8 && lon < 122.2)) return json_({ ok: false, err: '位置不在流域範圍內' });
  const url = String(d.url || '').trim();
  if (url && !/^https?:\/\//.test(url)) return json_({ ok: false, err: '連結需以 http 開頭' });
  const txt = String(d.txt || '').trim().slice(0, 200);
  if (!txt && !url) return json_({ ok: false, err: '請填寫說明或連結' });
  const row = {
    id: 'rep:' + Date.now() + ':' + Math.random().toString(36).slice(2, 6),
    t: Date.now(), src: '共用通報', kind: 'rep',
    county: String(d.county || '').slice(0, 10), town: String(d.town || '').slice(0, 10),
    lat: lat, lon: lon, txt: txt, url: url, off: 0, who: String(d.who || '').slice(0, 20)
  };
  add_([row]);
  return json_({ ok: true, item: row });
}

function del_(id, who) {
  const lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    const sh = sheet_(), v = sh.getDataRange().getValues();
    for (let i = v.length - 1; i >= 1; i--) {
      if (v[i][0] === id && String(v[i][3]) === 'rep' && String(v[i][11]) === who) { sh.deleteRow(i + 1); return json_({ ok: true }); }
    }
  } finally { lock.releaseLock(); }
  return json_({ ok: false, err: '找不到這則通報，或不是你送出的' });
}

// ===== 消防署 EMIC =====
function runEMIC() {
  track_('emic', () => {
    const r = UrlFetchApp.fetch('https://portal2.emic.gov.tw/Pub/DIM2/OpenData/Disaster.xml', { muteHttpExceptions: true, followRedirects: true });
    if (r.getResponseCode() !== 200) throw new Error('HTTP ' + r.getResponseCode());
    const root = XmlService.parse(r.getContentText('UTF-8')).getRootElement();
    const recs = [];
    (function walk(el) {
      const kids = el.getChildren();
      if (kids.some(k => k.getName() === 'CASE_DT')) { const o = {}; kids.forEach(k => o[k.getName()] = k.getText().trim()); recs.push(o); return; }
      kids.forEach(walk);
    })(root);
    const out = [];
    recs.forEach(o => {
      const desc = o.CASE_DESCRIPTION || '', type = o.DISASTER_MAIN_TYPE || '';
      if (/測試/.test(desc + type)) return;
      if (!(/淹/.test(type) || FLOODW.test(desc))) return;
      const county = (o.COUNTY_N || '').replace('台', '臺');
      if (CFG.counties.indexOf(county) < 0) return;
      const t = Date.parse((o.CASE_DT || '').replace(/-/g, '/')) || Date.now();
      let lat = '', lon = '';
      const nums = (o.COORDINATE || '').match(/-?\d+(\.\d+)?/g) || [];
      nums.map(Number).forEach(n => { if (n > 20 && n < 27) lat = n; else if (n > 118 && n < 123) lon = n; });
      out.push({
        id: 'emic:' + (o.CASE_ID || o.CASE_NO || (o.CASE_DT + o.TOWN_N + desc.slice(0, 15))),
        t: t, src: '消防署 EMIC', kind: 'emic', county: county, town: o.TOWN_N || '',
        lat: lat, lon: lon, txt: (type ? '［' + type + '］' : '') + desc.slice(0, 160) + (o.CASE_STATUS ? '（' + o.CASE_STATUS + '）' : ''),
        url: '', off: 1, who: ''
      });
    });
    add_(out);
    return out.length + ' 則';
  });
}

// ===== Google 新聞 =====
function runNews() {
  track_('news', () => {
    const u = 'https://news.google.com/rss/search?q=' + encodeURIComponent(CFG.newsQuery + ' when:1d') + '&hl=zh-TW&gl=TW&ceid=TW:zh-Hant';
    const r = UrlFetchApp.fetch(u, { muteHttpExceptions: true });
    if (r.getResponseCode() !== 200) throw new Error('HTTP ' + r.getResponseCode());
    const ch = XmlService.parse(r.getContentText('UTF-8')).getRootElement().getChild('channel');
    const lim = Date.now() - CFG.freshHours * 3600e3, out = [];
    ch.getChildren('item').forEach(it => {
      const title = it.getChildText('title') || '', t = Date.parse(it.getChildText('pubDate') || '');
      if (!t || t < lim || !FLOODW.test(title)) return;
      if (/討論牆/.test(title) || OFFN.test(title)) return;
      out.push({ id: 'news:' + (it.getChildText('guid') || it.getChildText('link')), t: t, src: '新聞', kind: 'news', county: '', town: '', lat: '', lon: '', txt: title.slice(0, 160), url: it.getChildText('link') || '', off: 0, who: '' });
    });
    add_(out);
    return out.length + ' 則';
  });
}

// ===== Threads（官方 API）=====
// 指令碼屬性需設定 THREADS_TOKEN（長效權杖）。未通過 threads_keyword_search 審查前，
// Meta 只會回傳「自己帳號」的貼文；通過後才會搜尋公開貼文，程式不用改。
function runThreads() {
  track_('threads', () => {
    const tok = PropertiesService.getScriptProperties().getProperty('THREADS_TOKEN');
    if (!tok) throw new Error('尚未設定 THREADS_TOKEN');
    const lim = Date.now() - CFG.freshHours * 3600e3, out = [];
    CFG.threadsWords.forEach(w => {
      const u = 'https://graph.threads.net/v1.0/keyword_search?q=' + encodeURIComponent(w) +
        '&search_type=RECENT&fields=id,text,permalink,timestamp,username&access_token=' + encodeURIComponent(tok);
      const r = UrlFetchApp.fetch(u, { muteHttpExceptions: true });
      if (r.getResponseCode() !== 200) throw new Error('HTTP ' + r.getResponseCode() + ' ' + r.getContentText().slice(0, 100));
      (JSON.parse(r.getContentText()).data || []).forEach(p => {
        const t = Date.parse(p.timestamp || ''), txt = p.text || '';
        if (!t || t < lim || !FLOODW.test(txt)) return;
        out.push({ id: 'threads:' + p.id, t: t, src: 'Threads', kind: 'threads', county: '', town: '', lat: '', lon: '', txt: txt.slice(0, 160), url: p.permalink || '', off: 0, who: '' });
      });
    });
    add_(out);
    return out.length + ' 則';
  });
}

// 長效權杖約 60 天到期；每週自動延長一次
function refreshThreadsToken() {
  track_('threads_token', () => {
    const p = PropertiesService.getScriptProperties(), tok = p.getProperty('THREADS_TOKEN');
    if (!tok) throw new Error('尚未設定 THREADS_TOKEN');
    const r = UrlFetchApp.fetch('https://graph.threads.net/refresh_access_token?grant_type=th_refresh_token&access_token=' + encodeURIComponent(tok), { muteHttpExceptions: true });
    if (r.getResponseCode() !== 200) throw new Error('HTTP ' + r.getResponseCode() + ' ' + r.getContentText().slice(0, 100));
    const j = JSON.parse(r.getContentText());
    p.setProperty('THREADS_TOKEN', j.access_token);
    return '已延長，約 ' + Math.round((j.expires_in || 0) / 86400) + ' 天後到期';
  });
}

// 設定好 THREADS_TOKEN 後執行一次：加入 Threads 排程
function setupThreads() {
  ScriptApp.getProjectTriggers().filter(t => ['runThreads', 'refreshThreadsToken'].indexOf(t.getHandlerFunction()) >= 0).forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('runThreads').timeBased().everyMinutes(10).create();
  ScriptApp.newTrigger('refreshThreadsToken').timeBased().everyDays(7).create();
  runThreads();
  Logger.log(JSON.stringify(status_()));
}

// ===== PTT =====
function runPTT() {
  track_('ptt', () => {
    const lim = Date.now() - CFG.freshHours * 3600e3, out = [];
    CFG.pttBoards.forEach(b => CFG.pttWords.forEach(w => {
      const r = UrlFetchApp.fetch('https://www.ptt.cc/bbs/' + b + '/search?q=' + encodeURIComponent(w), { muteHttpExceptions: true, headers: { Cookie: 'over18=1' } });
      if (r.getResponseCode() !== 200) throw new Error(b + ' HTTP ' + r.getResponseCode());
      const re = /<a href="(\/bbs\/[^"]+\/M\.(\d+)\.A\.[^"]+\.html)">([^<]+)<\/a>/g;
      let m; const html = r.getContentText('UTF-8');
      while ((m = re.exec(html))) {
        const t = +m[2] * 1000, title = m[3].replace(/&amp;/g, '&').replace(/&quot;/g, '"').trim();
        if (t < lim || !FLOODW.test(title) || OFFN.test(title) || /^Re:|^Fw:/.test(title)) continue;
        out.push({ id: 'ptt:' + m[1], t: t, src: 'PTT ' + b, kind: 'ptt', county: '', town: '', lat: '', lon: '', txt: title.slice(0, 160), url: 'https://www.ptt.cc' + m[1], off: 0, who: '' });
      }
    }));
    add_(out);
    return out.length + ' 則';
  });
}

// ===== 共用工具 =====
function sheet_() {
  const ss = SpreadsheetApp.openById(SHEET_ID);
  let sh = ss.getSheetByName('items');
  if (!sh) { sh = ss.insertSheet('items'); sh.appendRow(COLS); sh.setFrozenRows(1); }
  return sh;
}
function rows_() {
  const v = sheet_().getDataRange().getValues(); v.shift();
  return v.map(r => { const o = {}; COLS.forEach((c, i) => o[c] = r[i]); o.t = +o.t; o.off = +o.off; return o; });
}
function add_(list) {
  if (!list.length) { prune_(); return; }
  const lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    const sh = sheet_(), have = {};
    sh.getDataRange().getValues().forEach(r => have[r[0]] = 1);
    const fresh = list.filter(o => !have[o.id]);
    if (fresh.length) sh.getRange(sh.getLastRow() + 1, 1, fresh.length, COLS.length).setValues(fresh.map(o => COLS.map(c => o[c] === undefined ? '' : o[c])));
  } finally { lock.releaseLock(); }
  prune_();
}
function prune_() {
  const sh = sheet_(), v = sh.getDataRange().getValues(), lim = Date.now() - CFG.keepHours * 3600e3;
  for (let i = v.length - 1; i >= 1; i--) if (+v[i][1] < lim) sh.deleteRow(i + 1);
}
function track_(k, fn) {
  const p = PropertiesService.getScriptProperties();
  try { const msg = fn(); p.setProperty('st_' + k, JSON.stringify({ ok: true, t: Date.now(), msg: msg })); }
  catch (err) { p.setProperty('st_' + k, JSON.stringify({ ok: false, t: Date.now(), err: String(err.message || err).slice(0, 120) })); }
}
function status_() {
  const p = PropertiesService.getScriptProperties(), o = {};
  ['emic', 'news', 'ptt', 'threads', 'threads_token'].forEach(k => { try { o[k] = JSON.parse(p.getProperty('st_' + k) || 'null'); } catch (e) { o[k] = null; } });
  return o;
}
function code_() { return PropertiesService.getScriptProperties().getProperty('CODE') || ''; }
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
