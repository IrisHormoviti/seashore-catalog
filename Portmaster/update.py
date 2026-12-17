#!/usr/bin/env python3
"""Resolve keyless icon/hero/logo links for PortMaster ports.

Only URLs and metadata are stored; image bytes are only sampled to verify
that a link still works and to read its dimensions.
"""

import argparse
import concurrent.futures
import copy
import html
import json
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORTS_URL = "https://github.com/PortsMaster/PortMaster-New/releases/latest/download/ports.json"
PORTS_FILE = HERE / "art-index.json"
CACHE_FILE = HERE / ".cache" / "resolved.json"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 seashore-catalog/1"
IMAGE_READ_LIMIT = 262144
FULL_READ_LIMIT = 8 * 1024 * 1024

STEAM_STORE = "https://store.steampowered.com/app/{}/"
STEAM_CDN = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/{}"
STEAM_COMMUNITY_ICON = "https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps/{}/{}.ico"
STEAM_COMMUNITY_JPG = "https://shared.fastly.steamstatic.com/community_assets/images/apps/{}/{}.jpg"
PORT_ART_RAW = "https://raw.githubusercontent.com/PortsMaster/PortMaster-New/main/ports/{}/{}"
PORT_ART_FILES = ("cover.png", "cover.jpg", "screenshot.png", "screenshot.jpg")


def log(msg):
	print(msg, file=sys.stderr, flush=True)


def fetch_bytes(url, headers=None, limit=None, timeout=25):
	req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
	if headers:
		req_headers.update(headers)
	req = urllib.request.Request(url, headers=req_headers)
	with urllib.request.urlopen(req, timeout=timeout) as resp:
		data = resp.read(limit) if limit else resp.read()
		return resp.status, dict(resp.headers), data


def fetch_json(url, timeout=25):
	_, _, data = fetch_bytes(url, timeout=timeout)
	return json.loads(data)


def decode_js_url(value):
	return value.replace("\\/", "/").replace("\\u0026", "&").replace("\\u002F", "/")


def parse_png(data):
	if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
		return None
	w, h = struct.unpack(">II", data[16:24])
	return w, h, "png"


def parse_jpeg(data):
	if len(data) < 4 or data[:2] != b"\xff\xd8":
		return None
	i = 2
	while i + 3 < len(data):
		if data[i] != 0xFF:
			i += 1
			continue
		marker = data[i + 1]
		i += 2
		if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
			continue
		if i + 1 >= len(data):
			break
		length = struct.unpack(">H", data[i : i + 2])[0]
		if length < 2:
			break
		if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
			if i + 7 > len(data):
				return None
			h, w = struct.unpack(">HH", data[i + 3 : i + 7])
			return w, h, "jpg"
		i += length
	return None


def parse_ico(data):
	if len(data) < 6 or data[:4] != b"\x00\x00\x01\x00":
		return None
	count = struct.unpack("<H", data[4:6])[0]
	if count == 0 or len(data) < 6 + count * 16:
		return None
	sizes = []
	for n in range(count):
		off = 6 + n * 16
		w, h = data[off], data[off + 1]
		w, h = w or 256, h or 256
		if w == h:
			sizes.append((w, h))
	if not sizes:
		return None
	w, h = max(sizes, key=lambda s: s[0] * s[1])
	return w, h, "ico"


def parse_webp(data):
	if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
		return None
	chunk = data[12:16]
	if chunk == b"VP8X":
		w = 1 + int.from_bytes(data[24:27], "little")
		h = 1 + int.from_bytes(data[27:30], "little")
		return w, h, "webp"
	if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
		w, h = struct.unpack("<HH", data[26:30])
		return w & 0x3FFF, h & 0x3FFF, "webp"
	if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
		bits = int.from_bytes(data[21:25], "little")
		return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1, "webp"
	return None


def parse_image(data):
	for parser in (parse_png, parse_jpeg, parse_ico, parse_webp):
		result = parser(data)
		if result:
			return result
	return None


def probe_image(url):
	"""Return (width, height, format) or None. Reads only a small range."""
	for ranged in (True, False):
		headers = {"Range": "bytes=0-262143"} if ranged else {}
		req_headers = {"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"}
		req_headers.update(headers)
		req = urllib.request.Request(url, headers=req_headers)
		try:
			with urllib.request.urlopen(req, timeout=25) as resp:
				if resp.status not in (200, 206):
					return None
				ctype = resp.headers.get("Content-Type", "").lower()
				data = resp.read(IMAGE_READ_LIMIT)
				parsed = parse_image(data)
				if parsed:
					return parsed
				if ranged and resp.status == 200 and "image/" in ctype:
					# Range was ignored and the header was cut short.
					rest = resp.read(FULL_READ_LIMIT)
					parsed = parse_image(data + rest)
					if parsed:
						return parsed
				if not ranged:
					return None
		except urllib.error.HTTPError as exc:
			if ranged and exc.code == 416:
				continue
			return None
		except Exception:
			return None
	return None


def guess_format(url):
	path = urllib.parse.urlparse(url).path.lower()
	if path.endswith(".png"):
		return "png"
	if path.endswith((".jpg", ".jpeg")):
		return "jpg"
	if path.endswith(".ico"):
		return "ico"
	if path.endswith(".webp"):
		return "webp"
	return None


def build_asset(url, source, probe):
	w, h, fmt = probe
	return {"url": url, "source": source, "format": fmt, "width": w, "height": h}


def make_asset(url, source, kind, strict=True):
	url = (url or "").strip()
	if not url:
		return None
	probe = probe_image(url)
	if probe is None:
		if strict:
			return None
		log(f"  keeping override without validation: {url}")
		asset = {"url": url, "source": source}
		fmt = guess_format(url)
		if fmt:
			asset["format"] = fmt
		return asset
	w, h, fmt = probe
	if kind == "icon" and w != h:
		log(f"  {kind} is not square ({w}x{h}): {url}")
		return None
	return build_asset(url, source, probe)


def normalize_url(url):
	url = url.strip().strip("\"'")
	if url and "://" not in url:
		url = "https://" + url
	parsed = urllib.parse.urlparse(url)
	if parsed.path and parsed.path != "/":
		url = url.rstrip("/")
	return url


def extract_store_url(attr):
	urls = []
	for entry in attr.get("store") or []:
		url = entry.get("gameurl") or entry.get("url") or ""
		if url:
			urls.append(url.strip())
	for field in ("inst", "inst_md", "desc", "desc_md"):
		text = attr.get(field)
		if not isinstance(text, str):
			continue
		for match in re.finditer(r'https?://[^\s<>"\')]+', text):
			urls.append(match.group(0).rstrip(".,;:!?]"))
	for url in urls:
		if re.search(r"steampowered\.com/app/\d+", url):
			return url, "steam"
	for url in urls:
		if re.search(r"(?:^|\.)itch\.io/", url):
			return url, "itch"
	for url in urls:
		if re.search(r"(?:^|\.)gog\.com/(?:[a-z]{2}/)?game/", url):
			return url, "gog"
	return None, None


def source_from_url(url):
	if not url:
		return None, None
	if re.search(r"steampowered\.com/app/(\d+)", url):
		return "steam", re.search(r"steampowered\.com/app/(\d+)", url).group(1)
	if re.search(r"(?:^|\.)itch\.io/", url):
		return "itch", None
	if re.search(r"(?:^|\.)gog\.com/(?:[a-z]{2}/)?game/", url):
		return "gog", None
	return None, None


def fetch_steam_info(appid):
	try:
		data = fetch_json(f"https://api.steamcmd.net/v1/info/{appid}")
		common = data.get("data", {}).get(str(appid), {}).get("common", {})
		if common:
			return common
	except Exception as exc:
		log(f"  steamcmd.net failed for {appid}: {exc}")
	return {}


def fetch_steam_community_icon(appid):
	try:
		payload = {
			"ids": [{"appid": int(appid)}],
			"context": {"country_code": "US", "language": "english"},
			"data_request": {"include_assets": True},
		}
		url = (
			"https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json="
			+ urllib.parse.quote(json.dumps(payload))
		)
		data = fetch_json(url)
		items = data.get("response", {}).get("store_items", [])
		if items:
			return items[0].get("assets", {}).get("community_icon")
	except Exception as exc:
		log(f"  Steam Store API failed for {appid}: {exc}")
	return None


def resolve_steam(appid, store_url):
	common = fetch_steam_info(appid)
	icon_hash = common.get("clienticon")
	community = common.get("icon") or fetch_steam_community_icon(appid)
	icon = []
	if icon_hash:
		asset = make_asset(STEAM_COMMUNITY_ICON.format(appid, icon_hash), "steam", "icon")
		if asset:
			icon.append(asset)
	if community:
		candidate = make_asset(STEAM_COMMUNITY_JPG.format(appid, community), "steam", "icon")
		if candidate and candidate not in icon:
			icon.append(candidate)
	hero = []
	hero_url = STEAM_CDN.format(appid) + "/library_hero.jpg"
	asset = make_asset(hero_url, "steam", "hero")
	if asset:
		hero.append(asset)
	else:
		asset = make_asset(STEAM_CDN.format(appid) + "/header.jpg", "steam", "hero")
		if asset:
			hero.append(asset)
	logo = []
	asset = make_asset(STEAM_CDN.format(appid) + "/logo.png", "steam", "logo")
	if asset:
		logo.append(asset)
	return {
		"store_url": store_url,
		"source": "steam",
		"steam_appid": appid,
		"icon": icon,
		"hero": hero,
		"logo": logo,
	}


def fetch_html(url):
	_, _, data = fetch_bytes(url, timeout=30)
	return data.decode("utf-8", "replace")


def parse_html_assets(page):
	og_image = None
	icons = []
	screenshots = []
	for tag in re.findall(r"<meta\b[^>]*>", page, flags=re.I):
		attrs = dict(
			(k.lower(), html.unescape(v))
			for k, v in re.findall(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*"([^"]*)"', tag)
		)
		if attrs.get("property") == "og:image" or attrs.get("name") == "og:image":
			og_image = attrs.get("content")
	for tag in re.findall(r"<link\b[^>]*>", page, flags=re.I):
		attrs = dict(
			(k.lower(), html.unescape(v))
			for k, v in re.findall(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*"([^"]*)"', tag)
		)
		rel = attrs.get("rel", "").lower()
		href = attrs.get("href")
		if href and ("icon" in rel):
			icons.append(href)
	for href in re.findall(
		r'<a\b[^>]*data-image_lightbox[^>]*href="([^"]+)"', page, flags=re.I
	):
		screenshots.append(html.unescape(href))
	if not screenshots:
		for src in re.findall(r'<img\b[^>]*class="screenshot"[^>]*src="([^"]+)"', page, flags=re.I):
			screenshots.append(html.unescape(src))
	return og_image, icons, screenshots


def normalize_title(value):
	value = html.unescape(str(value or "")).lower()
	return re.sub(r"[^a-z0-9]+", " ", value).strip()


def parse_itch_search_results(page):
	results = []
	for tag, text in re.findall(r"<a\b([^>]*)>(.*?)</a>", page, flags=re.I | re.S):
		attrs = {
			k.lower(): html.unescape(v)
			for k, v in re.findall(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*"([^"]*)"', tag)
		}
		classes = attrs.get("class", "").split()
		href = attrs.get("href")
		if not href or "title" not in classes or "game_link" not in classes:
			continue
		title = re.sub(r"<[^>]+>", "", text)
		title = html.unescape(title).strip()
		if title:
			results.append((urllib.parse.urljoin("https://itch.io/", href), title))
	return results


def resolve_itch_search(title):
	target = normalize_title(title)
	if not target:
		return None
	try:
		page = fetch_html("https://itch.io/search?q=" + urllib.parse.quote(title))
	except Exception:
		return None
	for url, name in parse_itch_search_results(page):
		if normalize_title(name) != target:
			continue
		try:
			return resolve_itch(url)
		except Exception:
			continue
	return None


def portmaster_art_assets(port_id):
	icon = []
	hero = []
	stem = re.sub(r"\.zip$", "", port_id, flags=re.I)
	for name in PORT_ART_FILES:
		url = PORT_ART_RAW.format(urllib.parse.quote(stem), name)
		probe = probe_image(url)
		if not probe:
			continue
		asset = build_asset(url, "portmaster", probe)
		if not hero:
			hero.append(asset)
		if not icon and probe[0] == probe[1]:
			icon.append(asset)
		if icon and hero:
			break
	return icon, hero


def resolve_fallback(port_id, title):
	icon = []
	hero = []
	logo = []
	store_url = None
	source = None
	itch = resolve_itch_search(title)
	if itch and (itch.get("icon") or itch.get("hero")):
		store_url = itch.get("store_url")
		source = "itch"
		icon.extend(itch.get("icon", []))
		hero.extend(itch.get("hero", []))
		logo.extend(itch.get("logo", []))
	if not icon or not hero:
		portmaster_icon, portmaster_hero = portmaster_art_assets(port_id)
		if not icon:
			icon.extend(portmaster_icon)
		if not hero:
			hero.extend(portmaster_hero)
		if source is None and (icon or hero):
			source = "portmaster"
	if not icon and not hero:
		return None
	return {
		"store_url": store_url,
		"source": source,
		"icon": icon,
		"hero": hero,
		"logo": logo,
	}


def resolve_itch(store_url):
	page = fetch_html(store_url)
	og_image, icon_urls, screenshots = parse_html_assets(page)
	icon = []
	icon_candidates = []
	for href in icon_urls:
		url = urllib.parse.urljoin(store_url, html.unescape(href))
		if url.startswith(("http://", "https://")) and url not in icon_candidates:
			icon_candidates.append(url)
	for url in icon_candidates:
		asset = make_asset(url, "itch", "icon")
		if asset:
			icon.append(asset)
			break
	hero = []
	hero_candidates = [html.unescape(u) for u in screenshots if not is_gif_url(u)][:3]
	if og_image and not is_gif_url(og_image):
		hero_candidates.append(html.unescape(og_image))
	for url in hero_candidates:
		url = urllib.parse.urljoin(store_url, url)
		asset = make_asset(url, "itch", "hero")
		if asset:
			hero.append(asset)
			break
	return {
		"store_url": store_url,
		"source": "itch",
		"icon": icon,
		"hero": hero,
		"logo": [],
	}


def gog_absolute(url):
	if not url:
		return None
	if url.startswith("//"):
		return "https:" + url
	return url


def resolve_gog(store_url):
	page = fetch_html(store_url)
	api_images = {}
	match = (
		re.search(r'cardProductId:\s*"(\d+)"', page)
		or re.search(r'card-product="(\d+)"', page)
		or re.search(r'"sku":"(\d+)"', page)
	)
	if match:
		try:
			product = fetch_json(f"https://api.gog.com/products/{match.group(1)}")
			api_images = product.get("images") or {}
		except Exception as exc:
			log(f"  GOG product API failed for {store_url}: {exc}")
	icon = []
	asset = make_asset(gog_absolute(api_images.get("icon")), "gog", "icon")
	if asset:
		icon.append(asset)
	hero = []
	hero_urls = [gog_absolute(api_images.get("background"))]
	for pattern in (
		r'"galaxyBackgroundImage":"([^"]+)"',
		r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"',
		r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"',
	):
		match = re.search(pattern, page)
		if match:
			hero_urls.append(decode_js_url(html.unescape(match.group(1))))
	for url in hero_urls:
		if not url or not url.startswith("http"):
			continue
		asset = make_asset(url, "gog", "hero")
		if asset:
			hero.append(asset)
			break
	logo = []
	logo_urls = []
	match = re.search(r'"logo":"(https:\\/\\/images\.gog-statics\.com\\/[^"]+\.png)"', page)
	if match:
		logo_urls.append(decode_js_url(match.group(1)))
	match = re.search(
		r'https://images\.gog-statics\.com/([a-f0-9]{64})_product_card_v2_logo_480x285\.png',
		page,
	)
	if match:
		logo_urls.append(f"https://images.gog-statics.com/{match.group(1)}.png")
	logo_urls.append(gog_absolute(api_images.get("logo2x")))
	logo_urls.append(gog_absolute(api_images.get("logo")))
	for url in logo_urls:
		if not url:
			continue
		asset = make_asset(url, "gog", "logo")
		if asset:
			logo.append(asset)
			break
	return {
		"store_url": store_url,
		"source": "gog",
		"icon": icon,
		"hero": hero,
		"logo": logo,
	}


def resolve_source(source, store_url, appid):
	if source == "steam":
		return resolve_steam(appid, store_url)
	if source == "itch":
		return resolve_itch(store_url)
	if source == "gog":
		return resolve_gog(store_url)
	return None


def is_gif_url(url):
	return urllib.parse.urlparse(url).path.lower().endswith(".gif")


def load_json(path, default):
	if not path.exists():
		return default
	try:
		return json.loads(path.read_text(encoding="utf-8"))
	except json.JSONDecodeError as exc:
		raise SystemExit(f"{path}: invalid JSON: {exc}")


def port_title(port_id, record):
	attr = record.get("attr") or {}
	title = attr.get("title")
	if title:
		return str(title)
	name = record.get("name") or port_id
	return re.sub(r"\.zip$", "", str(name), flags=re.I)


def make_entry(title, result):
	entry = {
		"title": title,
		"store_url": result.get("store_url"),
		"source": result.get("source"),
		"icon": result.get("icon", []),
		"hero": result.get("hero", []),
		"logo": result.get("logo", []),
	}
	if result.get("steam_appid"):
		entry["steam_appid"] = result["steam_appid"]
	return entry


MERGE_FIELDS = ("store_url", "source", "steam_appid", "icon", "hero", "logo")


def merge_manual_fields(previous_entry, old_generated, new_generated):
	if not isinstance(previous_entry, dict):
		return new_generated
	merged = dict(new_generated)
	for field in MERGE_FIELDS:
		if field in previous_entry and previous_entry.get(field) != old_generated.get(field):
			merged[field] = previous_entry[field]
	for key, value in previous_entry.items():
		if key != "title" and key not in merged:
			merged[key] = value
	return merged


def main():
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--ports-file", type=Path, help="use a local ports.json instead of downloading it")
	parser.add_argument("--refresh", action="store_true", help="re-resolve entries even if cached")
	parser.add_argument("--only", action="append", default=[], help="limit to a port id (repeatable)")
	parser.add_argument("--limit", type=int, help="limit number of ports (debugging)")
	parser.add_argument("--jobs", type=int, default=8, help="parallel network jobs")
	args = parser.parse_args()

	if args.ports_file:
		ports_data = json.loads(args.ports_file.read_text(encoding="utf-8"))
	else:
		log("Fetching PortMaster ports.json...")
		ports_data = fetch_json(PORTS_URL)
	ports_data = ports_data.get("ports", ports_data)
	ports = {k: v for k, v in ports_data.items() if isinstance(v, dict)}

	previous_doc = load_json(PORTS_FILE, {})
	previous_games = previous_doc.get("games", {}) if isinstance(previous_doc, dict) else {}
	if not isinstance(previous_games, dict):
		previous_games = {}

	cache_raw = load_json(CACHE_FILE, {"version": 1, "resolved": {}})
	cache = cache_raw.get("resolved", {})
	old_cache = copy.deepcopy(cache)

	port_ids = sorted(ports)
	if args.only:
		wanted = set()
		for item in args.only:
			wanted.add(item)
			if item + ".zip" in ports:
				wanted.add(item + ".zip")
			if item.endswith(".zip") and item[:-4] in ports:
				wanted.add(item[:-4])
		port_ids = [pid for pid in port_ids if pid in wanted]
		for pid in wanted:
			if pid not in ports:
				log(f"warning: unknown port id {pid}")
	if args.limit:
		port_ids = port_ids[: args.limit]

	def resolve_one(pid):
		record = ports[pid]
		title = port_title(pid, record)
		store_url, source = extract_store_url(record.get("attr") or {})
		appid = None
		if source == "steam":
			match = re.search(r"/app/(\d+)", store_url)
			appid = match.group(1) if match else None
		if source and store_url:
			store_url = normalize_url(store_url)
		cached = cache.get(pid)
		if source not in ("steam", "itch", "gog") or not store_url:
			if (
				cached
				and not cached.get("error")
				and not args.refresh
				and cached.get("fallback")
				and cached.get("title") == title
			):
				result = {
					"store_url": cached.get("store_url"),
					"source": cached.get("source"),
					"icon": cached.get("icon", []),
					"hero": cached.get("hero", []),
					"logo": cached.get("logo", []),
				}
				return pid, result, None
			try:
				fallback = resolve_fallback(pid, title)
			except Exception as exc:
				log(f"{pid}: fallback resolution failed: {exc}")
				fallback = None
			if fallback is None:
				failure = {
					"store_url": None,
					"source": None,
					"icon": [],
					"hero": [],
					"logo": [],
					"fallback": True,
					"title": title,
					"error": True,
				}
				return pid, failure, failure
			fallback["fallback"] = True
			fallback["title"] = title
			return pid, fallback, fallback
		if (
			cached
			and not cached.get("error")
			and not args.refresh
			and not cached.get("fallback")
			and cached.get("store_url") == store_url
			and cached.get("source") == source
		):
			result = {
				"store_url": store_url,
				"source": source,
				"icon": cached.get("icon", []),
				"hero": cached.get("hero", []),
				"logo": cached.get("logo", []),
			}
			if cached.get("steam_appid"):
				result["steam_appid"] = cached["steam_appid"]
			return pid, result, None
		try:
			result = resolve_source(source, store_url, appid)
		except Exception as exc:
			log(f"{pid}: {source} resolution failed: {exc}")
			if cached and cached.get("store_url") == store_url:
				result = {
					"store_url": store_url,
					"source": source,
					"icon": cached.get("icon", []),
					"hero": cached.get("hero", []),
					"logo": cached.get("logo", []),
				}
				if cached.get("steam_appid"):
					result["steam_appid"] = cached["steam_appid"]
				return pid, result, None
			failure = {"store_url": store_url, "source": source, "icon": [], "hero": [], "logo": [], "error": True}
			return pid, failure, failure
		if result is None:
			failure = {"store_url": store_url, "source": source, "icon": [], "hero": [], "logo": [], "error": True}
			return pid, failure, failure
		return pid, result, result

	resolved = {}
	to_cache = {}
	start = time.time()
	done = 0
	with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
		futures = {pool.submit(resolve_one, pid): pid for pid in port_ids}
		for future in concurrent.futures.as_completed(futures):
			pid, result, cache_entry = future.result()
			resolved[pid] = result
			if cache_entry is not None:
				to_cache[pid] = cache_entry
			done += 1
			if done % 50 == 0 or done == len(port_ids):
				log(f"resolved {done}/{len(port_ids)} ({time.time() - start:.1f}s)")

	for pid, entry in to_cache.items():
		cache[pid] = entry
	live = set(ports)
	cache = {k: v for k, v in cache.items() if k in live}
	CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
	CACHE_FILE.write_text(
		json.dumps({"version": 1, "resolved": cache}, indent=1, sort_keys=True) + "\n",
		encoding="utf-8",
	)

	games = {}
	manual_fields = 0
	for pid in sorted(resolved):
		new_generated = make_entry(port_title(pid, ports[pid]), resolved[pid])
		previous_entry = previous_games.get(pid)
		if isinstance(previous_entry, dict):
			old_title = previous_entry.get("title", new_generated["title"])
			old_result = old_cache.get(pid) or {
				"store_url": None,
				"source": None,
				"icon": [],
				"hero": [],
				"logo": [],
			}
			old_generated = make_entry(old_title, old_result)
			merged = merge_manual_fields(previous_entry, old_generated, new_generated)
			for field in MERGE_FIELDS:
				if field in previous_entry and previous_entry.get(field) != old_generated.get(field):
					manual_fields += 1
			games[pid] = merged
		else:
			games[pid] = new_generated

	if args.only or args.limit:
		games = {**previous_games, **games}

	counts = {"icon": 0, "hero": 0, "logo": 0}
	for entry in games.values():
		for kind in counts:
			if entry.get(kind):
				counts[kind] += 1

	def sort_deep(value):
		if isinstance(value, dict):
			return {key: sort_deep(value[key]) for key in sorted(value)}
		if isinstance(value, list):
			return [sort_deep(item) for item in value]
		return value

	ordered_games = {pid: sort_deep(entry) for pid, entry in sorted(games.items())}
	games_json = json.dumps(ordered_games, indent="\t").replace("\n", "\n\t")
	PORTS_FILE.parent.mkdir(parents=True, exist_ok=True)
	PORTS_FILE.write_text(
		'{\n\t"schema": 1,\n\t"games": ' + games_json + "\n}\n",
		encoding="utf-8",
	)
	log(
		f"wrote {PORTS_FILE.relative_to(HERE)}: {len(games)} ports, "
		f"{counts['icon']} icons, {counts['hero']} heroes, {counts['logo']} logos, "
		f"{manual_fields} manual fields kept"
	)


if __name__ == "__main__":
	main()
