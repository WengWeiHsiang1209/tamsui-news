"""每小時抓取淡水河流域相關新聞與防災示警，輸出 data/news.json 給地圖讀取。

由 GitHub Actions 執行（.github/workflows/news.yml），不需要任何金鑰。
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

TW = timezone(timedelta(hours=8))
NOW = datetime.now(TW)
UA = {"User-Agent": "Mozilla/5.0 (tamsui-basin-map news bot)"}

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
        title = re.sub(r"^(討論牆|快訊|影)\s*[|｜]\s*", "", title)
        out.append({"title": title, "link": link, "source": src, "time": t})
    return out


def keep_news(item):
    t = item["title"]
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
            {"q": q + " when:2d", "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"})
        try:
            news += parse_gnews(get(url))
        except Exception as e:
            errors.append(f"Google 新聞「{q}」：{e}")
    seen, kept = set(), []
    for n in sorted(news, key=lambda x: x["time"], reverse=True):
        k = norm_title(n["title"])
        if k in seen or not keep_news(n) or NOW - n["time"] > timedelta(hours=48):
            continue
        seen.add(k)
        n["places"] = hits(n["title"], PLACES)[:4]
        kept.append(n)
    kept = kept[:40]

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
        "errors": errors,
    }
    with open("data/news.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"示警 {len(out['alerts'])} 則、新聞 {len(out['news'])} 則、錯誤 {len(errors)} 個")
    for e in errors:
        print("  ", e)
    # 兩個來源都失敗才算失敗，讓 GitHub 寄通知
    if len(errors) == len(QUERIES) + 1:
        sys.exit(1)


if __name__ == "__main__":
    main()
"""每小時抓取淡水河流域相關新聞與防災示警，輸出 data/news.json 給地圖讀取。

由 GitHub Actions 執行（.github/workflows/news.yml），不需要任何金鑰。
"""
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

TW = timezone(timedelta(hours=8))
NOW = datetime.now(TW)
UA = {"User-Agent": "Mozilla/5.0 (tamsui-basin-map news bot)"}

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
        out.append({"title": title, "link": link, "source": src, "time": t})
    return out


def keep_news(item):
    t = item["title"]
    if hits(t, EXCLUDE) and not hits(t, ("淡水河", "基隆河", "大漢溪", "新店溪", "石門水庫", "翡翠水庫")):
        return False
    return bool(hits(t, PLACES)) and bool(hits(t, TOPICS))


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
            {"q": q + " when:2d", "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"})
        try:
            news += parse_gnews(get(url))
        except Exception as e:
            errors.append(f"Google 新聞「{q}」：{e}")
    seen, kept = set(), []
    for n in sorted(news, key=lambda x: x["time"], reverse=True):
        k = norm_title(n["title"])
        if k in seen or not keep_news(n) or NOW - n["time"] > timedelta(hours=48):
            continue
        seen.add(k)
        n["places"] = hits(n["title"], PLACES)[:4]
        kept.append(n)
    kept = kept[:40]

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
        "errors": errors,
    }
    with open("data/news.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"示警 {len(out['alerts'])} 則、新聞 {len(out['news'])} 則、錯誤 {len(errors)} 個")
    for e in errors:
        print("  ", e)
    # 兩個來源都失敗才算失敗，讓 GitHub 寄通知
    if len(errors) == len(QUERIES) + 1:
        sys.exit(1)


if __name__ == "__main__":
    main()
