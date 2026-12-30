#!/usr/bin/env python3
"""
创维 85G6D 全自动自愈配置构建引擎（纯 Python 标准库，零外部依赖）
核心能力：
  1. 并发拉取 upstreams.json 中的多路公开仓（自动支持中文域名 IDNA 编码、okhttp UA、
     标准 JSON、JSONC //注释、以及伪装图头 ** Base64 编码配置）
  2. 深度体检：实测每路源对应的 spider.jar 是否真的可下载，自动淘汰“表面 200 但 jar 已挂”的假活源
  3. 相对路径绝对化 + 站点级 jar 绑定，安全融合各家精华源
  4. 按「85寸 4K网盘 > 高清国内外剧/电影 > 动漫 > 其他」智能打分排序、自动去重与去噪
  5. 原子保护：若本次全网波动导致健康源不足，保留旧版 auto_best.json 绝不覆盖破坏电视端使用
  6. 输出：auto_best.json（电视永久只填这 1 个地址）、auto_multi.json、status.json
"""

from __future__ import annotations

import base64
import concurrent.futures
import datetime
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
UPSTREAMS_FILE = ROOT / "upstreams.json"
OUT_BEST = ROOT / "auto_best.json"
OUT_MULTI = ROOT / "auto_multi.json"
OUT_STATUS = ROOT / "status.json"
LOCAL_TV = ROOT / "tv.json"

OKHTTP_HEADERS = {
    "User-Agent": "okhttp/4.12.0",
    "Accept": "*/*",
}

DEFAULT_DOH = [
    {"name": "AliDNS", "url": "https://dns.alidns.com/dns-query", "ips": ["223.5.5.5", "223.6.6.6"]},
    {"name": "DNSPod", "url": "https://doh.pub/dns-query", "ips": ["119.29.29.29", "119.28.28.28"]},
]

DEFAULT_RULES = [
    {
        "name": "常见m3u8切片广告过滤",
        "hosts": ["*"],
        "regex": [
            "#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:[5678]\\.[0-9]+,[\\s\\S]*?#EXT-X-DISCONTINUITY"
        ],
    }
]


def make_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


SSL_CTX = make_ssl_context()


def encode_iri(url: str) -> str:
    """将含中文域名或中文路径的 URL 转为标准 ASCII URL（支持 饭太硬.com / 肥猫.com 等）"""
    parsed = urllib.parse.urlsplit(url.strip())
    host = parsed.hostname or ""
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except Exception:
        ascii_host = host
    netloc = ascii_host
    if parsed.port:
        netloc = f"{ascii_host}:{parsed.port}"
    if parsed.username:
        auth = urllib.parse.quote(parsed.username, safe="")
        if parsed.password:
            auth += ":" + urllib.parse.quote(parsed.password, safe="")
        netloc = f"{auth}@{netloc}"
    path = urllib.parse.quote(parsed.path, safe="/:@!$&'()*+,;=-._~%")
    query = urllib.parse.quote(parsed.query, safe="=&/:@!$'()*+,;?-._~%")
    return urllib.parse.urlunsplit((parsed.scheme, netloc, path, query, ""))


def strip_jsonc(text: str) -> str:
    """安全去除 JSONC 中的 // 单行注释、/* */ 多行注释与尾随逗号（不破坏字符串内的 http://）"""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in ("\r", "\n"):
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    cleaned = "".join(out)
    # 去掉对象/数组闭合前的多余逗号
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned.strip()


def try_parse_tvbox_payload(raw_bytes: bytes) -> dict[str, Any] | None:
    """兼容解析纯 JSON、JSONC 注释、以及 ** Base64 伪装图头配置"""
    # 1. 尝试直接按 UTF-8 解析
    try:
        text = raw_bytes.decode("utf-8-sig", errors="ignore").strip()
    except Exception:
        text = ""

    def parse_json_str(s: str) -> dict[str, Any] | None:
        if not s:
            return None
        start = s.find("{")
        end = s.rfind("}")
        if start == -1 or end <= start:
            return None
        candidate = s[start : end + 1]
        for attempt in (candidate, strip_jsonc(candidate)):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict) and ("sites" in obj or "urls" in obj):
                    return obj
            except Exception:
                pass
        return None

    direct = parse_json_str(text)
    if direct is not None:
        return direct

    # 2. 尝试解析伪装图头 + ** + Base64（TVBox 公开仓常见加密壳）
    marker = b"**"
    idx = raw_bytes.find(marker)
    if idx != -1:
        b64_part = raw_bytes[idx + 2 :].strip()
        # 过滤非 base64 空白字符并补齐 padding
        b64_clean = re.sub(rb"\s+", b"", b64_part)
        pad = (-len(b64_clean)) % 4
        if pad:
            b64_clean += b"=" * pad
        try:
            decoded = base64.b64decode(b64_clean).decode("utf-8-sig", errors="ignore")
            obj = parse_json_str(decoded)
            if obj is not None:
                return obj
        except Exception:
            pass

    return None


def fetch_bytes(url: str, timeout: int) -> tuple[bytes | None, str, int, str]:
    """返回 (raw_bytes, final_url, latency_ms, error_msg)"""
    encoded = encode_iri(url)
    req = urllib.request.Request(encoded, headers=OKHTTP_HEADERS, method="GET")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            data = resp.read(8 * 1024 * 1024)  # 上限 8MB
            ms = int((time.monotonic() - t0) * 1000)
            return data, resp.geturl(), ms, ""
    except Exception as exc:
        ms = int((time.monotonic() - t0) * 1000)
        return None, encoded, ms, str(exc)


def split_jar_md5(jar_value: str) -> tuple[str, str]:
    if ";md5;" in jar_value:
        u, m = jar_value.split(";md5;", 1)
        return u.strip(), m.strip()
    return jar_value.strip(), ""


def resolve_ref(base_url: str, value: Any) -> Any:
    """将 ./ 或相对路径解析为绝对 URL，保留 ;md5; 后缀"""
    if not isinstance(value, str):
        return value
    s = value.strip()
    if not s or s.startswith(("http://", "https://", "csp_", "{", "[")):
        return s
    if s.startswith("./") or s.startswith("../"):
        url_part, md5_part = split_jar_md5(s)
        abs_url = urllib.parse.urljoin(base_url, url_part)
        return f"{abs_url};md5;{md5_part}" if md5_part else abs_url
    return s


def probe_jar_alive(jar_value: str, timeout: int) -> tuple[bool, str]:
    """验证 spider.jar 是否真的能下载且不是 404/空壳 HTML"""
    url_part, _ = split_jar_md5(jar_value)
    if not url_part.startswith(("http://", "https://")):
        return False, "非 HTTP 地址"
    encoded = encode_iri(url_part)
    req = urllib.request.Request(encoded, headers=OKHTTP_HEADERS, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            head = resp.read(2048)
            if resp.status >= 400 or len(head) < 64:
                return False, f"HTTP {resp.status} / 内容过短"
            # 简单排除明显 HTML 错误页
            lower = head[:200].lower()
            if b"<html" in lower or b"<!doctype html" in lower:
                return False, "返回 HTML 页面而非 JAR"
            return True, f"HTTP {resp.status}"
    except Exception as exc:
        return False, str(exc)


def score_site(site: dict[str, Any], upstream_weight: int, cfg: dict[str, Any]) -> tuple[int, str]:
    """根据创维 85G6D + 国内外剧/电影/动漫偏好打分；返回 (-1, reason) 表示过滤"""
    name = str(site.get("name") or "").strip()
    key = str(site.get("key") or "").strip()
    api = str(site.get("api") or "").strip()
    if not name or not api:
        return -1, "缺少 name/api"

    combined = f"{name} {key}"
    for bad in cfg.get("exclude_keywords", []):
        if bad and bad.lower() in combined.lower():
            return -1, f"命中过滤词:{bad}"

    prefs = cfg.get("prefer_keywords", {})
    score = upstream_weight

    # 优先识别「配置中心」（用于手机扫码登录夸克/阿里/UC网盘，放末尾不占搜索）
    if any(k in combined for k in prefs.get("config_center", ["配置中心", "网盘配置"])):
        return upstream_weight + 20, "config_center"

    # 首页总分类海报墙（优先匹配豆瓣/片单 API，一打开就有电影/电视剧/动漫/综艺全部分类，点片自动全网聚合搜索！）
    if any(k.lower() in f"{name} {api}".lower() for k in ("doudou", "douban", "片单", "豆瓣")):
        return upstream_weight + 200, "home"
    if any(k in name for k in prefs.get("home_poster", [])):
        score += 130
        category = "home"
    elif any(k in combined for k in prefs.get("movie_drama", [])):
        score += 105
        category = "movie_drama"
    elif any(k in combined for k in prefs.get("pan_4k", [])):
        score += 95
        category = "pan_4k"
    elif any(k in combined for k in prefs.get("anime", [])):
        score += 88
        category = "anime"
    else:
        score += 30
        category = "general"

    # 优先保留可搜索站点（不再因上游省略 quickSearch 字段而惩罚高速主仓）
    if site.get("searchable", 1) == 1:
        score += 12
    if site.get("type") == 3:
        score += 10

    return score, category


def is_blocked_for_china_tv(value: Any) -> bool:
    """国内家庭电视无代理时无法直连 raw.githubusercontent.com / github.com，递归检测过滤"""
    if value is None:
        return False
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    low = text.lower()
    return "raw.githubusercontent.com" in low or "github.com/" in low


def check_one_upstream(up: dict[str, Any], timeout: int, verify_jar: bool) -> dict[str, Any]:
    name = up["name"]
    url = up["url"]
    weight = int(up.get("weight", 80))

    raw, final_url, ms, err = fetch_bytes(url, timeout)
    result: dict[str, Any] = {
        "name": name,
        "url": url,
        "final_url": final_url,
        "weight": weight,
        "latency_ms": ms,
        "alive": False,
        "jar_alive": False,
        "spider": "",
        "site_count": 0,
        "error": err,
        "data": None,
    }
    if raw is None:
        return result

    data = try_parse_tvbox_payload(raw)
    if not data or not isinstance(data.get("sites"), list) or len(data["sites"]) == 0:
        result["error"] = "拉取成功但未能解析出有效 sites 配置"
        return result

    spider_raw = str(data.get("spider") or "").strip()
    spider_abs = resolve_ref(final_url, spider_raw) if spider_raw else ""
    jar_ok = True
    jar_msg = "无主spider"
    if spider_abs and verify_jar:
        jar_ok, jar_msg = probe_jar_alive(spider_abs, timeout)

    result["alive"] = True
    result["jar_alive"] = jar_ok
    result["spider"] = spider_abs
    result["site_count"] = len(data["sites"])
    result["data"] = data
    if not jar_ok:
        result["error"] = f"主 spider.jar 不可用: {jar_msg}"
    return result


def normalize_name(name: str) -> str:
    # 去掉 emoji、符号、空格，用于去重
    return re.sub(r"[\W_]+", "", name, flags=re.UNICODE).lower()


def main() -> int:
    if not UPSTREAMS_FILE.exists():
        print(f"[FAIL] 找不到上游配置文件: {UPSTREAMS_FILE}")
        return 1

    cfg_root = json.loads(UPSTREAMS_FILE.read_text(encoding="utf-8"))
    settings = cfg_root.get("settings", {})
    upstreams = list(cfg_root.get("upstreams", []))
    discovery_indexes = cfg_root.get("discovery_indexes", [])
    timeout = int(settings.get("timeout_sec", 12))
    verify_jar = bool(settings.get("verify_spider_jar", True))
    max_sites = int(settings.get("max_sites", 36))
    min_healthy = int(settings.get("min_healthy_sites", 6))
    max_per_up = int(settings.get("max_sites_per_upstream", 15))

    print(f"============================================================")
    print(f"  创维 85G6D 全自动找源与自愈构建引擎")
    print(f"  固定上游源池: {len(upstreams)} 路 | 动态发现索引: {len(discovery_indexes)} 路 | 目标上限: {max_sites} 站")
    print(f"============================================================\n")

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(check_one_upstream, u, timeout, verify_jar) for u in upstreams]
        for fut in concurrent.futures.as_completed(futs):
            r = fut.result()
            results.append(r)
            tag = "OK" if (r["alive"] and (r["jar_alive"] or not r["spider"])) else ("WARN" if r["alive"] else "DEAD")
            print(f"[{tag:4s}] {r['name']} ({r['latency_ms']}ms) | 站点数:{r['site_count']} | {r['error'] or '健康可用'}")

    # 排序：优先主 jar 存活、权重高、延迟低
    healthy_ups = [
        r for r in results if r["alive"] and (r["jar_alive"] or not r["spider"])
    ]

    # 动态全网发现雷达：当有效国内CDN上游不足 5 路时，自动从多个社区持续维护的雷达索引拉取最新域名并发测活补位（彻底免人工找源！）
    china_healthy = [r for r in healthy_ups if not is_blocked_for_china_tv(r.get("spider"))]
    if len(china_healthy) < 5 and discovery_indexes:
        print(f"\n[自动巡航雷达] 有效国内CDN源仅 {len(china_healthy)} 路，自动全网扫描社区雷达补位...")
        known_urls = {u["url"].strip() for u in upstreams}
        discovered: list[dict[str, Any]] = []
        for idx_cfg in discovery_indexes:
            idx_url = idx_cfg.get("url", "")
            cap = int(idx_cfg.get("max_probe", 15))
            raw, _, _, err = fetch_bytes(idx_url, timeout)
            if not raw:
                print(f"  [SKIP] 动态雷达暂不可达: {idx_cfg.get('name')} ({err})")
                continue
            text = raw.decode("utf-8-sig", errors="ignore").strip()
            added_this = 0
            # 格式 1：多仓 JSON {"urls": [{"name": "...", "url": "..."}]}
            if text.startswith("{"):
                try:
                    jobj = json.loads(strip_jsonc(text))
                    for item in jobj.get("urls", []):
                        if not isinstance(item, dict):
                            continue
                        cand_url = str(item.get("url") or "").strip()
                        if cand_url.startswith(("http://", "https://")) and cand_url not in known_urls:
                            known_urls.add(cand_url)
                            discovered.append({"name": f"雷达-{item.get('name', '新源')}", "url": cand_url, "weight": 80})
                            added_this += 1
                            if added_this >= cap:
                                break
                except Exception:
                    pass
            # 格式 2：TXT（每行 名称,URL1,URL2 或纯 URL）
            if added_this == 0:
                for line in text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "," in line:
                        parts = [p.strip() for p in line.split(",") if p.strip()]
                        if len(parts) < 2:
                            continue
                        d_name, url_list = f"雷达-{parts[0]}", parts[1:]
                    else:
                        d_name, url_list = "雷达-新源", [line]
                    for cand_url in url_list:
                        if cand_url.startswith(("http://", "https://")) and cand_url not in known_urls:
                            known_urls.add(cand_url)
                            discovered.append({"name": d_name, "url": cand_url, "weight": 80})
                            added_this += 1
                            break
                    if added_this >= cap:
                        break
        if discovered:
            print(f"  -> 雷达自动发现 {len(discovered)} 路新候选源，正在并发深度测活...")
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                for fut in concurrent.futures.as_completed([pool.submit(check_one_upstream, u, timeout, verify_jar) for u in discovered]):
                    r = fut.result()
                    results.append(r)
                    if r["alive"] and (r["jar_alive"] or not r["spider"]) and not is_blocked_for_china_tv(r.get("spider")):
                        healthy_ups.append(r)
                        print(f"  [NEW ] {r['name']} ({r['latency_ms']}ms) | 站点数:{r['site_count']} | 已自动补位！")

    healthy_ups.sort(key=lambda x: (-x["weight"], x["latency_ms"]))

    # 组装候选站点（绑定站点级 jar + 相对路径绝对化）
    candidates: list[tuple[int, str, dict[str, Any], str]] = []
    merged_parses: list[dict[str, Any]] = []
    seen_parse_urls: set[str] = set()
    merged_rules: list[dict[str, Any]] = list(DEFAULT_RULES)
    seen_rule_names: set[str] = {r["name"] for r in merged_rules}
    primary_spider = ""
    wallpaper = "https://tuapi.eees.cc/api.php?category=fengjing&type=302"

    for up in healthy_ups:
        data = up["data"]
        base_url = up["final_url"]
        up_spider = up["spider"]
        # 优先选择国内直连稳定（非 raw.githubusercontent.com）的 spider 作为主 spider
        if up_spider:
            if not primary_spider:
                primary_spider = up_spider
            elif "raw.githubusercontent.com" in primary_spider and "raw.githubusercontent.com" not in up_spider:
                primary_spider = up_spider
        if isinstance(data.get("wallpaper"), str) and data["wallpaper"].startswith("http"):
            wallpaper = data["wallpaper"]

        # 合并解析 parses（最多保留 8 个，过滤 github 链接）
        for p in data.get("parses", []):
            if isinstance(p, dict) and isinstance(p.get("url"), str):
                u = p["url"].strip()
                if u and not is_blocked_for_china_tv(u) and u not in seen_parse_urls and len(merged_parses) < 8:
                    seen_parse_urls.add(u)
                    merged_parses.append(p)

        # 合并去广告 rules（最多保留 15 条）
        for rl in data.get("rules", []):
            if isinstance(rl, dict):
                rn = str(rl.get("name") or "")
                if rn and rn not in seen_rule_names and len(merged_rules) < 15:
                    seen_rule_names.add(rn)
                    merged_rules.append(rl)

        per_up_scored: list[tuple[int, str, dict[str, Any]]] = []
        for raw_site in data.get("sites", []):
            if not isinstance(raw_site, dict):
                continue
            sc, cat = score_site(raw_site, up["weight"], settings)
            if sc < 0:
                continue

            site = dict(raw_site)
            site["api"] = resolve_ref(base_url, site.get("api"))
            if "ext" in site:
                site["ext"] = resolve_ref(base_url, site.get("ext"))

            # 关键：为 type: 3 站点显式绑定其上游 spider.jar，实现跨仓库安全混搭
            if site.get("type") == 3:
                if site.get("jar"):
                    site["jar"] = resolve_ref(base_url, site["jar"])
                elif up_spider:
                    site["jar"] = up_spider

            # 关键过滤：剔除任何依赖 raw.githubusercontent.com / github.com 的站点（国内电视无代理必然打不开！）
            if (
                is_blocked_for_china_tv(site.get("jar"))
                or is_blocked_for_china_tv(site.get("api"))
                or is_blocked_for_china_tv(site.get("ext"))
            ):
                continue

            # 统一网盘登录入口：4K 网盘站与配置中心只保留「王二小」这一套（8+个4K站共用唯一1个配置中心，彻底告别多套重复登录！）
            if cat in ("pan_4k", "config_center") and "王二小" not in up["name"]:
                continue

            # 确保允许聚合搜索（电视端自动搜片切源核心）
            if "searchable" not in site:
                site["searchable"] = 1
            if "quickSearch" not in site:
                site["quickSearch"] = 1

            per_up_scored.append((sc, cat, site))

        # 每个上游按分类均衡摘取，避免影视站把同一上游里的优质动漫站挤掉！
        per_up_scored.sort(key=lambda x: -x[0])
        per_cat_quota = {"home": 1, "movie_drama": 8, "pan_4k": 10, "anime": 6, "general": 2, "config_center": 1}
        per_cat_taken: dict[str, int] = {}
        for sc, cat, site in per_up_scored:
            q = per_cat_quota.get(cat, 2)
            if per_cat_taken.get(cat, 0) >= q:
                continue
            per_cat_taken[cat] = per_cat_taken.get(cat, 0) + 1
            candidates.append((sc, cat, site, up["name"]))

    # 全局去重并平衡分类配额（免登录高清剧/电影与4K网盘、动漫均衡，配置中心放最末尾方便登网盘）
    candidates.sort(key=lambda x: -x[0])
    selected_sites: list[dict[str, Any]] = []
    config_center_sites: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_sig: set[tuple[str, str]] = set()
    seen_names: set[str] = set()
    cat_counts: dict[str, int] = {"home": 0, "movie_drama": 0, "pan_4k": 0, "anime": 0, "general": 0, "config_center": 0}
    cat_caps = {"home": 1, "movie_drama": 16, "pan_4k": 10, "anime": 8, "general": 0, "config_center": 1}

    for sc, cat, site, up_name in candidates:
        if cat == "config_center":
            if cat_counts["config_center"] >= cat_caps["config_center"]:
                continue
            sig = (str(site.get("api", "")), str(site.get("jar", "")))
            if sig in seen_sig:
                continue
            seen_sig.add(sig)
            site["searchable"] = 0
            site["quickSearch"] = 0
            orig_key = str(site.get("key") or f"cfg_{len(config_center_sites)}")
            k = orig_key
            suffix = 2
            while k in seen_keys:
                k = f"{orig_key}_{suffix}"
                suffix += 1
            site["key"] = k
            site["name"] = f"⚙️ {site.get('name', '配置中心')} ({up_name})"
            seen_keys.add(k)
            config_center_sites.append(site)
            cat_counts["config_center"] += 1
            continue

        if len(selected_sites) >= max_sites - 2:
            continue
        if cat_counts.get(cat, 0) >= cat_caps.get(cat, 5):
            continue
        sig = (str(site.get("api", "")), json.dumps(site.get("ext", ""), ensure_ascii=False, sort_keys=True))
        n_name = normalize_name(str(site.get("name", "")))
        if sig in seen_sig or (n_name and n_name in seen_names):
            continue
        seen_sig.add(sig)
        if n_name:
            seen_names.add(n_name)

        # 防止跨仓 key 冲突
        orig_key = str(site.get("key") or f"auto_{len(selected_sites)}")
        k = orig_key
        suffix = 2
        while k in seen_keys:
            k = f"{orig_key}_{suffix}"
            suffix += 1
        site["key"] = k
        seen_keys.add(k)

        if cat == "home":
            site["name"] = "🎬 豆瓣片单┃全部分类"
        selected_sites.append(site)
        cat_counts[cat] = cat_counts.get(cat, 0) + 1

    # 调整首页顶部顺序（把最稳、最常用的放最前面）：
    # 01 豆瓣总片单 -> 02 玩偶4K / 03 花卷4K（统一走王二小唯一配置中心）-> 04 唯一网盘配置中心 -> 厂长/瓜子/糯米/韩迷等免登录秒播主力...
    home_sites = [s for s in selected_sites if s.get("name") == "🎬 豆瓣片单┃全部分类"]
    rest_sites = [s for s in selected_sites if s.get("name") != "🎬 豆瓣片单┃全部分类"]
    top_priority_keywords = ("玩偶", "花卷", "厂长", "瓜子┃不卡", "糯米")
    top_front: list[dict[str, Any]] = []
    for kw in top_priority_keywords:
        for s in rest_sites:
            if kw in str(s.get("name", "")) and s not in top_front:
                top_front.append(s)
                break
    top_front_keys = {s.get("key") for s in top_front}
    rest_sites = [s for s in rest_sites if s.get("key") not in top_front_keys]

    selected_sites = home_sites + top_front[:2] + config_center_sites[:1] + top_front[2:] + rest_sites

    # 保证首页第 1 顺位是 100% 通用 .jar 分类总站（零 QuickJS 依赖，完美兼容 CupO / Z影视 / 影视仓 / FongMi）
    # 开启 indexs=1，点任意海报自动跨全部健康站聚合搜片秒播！
    if selected_sites and selected_sites[0].get("name") == "🎬 豆瓣片单┃全部分类":
        selected_sites[0]["indexs"] = 1
        selected_sites[0]["filterable"] = 1

    # 补充自建规则（如果用户在 tv.json 里加了非模板的本地规则，也自动保留在最前面）
    if LOCAL_TV.exists():
        try:
            local_data = json.loads(LOCAL_TV.read_text(encoding="utf-8"))
            for ls in local_data.get("sites", []):
                if isinstance(ls, dict) and not str(ls.get("key", "")).startswith("template_"):
                    if ls.get("key") not in seen_keys:
                        selected_sites.insert(0, ls)
                        seen_keys.add(str(ls.get("key")))
        except Exception:
            pass

    now_iso = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")

    status_report = {
        "updated_at": now_iso,
        "healthy_upstreams": len(healthy_ups),
        "total_upstreams": len(upstreams),
        "selected_sites": len(selected_sites),
        "category_breakdown": cat_counts,
        "preserved_previous_best": False,
        "upstreams": [
            {
                "name": r["name"],
                "url": r["url"],
                "alive": r["alive"],
                "jar_alive": r["jar_alive"],
                "latency_ms": r["latency_ms"],
                "site_count": r["site_count"],
                "error": r["error"],
            }
            for r in sorted(results, key=lambda x: (not (x["alive"] and x["jar_alive"]), x["latency_ms"]))
        ],
    }

    print(f"\n健康上游: {len(healthy_ups)}/{len(upstreams)} | 精选站点数: {len(selected_sites)} | 分布: {cat_counts}")

    # 原子保护：健康站点不足时保留上一次正常产物
    if len(selected_sites) < min_healthy:
        print(f"[WARN] 本次健康站点 ({len(selected_sites)}) 低于安全阈值 ({min_healthy})！")
        if OUT_BEST.exists():
            print("[SAFE] 已触发自愈回滚保护：保留上一版可用的 auto_best.json，不覆盖！")
            status_report["preserved_previous_best"] = True
            OUT_STATUS.write_text(json.dumps(status_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 0
        print("[FAIL] 且不存在历史 auto_best.json，本次未能生成有效配置。")
        OUT_STATUS.write_text(json.dumps(status_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 1

    best_config = {
        "spider": primary_spider,
        "wallpaper": wallpaper,
        "doh": DEFAULT_DOH,
        "sites": selected_sites,
        "parses": merged_parses or [{"name": "Web聚合", "type": 3, "url": "Web"}],
        "rules": merged_rules,
        "flags": ["youku", "qq", "iqiyi", "qiyi", "mgtv", "bilibili", "bili", "letv", "sohu", "pptv"],
        "lives": [],
    }
    OUT_BEST.write_text(json.dumps(best_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 生成全自动测活多仓（按健康与延迟排序，自动踢掉死仓）
    multi_urls = [
        {"name": f"⚡ 全自动精选融合仓 ({len(selected_sites)}站·每日自愈)", "url": "./auto_best.json"}
    ]
    for up in healthy_ups:
        multi_urls.append({"name": f"✅ {up['name']} ({up['latency_ms']}ms)", "url": up["url"]})
    OUT_MULTI.write_text(json.dumps({"urls": multi_urls}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    OUT_STATUS.write_text(json.dumps(status_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[OK] 已生成全自动最优单仓: {OUT_BEST.name} ({len(selected_sites)} 站)")
    print(f"[OK] 已生成全自动测活多仓: {OUT_MULTI.name} ({len(multi_urls)} 路)")
    print(f"[OK] 已生成运行状态报告:   {OUT_STATUS.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
