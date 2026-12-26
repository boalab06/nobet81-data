import json
import os
import time
from datetime import datetime, timezone, timedelta
import requests

BASE_URL = "https://eczaneadresi.com/api/public/v1"
DATA_DIR = "data"
TR_TZ = timezone(timedelta(hours=3))

HEADERS = {
    "Accept": "application/json",
    "User-Agent": "Nobet81-CacheBot/1.1 (+https://github.com)",
}


def fetch_json(url, params=None, retries=3):
    for attempt in range(retries):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=20)
            if r.status_code == 200:
                return r.json()
            if r.status_code >= 500:
                time.sleep(2 ** attempt)
                continue
            print(f"[UYARI] {url} -> HTTP {r.status_code}")
            return None
        except requests.RequestException as e:
            print(f"[HATA] {url} (deneme {attempt + 1}): {e}")
            time.sleep(2 ** attempt)
    return None


def normalize_pharmacy(raw, city_name, city_slug):
    lat = raw.get("lat")
    lng = raw.get("lng")
    try:
        lat = float(lat) if lat is not None else None
        lng = float(lng) if lng is not None else None
    except (ValueError, TypeError):
        lat, lng = None, None

    district = raw.get("district")
    if isinstance(district, dict):
        district = district.get("name") or district.get("slug") or ""

    return {
        "name": (raw.get("name") or "").strip(),
        "city": city_name,
        "citySlug": city_slug,
        "district": (district or raw.get("districtName") or "").strip(),
        "address": (raw.get("address") or "").strip(),
        "phone": (raw.get("phone") or "").strip(),
        "phoneE164": (raw.get("phoneE164") or "").strip(),
        "lat": lat,
        "lng": lng,
        "coordPrecision": raw.get("coordPrecision"),
        "dutyStart": raw.get("dutyStart"),
        "dutyEnd": raw.get("dutyEnd"),
    }


def infer_duty_date(pharmacies, api_date, fallback_date):
    counts = {}
    for p in pharmacies:
        ds = p.get("dutyStart")
        if not ds:
            continue
        try:
            dt = datetime.fromisoformat(str(ds).replace("Z", "+00:00")).astimezone(TR_TZ)
            d_str = dt.date().isoformat()
            counts[d_str] = counts.get(d_str, 0) + 1
        except ValueError:
            continue

    if counts:
        return max(counts.items(), key=lambda kv: kv[1])[0], True

    if isinstance(api_date, str) and len(api_date) >= 10:
        return api_date[:10], True

    return fallback_date, False


def load_existing_days(file_path):
    if not os.path.exists(file_path):
        return {}
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            old = json.load(f)
    except Exception:
        return {}

    if isinstance(old.get("days"), dict):
        return old["days"]

    # Eski tek-gunluk formattan gecis
    old_list = old.get("pharmacies")
    if isinstance(old_list, list) and old_list:
        fallback = str(old.get("updatedAt") or "")[:10]
        if len(fallback) == 10:
            inferred, _ = infer_duty_date(old_list, None, fallback)
            return {
                inferred: {
                    "dutyDate": inferred,
                    "count": len(old_list),
                    "updatedAt": old.get("updatedAt"),
                    "sourceFetchedAt": old.get("sourceFetchedAt"),
                    "pharmacies": old_list,
                }
            }
    return {}


def is_same_pharmacy_set(list_a, list_b):
    names_a = {(p.get("name") or "").strip().lower() for p in list_a if p.get("name")}
    names_b = {(p.get("name") or "").strip().lower() for p in list_b if p.get("name")}
    if not names_a or not names_b:
        return False
    overlap = len(names_a & names_b) / max(len(names_a), len(names_b))
    return overlap >= 0.85


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    now_dt = datetime.now(TR_TZ)
    now_tr = now_dt.isoformat(timespec="seconds")
    today_str = now_dt.date().isoformat()
    yesterday_str = (now_dt.date() - timedelta(days=1)).isoformat()
    active_duty_date = yesterday_str if now_dt.hour < 9 else today_str
    keep_since = (now_dt.date() - timedelta(days=2)).isoformat()

    cities_resp = fetch_json(f"{BASE_URL}/iller")
    if not cities_resp:
        raise RuntimeError("81 il listesi alinamadi.")

    raw_cities = (
        cities_resp
        if isinstance(cities_resp, list)
        else cities_resp.get("iller") or cities_resp.get("cities") or cities_resp.get("data") or []
    )

    city_index = []
    updated_count = 0

    for item in raw_cities:
        slug = item.get("slug")
        name = item.get("name") or item.get("ad") or slug
        if not slug:
            continue

        file_path = os.path.join(DATA_DIR, f"{slug}.json")
        days = load_existing_days(file_path)

        resp = fetch_json(
            f"{BASE_URL}/duty-pharmacies",
            params={"city": slug, "limit": 200},
        )

        if resp and resp.get("status") == "ok" and resp.get("pharmacies"):
            pharmacies = [
                normalize_pharmacy(p, name, slug)
                for p in resp["pharmacies"]
            ]
            api_date = resp.get("date") or resp.get("dutyDate")
            duty_date, has_explicit_date = infer_duty_date(
                pharmacies, api_date, today_str
            )

            # Saat 00:00-09:00 arasi API hala dunku listeyi saat bilgisi olmadan donerse
            # bugune kopyalamamak icin dunku kaydi koru
            if (
                not has_explicit_date
                and now_dt.hour < 9
                and yesterday_str in days
                and is_same_pharmacy_set(
                    pharmacies, days[yesterday_str].get("pharmacies", [])
                )
            ):
                duty_date = yesterday_str

            days[duty_date] = {
                "dutyDate": duty_date,
                "count": len(pharmacies),
                "updatedAt": now_tr,
                "sourceFetchedAt": (resp.get("dataSource") or {}).get("fetchedAt"),
                "pharmacies": pharmacies,
            }
            updated_count += 1
            print(f"[OK] {name} ({duty_date}): {len(pharmacies)} eczane")
        else:
            status = resp.get("status") if resp else "error"
            print(f"[ATLANDI] {name} (status={status}), mevcut gunler korundu.")

        # Sadece son 3 gunu tut (dun + bugun + varsa yarin)
        pruned_days = {
            d: val for d, val in sorted(days.items()) if d >= keep_since
        }

        if not pruned_days:
            city_index.append({"slug": slug, "name": name, "count": 0})
            time.sleep(0.35)
            continue

        # Geriye donuk uyumluluk icin aktif nobet gununu ust seviyeye de koy
        if active_duty_date in pruned_days:
            selected_date = active_duty_date
        else:
            selected_date = sorted(pruned_days.keys())[-1]

        selected_bucket = pruned_days[selected_date]
        payload = {
            "city": name,
            "slug": slug,
            "activeDutyDate": selected_date,
            "count": selected_bucket.get("count", 0),
            "updatedAt": now_tr,
            "sourceFetchedAt": selected_bucket.get("sourceFetchedAt"),
            "attribution": "Veri: Eczane Adresi (CC BY 4.0 / TİTCK)",
            "days": pruned_days,
            "pharmacies": selected_bucket.get("pharmacies", []),
        }
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

        counts_by_date = {
            d: val.get("count", 0) for d, val in pruned_days.items()
        }
        city_index.append(
            {
                "slug": slug,
                "name": name,
                "count": selected_bucket.get("count", 0),
                "countsByDate": counts_by_date,
            }
        )
        time.sleep(0.35)

    index_payload = {
        "updatedAt": now_tr,
        "activeDutyDate": active_duty_date,
        "updatedCities": updated_count,
        "attribution": "Veri: Eczane Adresi (CC BY 4.0 / TİTCK)",
        "cities": city_index,
    }
    with open(os.path.join(DATA_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index_payload, f, ensure_ascii=False, separators=(",", ":"))

    print(f"Tamamlandi: {updated_count}/{len(city_index)} il guncellendi.")


if __name__ == "__main__":
    main()
