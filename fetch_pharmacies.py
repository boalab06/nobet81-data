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
    "User-Agent": "Nobet81-CacheBot/1.0 (+https://github.com)",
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


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    now_tr = datetime.now(TR_TZ).isoformat(timespec="seconds")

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

        resp = fetch_json(
            f"{BASE_URL}/duty-pharmacies",
            params={"city": slug, "limit": 200},
        )
        file_path = os.path.join(DATA_DIR, f"{slug}.json")

        if resp and resp.get("status") == "ok" and resp.get("pharmacies"):
            pharmacies = [
                normalize_pharmacy(p, name, slug)
                for p in resp["pharmacies"]
            ]
            payload = {
                "city": name,
                "slug": slug,
                "status": resp.get("status"),
                "count": len(pharmacies),
                "updatedAt": now_tr,
                "sourceFetchedAt": (resp.get("dataSource") or {}).get("fetchedAt"),
                "attribution": "Veri: Eczane Adresi (CC BY 4.0 / TİTCK)",
                "pharmacies": pharmacies,
            }
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))

            updated_count += 1
            count = len(pharmacies)
            print(f"[OK] {name}: {count} eczane")
        else:
            status = resp.get("status") if resp else "error"
            count = 0
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8") as f:
                    old_data = json.load(f)
                    count = old_data.get("count", 0)
            print(f"[ATLANDI] {name} (status={status}), mevcut veri korundu ({count}).")

        city_index.append({"slug": slug, "name": name, "count": count})
        time.sleep(0.35)

    index_payload = {
        "updatedAt": now_tr,
        "updatedCities": updated_count,
        "attribution": "Veri: Eczane Adresi (CC BY 4.0 / TİTCK)",
        "cities": city_index,
    }
    with open(os.path.join(DATA_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index_payload, f, ensure_ascii=False, separators=(",", ":"))

    print(f"Tamamlandi: {updated_count}/{len(city_index)} il guncellendi.")


if __name__ == "__main__":
    main()
