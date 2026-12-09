"""每天檢查地圖用到的各個政府資料來源：還連得到嗎？欄位格式有沒有改？

有任何一項失敗，這支程式會以錯誤結束，GitHub 就會寄信通知帳號擁有者。
結果也寫進 data/health.json，方便日後查看。
"""
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

TW = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "application/json,text/plain,*/*", "Accept-Language": "zh-TW,zh;q=0.9"}
K = "rdec-key-123-45678-011121314"
S3 = "https://cwaopendata.s3.ap-northeast-1.amazonaws.com/"


def get_json(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def first(a):
    return a[0] if isinstance(a, list) and a else {}


def need(obj, keys):
    miss = [k for k in keys if k not in obj]
    if miss:
        raise ValueError("缺少欄位 " + "、".join(miss))


CHECKS = [
    ("河川水位（水利署）", "https://opendata.wra.gov.tw/api/v2/73c4c3de-4045-4765-abeb-89f9f9cd5ff0?format=JSON&size=5",
     lambda j: need(first(j), ["stationid", "waterlevel", "datetime"])),
    ("河川水位站基本資料（水利署）", "https://opendata.wra.gov.tw/api/v2/c4acc691-7416-40ca-9464-292c0c00da92?format=JSON&size=5",
     lambda j: need(first(j), ["alertlevel1", "alertlevel2", "alertlevel3"])),
    ("水庫即時水情（水利署）", "https://opendata.wra.gov.tw/api/v2/2be9044c-6e44-4856-aad5-dd108c2e6679?format=JSON&size=5",
     lambda j: need(first(j), ["reservoiridentifier", "observationtime", "waterlevel", "effectivewaterstoragecapacity"])),
    ("淹水感測器即時（水利署）", "https://opendata.wra.gov.tw/api/v2/1b991bbb-ad85-4e7a-b931-06ce8749d3ed?format=JSON&size=5",
     lambda j: need(first(j), ["sensorid", "latestvalue", "timestamp"])),
    ("淹水感測器基本資料（水利署）", "https://opendata.wra.gov.tw/api/v2/21c50be1-7c4a-4fdf-a386-790625e984e7?format=JSON&size=5",
     lambda j: need(first(j), ["sensorid", "latitude", "longitude", "observatoryname"])),
    ("自動雨量站（氣象署）", S3 + "Observation/O-A0002-001.json",
     lambda j: need(j["cwaopendata"]["dataset"]["Station"][0], ["StationId", "GeoInfo", "RainfallElement"])),
    ("雷達回波（氣象署）", S3 + "Observation/O-A0058-003.json",
     lambda j: need(j["cwaopendata"]["dataset"], ["DateTime"])),
    ("淡水潮位（氣象署）", "https://opendata.cwa.gov.tw/api/v1/rest/datastore/O-B0075-001?Authorization=%s&format=JSON&StationID=C4A01" % K,
     lambda j: j["Records"]["SeaSurfaceObs"]["Location"][0]["StationObsTimes"]["StationObsTime"][0]["WeatherElements"]["TideHeight"]),
    ("潮汐預報（氣象署）", "https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-A0021-001?Authorization=%s&format=JSON&LocationId=I02900" % K,
     lambda j: j["records"]["TideForecasts"] is not None),
    ("定量降水預報（氣象署）", S3 + "Forecast/F-C0035-015.json",
     lambda j: j["cwaopendata"]["Dataset"]["Resource"]["ProductURL"]),
]


def main():
    now = datetime.now(TW)
    res, bad = [], 0
    for name, url, check in CHECKS:
        try:
            check(get_json(url))
            res.append({"name": name, "ok": True})
            print("正常  ", name)
        except Exception as e:
            # 水利署擋海外主機（GitHub 在國外），連不上時只記錄、不算失敗；地圖在臺灣電腦上另有即時檢查
            if "wra.gov.tw" in url and any(w in str(e) for w in ("closed", "timed out", "Connection", "refused", "reset")):
                res.append({"name": name, "ok": None, "note": "GitHub 主機在海外，水利署拒絕連線，略過"})
                print("略過  ", name, "（海外主機被擋）")
                continue
            bad += 1
            res.append({"name": name, "ok": False, "error": str(e)[:200]})
            print("失敗  ", name, "：", e)
    with open("data/health.json", "w", encoding="utf-8") as f:
        json.dump({"checked": now.isoformat(timespec="minutes"), "results": res}, f, ensure_ascii=False, indent=1)
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
