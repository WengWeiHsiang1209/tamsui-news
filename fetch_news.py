"""每小時抓取淡水河流域相關新聞與防災示警，輸出 data/news.json 給地圖讀取。

由 GitHub Actions 執行（.github/workflows/news.yml），不需要任何金鑰。
"""
import html
import json
import re
import os
import sys
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

TW = timezone(timedelta(hours=8))
NOW = datetime.now(TW)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "zh-TW,zh;q=0.9"}
CACHE_FILE = "data/cache.json"

# 流域內的地名與河川：標題要出現其中之一才收
PLACES = (
    "臺北 台北 北市 新北 基隆 桃園 大溪 龍潭 復興 三峽 鶯歌 樹林 板橋 土城 中和 永和 新店 烏來 坪林 石碇 深坑 "
    "汐止 瑞芳 平溪 暖暖 七堵 八堵 南港 內湖 士林 北投 社子 大同 萬華 中正 大安 信義 松山 中山 文山 景美 木柵 "
    "三重 蘆洲 五股 泰山 新莊 林口 淡水 八里 關渡 雙溪 "
    "淡水河 基隆河 大漢溪 新店溪 景美溪 南勢溪 北勢溪 三峽河 塔寮坑溪 二重疏洪道 員山子 石門水庫 翡翠水庫 "
    "新山水庫 西勢水庫 榮華壩 鳶山堰 青潭堰 直潭壩 磺溪 雙溪 外雙溪 內溝溪 大坑溪 四分溪 北港溪"
).split()
# 水利、防災關鍵字：標題要出現其中之一才收
TOPICS = (
    "淹水 積水 水淹 豪雨 大雨 暴雨 颱風 海警 陸警 水位 警戒 洪水 洪峰 溢堤 潰堤 堤防 疏散門 水門 抽水 "
    "抽水站 抽水機 排水 下水道 洩洪 放流 調節性放水 分洪 水庫 蓄水 進水 土石流 坍方 停班停課 防汛 撤離 "
    "水情 限水 缺水 河川 溪水暴漲 暴漲"
).split()
# 明顯是外地的新聞
EXCLUDE = (
    "南加州 加州 美國 日本 韓國 中國 大陸 香港 澳門 菲律賓 越南 泰國 印尼 尼泊爾 印度 歐洲 德國 西班牙 "
    "高雄 臺南 台南 屏東 臺中 台中 嘉義 雲林 彰化 南投 花蓮 臺東 台東 澎湖 金門 馬祖 苗栗"
).split()

# 娛樂、體育等版面：標題常拿「颱風」「暴雨」當比喻，整則不收
OFF_SRC = ("娛樂", "影劇", "影音", "星聞", "星光", "體育", "運動", "時尚", "美妝", "電玩", "動漫")
OFF_WORD = ("演唱會", "開唱", "合體", "開賣", "售票", "搶票", "男神", "女神", "偶像", "粉絲", "韓流", "韓星", "藝人",
            "明星", "票房", "電影", "影集", "劇集", "首映", "簽唱", "見面會", "球賽", "賽事", "MV", "專輯", "綜藝")
OFF_URL = ("ent.", "/ent/", "star.", "/star/", "sports.", "/sports/", "/entertainment", "/fashion")

# 媒體白名單：只收清單裡的媒體（data/media.json，由「臺灣淹水颱風水利新聞媒體清單.xlsx」轉成）
try:
    MEDIA = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "media.json"), encoding="utf-8"))["media"]
except Exception:
    MEDIA = []


def media_of(source, url):
    """依網址網域或來源名稱比對媒體清單，回傳 (等級, 名稱)；不在清單內回傳 None"""
    host = urllib.parse.urlparse(url or "").netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    if host and "news.google." not in host:
        for m in MEDIA:
            h = m["host"]
            if h and (host == h or host.endswith("." + h)):
                return m["tier"], m["name"]
    src = _norm_media(source)
    if len(src) >= 2:
        for m in MEDIA:
            core = _norm_media(m["name"])
            if len(core) >= 2 and (core == src or core in src or src in core):
                return m["tier"], m["name"]
    return None


def _norm_media(x):
    return re.sub(r"（.*?）|\(.*?\)|新聞網|新聞雲|新聞|電子報|網|\s", "", x or "")


QUERIES = [
    "(淹水 OR 積水 OR 豪雨 OR 大雨) (台北 OR 新北 OR 基隆 OR 桃園)",
    "(淡水河 OR 基隆河 OR 大漢溪 OR 新店溪 OR 景美溪)",
    "(石門水庫 OR 翡翠水庫 OR 員山子分洪)",
    "(颱風 OR 豪雨特報) (北部 OR 台北 OR 新北)",
    "(抽水站 OR 疏散門 OR 堤防) (台北 OR 新北)",
]

# NCDR 示警：只留跟水有關、且提到流域縣市的
ALERT_KINDS = ("豪雨", "大雨", "颱風", "淹水", "河川", "水位", "水庫", "放流", "土石流", "海上陸上", "海嘯", "停班停課")
ALERT_AREAS = ("臺北", "台北", "新北", "基隆", "桃園", "北部", "全臺", "全台")


def get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ---------- 核對原文發布時間 ----------
# Google 新聞 RSS 的時間是「Google 收錄的時間」，舊文章被重新收錄時會被當成新的。
# 所以每則都要打開原文，讀網頁裡的發布時間；讀得到就以原文為準，超過 24 小時就丟掉。

def post(url, data, timeout=20):
    req = urllib.request.Request(url, data=data.encode(), headers={
        **UA, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def gnews_real_url(link):
    """把 news.google.com/rss/articles/… 轉成媒體原文網址。"""
    m = re.search(r"/articles/([^?/]+)", link)
    if not m:
        return link
    aid = m.group(1)
    page = get("https://news.google.com/rss/articles/" + aid, timeout=15)
    sg = re.search(r'data-n-a-sg="([^"]+)"', page)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not (sg and ts):
        raise ValueError("Google 新聞轉址參數缺少")
    req = ["Fbv4je", '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
           '"X","X",1,[1,1,1],1,1,null,0,0,null,0],"%s",%s,"%s"]' % (aid, ts.group(1), sg.group(1))]
    body = "f.req=" + urllib.parse.quote(json.dumps([[req]]))
    txt = post("https://news.google.com/_/DotsSplashUi/data/batchexecute", body)
    data = json.loads(txt.split("\n\n")[1])[:-2]
    return json.loads(data[0][2])[1]


DATE_PATTERNS = [
    r'<meta[^>]+(?:property|name|itemprop)=["\'](?:article:published_time|og:published_time|pubdate|publishdate|publish-date|'
    r'date|datePublished|parsely-pub-date|sailthru\.date|dc\.date|DC\.date\.issued|cXenseParse:recs:publishtime)["\'][^>]*content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name|itemprop)=["\'](?:article:published_time|pubdate|datePublished|publishdate)["\']',
    r'"datePublished"\s*:\s*"([^"]+)"',
    r'<time[^>]+datetime=["\']([^"\']+)',
]


def parse_when(v):
    v = v.strip()
    m = re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?(.*)$", v)
    if not m:
        return None
    y, mo, d, h, mi, se, rest = m.groups()
    tz = TW
    z = re.search(r"(Z|[+-]\d{2}:?\d{2})\s*$", rest or "")
    if z:
        zz = z.group(1)
        if zz == "Z":
            tz = timezone.utc
        else:
            sign = 1 if zz[0] == "+" else -1
            zz = zz[1:].replace(":", "")
            tz = timezone(sign * timedelta(hours=int(zz[:2]), minutes=int(zz[2:])))
    try:
        return datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), int(se or 0), tzinfo=tz).astimezone(TW)
    except ValueError:
        return None


def page_published(url):
    page = get(url, timeout=15)[:400000]
    found = []
    for p in DATE_PATTERNS:
        for v in re.findall(p, page, re.I):
            t = parse_when(v)
            if t and t.year >= 2000:
                found.append(t)
        if found:
            break
    if found:
        return min(found)
    m = re.search(r"/(20\d{2})[/-]?(\d{2})[/-]?(\d{2})(?:/|\D)", url)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), 12, tzinfo=TW)
        except ValueError:
            pass
    return None


def verify(item, cache):
    """回傳 (原文網址, 原文發布時間或 None)。結果記在 cache，下個小時不用重查。"""
    c = cache.get(item["link"])
    if c:
        return c.get("url") or item["link"], (datetime.fromisoformat(c["pub"]) if c.get("pub") else None)
    url, pub = item["link"], None
    try:
        url = gnews_real_url(item["link"])
        pub = page_published(url)
    except Exception:
        pass
    cache[item["link"]] = {"url": url, "pub": pub.isoformat() if pub else None, "seen": NOW.isoformat()}
    return url, pub


def tag(s, name):
    m = re.search(r"<%s(?:\s[^>]*)?>(.*?)</%s>" % (name, name), s, re.S)
    if not m:
        return ""
    v = m.group(1)
    v = re.sub(r"^<!\[CDATA\[(.*)\]\]>$", r"\1", v.strip(), flags=re.S)
    return html.unescape(v).strip()


def hits(text, words):
    return [w for w in words if w in text]


def parse_gnews(xml):
    out = []
    for block in xml.split("<item>")[1:]:
        title = tag(block, "title")
        link = tag(block, "link")
        src = tag(block, "source")
        try:
            t = parsedate_to_datetime(tag(block, "pubDate")).astimezone(TW)
        except Exception:
            continue
        # Google 新聞標題結尾是「 - 媒體名」，拿掉
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        # LINE TODAY「討論牆」是舊文章底下有人留言，Google 會當成新的，整則不收
        if re.match(r"^討論牆\s*[|｜]", title):
            continue
        title = re.sub(r"^(快訊|影)\s*[|｜]\s*", "", title)
        out.append({"title": title, "link": link, "source": src, "time": t})
    return out


def keep_news(item):
    t = item["title"]
    if hits(item.get("source", ""), OFF_SRC) or hits(t, OFF_WORD):
        return False
    if hits(t, EXCLUDE) and not hits(t, ("淡水河", "基隆河", "大漢溪", "新店溪", "石門水庫", "翡翠水庫")):
        return False
    places = hits(t, PLACES)
    # 「石門水庫」本身含「水庫」，這種重疊不算水利字眼
    rest = t
    for p in sorted(places, key=len, reverse=True):
        rest = rest.replace(p, " ")
    return bool(places) and bool(hits(rest, TOPICS))


def parse_ncdr(xml):
    out = []
    for block in xml.split("<entry>")[1:]:
        title = tag(block, "title")
        summary = re.sub(r"<[^>]+>", "", tag(block, "summary"))
        m = re.search(r'<link[^>]*href="([^"]+)"', block)
        try:
            t = datetime.fromisoformat(tag(block, "updated")).astimezone(TW)
        except Exception:
            continue
        out.append({
            "title": title,
            "summary": summary,
            "link": html.unescape(m.group(1)) if m else "",
            "source": tag(tag(block, "author"), "name") or "NCDR",
            "time": t,
        })
    return out


def keep_alert(a):
    text = a["title"] + a["summary"]
    return bool(hits(text, ALERT_KINDS)) and bool(hits(text, ALERT_AREAS))


def norm_title(t):
    return re.sub(r"[\s\W_]+", "", t)[:24]


def main():
    errors = []
    news = []
    for q in QUERIES:
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": q + " when:1d", "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"})
        try:
            news += parse_gnews(get(url))
        except Exception as e:
            errors.append(f"Google 新聞「{q}」：{e}")
    seen, cand = set(), []
    for n in sorted(news, key=lambda x: x["time"], reverse=True):
        k = norm_title(n["title"])
        if k in seen or not keep_news(n) or NOW - n["time"] > timedelta(hours=24):
            continue
        seen.add(k)
        n["places"] = hits(n["title"], PLACES)[:4]
        cand.append(n)
    cand = cand[:60]

    try:
        cache = json.load(open(CACHE_FILE, encoding="utf-8"))
    except Exception:
        cache = {}
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(lambda n: verify(n, cache), cand))
    kept, dropped, unknown, unlisted = [], 0, 0, 0
    for n, (url, pub) in zip(cand, res):
        n["link"] = url
        med = media_of(n.get("source", ""), url)
        if not med:
            unlisted += 1             # 不在媒體清單內（論壇、聊天室、內容農場等）
            continue
        n["tier"], n["media"] = med
        if any(k in url for k in OFF_URL):
            dropped += 1              # 娛樂、體育版面
            continue
        if "/posts/" in url and "today.line.me" in url:
            dropped += 1              # 討論牆頁面，不是新聞本身
            continue
        if pub:
            if NOW - pub > timedelta(hours=24):
                dropped += 1          # 原文其實是舊聞
                continue
            n["time"] = pub
            n["checked"] = True
        else:
            unknown += 1
            n["checked"] = False      # 原文沒寫時間或打不開，先以 Google 時間顯示
        kept.append(n)
    kept.sort(key=lambda x: x["time"], reverse=True)
    kept = kept[:40]
    # 快取只留 3 天內見過的
    cut = (NOW - timedelta(days=3)).isoformat()
    cache = {k: v for k, v in cache.items() if v.get("seen", "") >= cut}
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)

    alerts = []
    try:
        for a in parse_ncdr(get("https://alerts.ncdr.nat.gov.tw/RssAtomFeed.ashx")):
            if keep_alert(a) and NOW - a["time"] <= timedelta(hours=48):
                alerts.append(a)
    except Exception as e:
        errors.append(f"NCDR 示警：{e}")

    def ser(x):
        x = dict(x)
        x["time"] = x["time"].isoformat(timespec="minutes")
        return x

    out = {
        "updated": NOW.isoformat(timespec="minutes"),
        "alerts": [ser(a) for a in alerts[:15]],
        "news": [ser(n) for n in kept],
        "dropped_old": dropped,
        "dropped_unlisted": unlisted,
        "errors": errors,
    }
    with open("data/news.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"示警 {len(out['alerts'])} 則、新聞 {len(out['news'])} 則（原文核對後剔除舊聞 {dropped} 則、日期未確認 {unknown} 則）、錯誤 {len(errors)} 個")
    for e in errors:
        print("  ", e)
    # 兩個來源都失敗才算失敗，讓 GitHub 寄通知
    if len(errors) == len(QUERIES) + 1:
        sys.exit(1)


if __name__ == "__main__":
    main()
