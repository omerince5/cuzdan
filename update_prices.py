import json
import os
import urllib.request
import urllib.parse
from datetime import datetime, timedelta, timezone

PRICES_FILE = "prices.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
FALLBACK_TEFAS_CODES = ["AFO", "TTA", "TI2", "GSP", "GGK", "GTZ", "ITC", "AAK", "ILZ", "ACD"]


def load_existing():
    if os.path.exists(PRICES_FILE):
        try:
            with open(PRICES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("prices", data) if isinstance(data, dict) else {}
        except Exception:
            pass
    return {}


def parse_tr_float(val):
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("$", "").replace("₺", "").replace(" ", "")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def fetch_all_bist():
    url = "https://scanner.tradingview.com/turkey/scan"
    payload = json.dumps({
        "filter": [{"left": "exchange", "operation": "equal", "right": "BIST"}],
        "columns": ["name", "close"],
        "sort": {"sortBy": "name", "sortOrder": "asc"},
        "range": [0, 1000],
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    result = {}
    for row in data.get("data", []):
        cols = row.get("d", [])
        if len(cols) >= 2 and cols[0] and cols[1] is not None:
            result[str(cols[0]).upper()] = round(float(cols[1]), 2)
    return result


def fetch_yahoo_price(symbol):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval=1d&range=5d"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8"))
    meta = data["chart"]["result"][0]["meta"]
    price = meta.get("regularMarketPrice") or meta.get("chartPreviousClose")
    return float(price) if price else None


def fetch_gold_and_fx():
    out = {}
    # 1. Önce Türkiye piyasa/kuyumcu verisi (Truncgil)
    try:
        req = urllib.request.Request("https://finans.truncgil.com/today.json", headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
        mapping = {
            "gram-altin": "GAU",
            "ceyrek-altin": "CEYREK",
            "yarim-altin": "YARIM",
            "tam-altin": "TAM",
            "ata-altin": "ATA",
            "22-ayar-bilezik": "22AYAR",
            "USD": "USD",
            "EUR": "EUR",
        }
        for src_key, dst_key in mapping.items():
            item = data.get(src_key)
            if isinstance(item, dict):
                val = parse_tr_float(item.get("Satış") or item.get("Alış"))
                if val and val > 0:
                    out[dst_key] = round(val, 2)
        if "GAU" in out:
            out["24AYAR"] = out["GAU"]
        if "22AYAR" in out:
            out["AJDA"] = out["22AYAR"]
    except Exception as e:
        print("Truncgil uyarısı (yedek kaynağa geçiliyor):", e)

    # 2. Eksik kalan altın/dövizler için Yahoo Finance yedeği
    if "GAU" not in out or "USD" not in out:
        try:
            xau_usd = fetch_yahoo_price("GC=F")
            usd_try = fetch_yahoo_price("TRY=X")
            if usd_try:
                out.setdefault("USD", round(usd_try, 4))
            if xau_usd and usd_try:
                gau = round((xau_usd / 31.1034768) * usd_try, 2)
                out.setdefault("GAU", gau)
                out.setdefault("24AYAR", gau)
                out.setdefault("22AYAR", round(gau * 0.9167, 2))
                out.setdefault("AJDA", round(gau * 0.9167, 2))
                out.setdefault("CEYREK", round(gau * 1.635, 2))
                out.setdefault("YARIM", round(gau * 3.27, 2))
                out.setdefault("TAM", round(gau * 6.54, 2))
                out.setdefault("ATA", round(gau * 6.65, 2))
        except Exception as e:
            print("Yahoo altın/döviz hatası:", e)

    return out


def fetch_tefas(fund_code=""):
    now = datetime.now(timezone.utc) + timedelta(hours=3)
    start = (now - timedelta(days=5)).strftime("%d.%m.%Y")
    end = now.strftime("%d.%m.%Y")
    payload = urllib.parse.urlencode({
        "fontip": "YAT",
        "fonkod": fund_code,
        "bastarih": start,
        "bittarih": end,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://www.tefas.gov.tr/api/DB/BindHistoryInfo",
        data=payload,
        headers={
            "User-Agent": HEADERS["User-Agent"],
            "Referer": "https://www.tefas.gov.tr/TarihselVeriler.aspx",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        },
    )
    with urllib.request.urlopen(req, timeout=25) as r:
        data = json.loads(r.read().decode("utf-8"))
    rows = data.get("data") or []
    latest_by_code = {}
    for row in rows:
        code = str(row.get("FONKODU") or "").upper()
        ts = int(row.get("TARIH") or 0)
        price = row.get("FIYAT")
        if code and price is not None:
            if code not in latest_by_code or ts >= latest_by_code[code][0]:
                latest_by_code[code] = (ts, round(float(price), 6))
    return {k: v[1] for k, v in latest_by_code.items()}


def main():
    prices = load_existing()

    # 1. Tüm BIST hisseleri
    try:
        bist = fetch_all_bist()
        prices.update(bist)
        print(f"BIST güncellendi: {len(bist)} hisse")
    except Exception as e:
        print("BIST hatası:", e)

    # 2. Altın ve döviz
    try:
        gold_fx = fetch_gold_and_fx()
        prices.update(gold_fx)
        print(f"Altın & Döviz güncellendi: {gold_fx}")
    except Exception as e:
        print("Altın/Döviz hatası:", e)

    # 3. TEFAS fonları (önce toplu, olmazsa tekil liste)
    try:
        tefas_all = fetch_tefas("")
        if tefas_all:
            prices.update(tefas_all)
            print(f"TEFAS toplu güncellendi: {len(tefas_all)} fon")
        else:
            raise ValueError("Toplu TEFAS boş döndü")
    except Exception as e:
        print("TEFAS toplu uyarısı, tekil listeye geçiliyor:", e)
        for code in FALLBACK_TEFAS_CODES:
            try:
                single = fetch_tefas(code)
                prices.update(single)
            except Exception as ex:
                print(f"TEFAS {code} hatası:", ex)

    out = {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "count": len(prices),
        "prices": dict(sorted(prices.items())),
    }
    with open(PRICES_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"Toplam {len(prices)} varlık prices.json dosyasına yazıldı.")


if __name__ == "__main__":
    main()
