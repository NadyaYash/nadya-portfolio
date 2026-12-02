"""Refresh portfolio store presentation. Run from the repository root."""
import concurrent.futures
import datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "public" / "app-stores"
SOURCE = ROOT / "src" / "App.jsx"
DATA = ROOT / "src" / "data" / "app-stores.json"

def request(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=40) as response:
        return response.read(), response.headers.get("Content-Type", "")

def lookup(ids):
    raw, _ = request("https://itunes.apple.com/lookup?country=us&limit=200&id=" + ",".join(ids))
    return json.loads(raw)["results"]

def main():
    source = SOURCE.read_text()
    ids = sorted(set(re.findall(r"apps.apple.com[^\s\"']*/id(\d+)", source)))
    records = {str(r["trackId"]): r for r in lookup(ids) if r.get("trackId")}
    missing = set(ids) - records.keys()
    if missing:
        raise RuntimeError(f"Store records unavailable; keeping existing catalog: {sorted(missing)}")
    # Include iOS listings for existing Android-only entries when the bundle ID matches.
    raw, _ = request("https://itunes.apple.com/lookup?id=1835856077&entity=software&limit=200&country=us")
    packages = set(re.findall(r"play.google.com/store/apps/details\?id=([^&\"\s]+)", source))
    for record in json.loads(raw)["results"]:
        if record.get("bundleId") in packages and record.get("trackId"):
            records[str(record["trackId"])] = record
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = []
    entries = {}
    def asset(key, label, url):
        path = f"/app-stores/{key}-{label}.jpg"
        jobs.append((path, url))
        return path
    for key, record in records.items():
        screenshots = record.get("screenshotUrls") or record.get("ipadScreenshotUrls")
        if not screenshots:
            raise RuntimeError(f"No screenshots for {key}")
        entries[key] = {
            "id": key, "bundleId": record["bundleId"], "title": record["trackName"],
            "storeUrl": record["trackViewUrl"].split("?")[0],
            "icon": asset(key, "icon", record["artworkUrl512"]),
            "images": [
                {"src": asset(key, f"screen-{i:02}", re.sub(r"/\d+x\d+bb\.", "/600x1300bb.", url)),
                 "alt": f'{record["trackName"]} — App Store screenshot {i}'}
                for i, url in enumerate(screenshots, 1)
            ],
        }
    # Google Play supplies the presentation for products without an iOS listing.
    for package in sorted(packages - {r["bundleId"] for r in records.values()}):
        url = f"https://play.google.com/store/apps/details?id={package}&hl=en&gl=US"
        html = request(url)[0].decode()
        schemas = [json.loads(s) for s in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html)]
        record = next(s for s in schemas if s.get("@type") == "SoftwareApplication")
        if any(app["trackName"] == record["name"] for app in records.values()):
            continue  # This product already uses its App Store presentation.
        class Screenshots(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "img" and attrs.get("alt", "").startswith("Screenshot "):
                    self.urls.append(attrs.get("src") or attrs["data-src"])
        parser = Screenshots()
        parser.feed(html)
        if not parser.urls:
            raise RuntimeError(f"No Google Play screenshots for {package}")
        entries[package] = {
            "bundleId": package, "title": record["name"], "storeUrl": url,
            "icon": asset(package, "icon", record["image"] + "=w512"),
            "images": [
                {"src": asset(package, f"screen-{i:02}", re.sub(r"=w\d+-h\d+$", "=w600", image)),
                 "alt": f'{record["name"]} — Google Play screenshot {i}'}
                for i, image in enumerate(parser.urls, 1)
            ],
        }
    def download(job):
        path, url = job
        content, kind = request(url)
        if not kind.startswith("image/") or len(content) < 100:
            raise RuntimeError(f"Invalid image: {url}")
        target = ROOT / "public" / path.lstrip("/")
        target.write_bytes(content)
        return path
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for i, _ in enumerate(pool.map(download, jobs), 1):
            if i % 25 == 0:
                print(f"Downloaded {i}/{len(jobs)} assets", flush=True)
    DATA.write_text(json.dumps({"syncedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                                "entries": entries}, ensure_ascii=False, indent=2) + "\n")
    print(f"Synced {len(entries)} apps, {len(jobs)} assets.", flush=True)

if __name__ == "__main__":
    main()
