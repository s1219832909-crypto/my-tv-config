#!/usr/bin/env python3
"""
创维 85G6D 自建静态配置仓校验与自动化工具（零第三方依赖）
功能：
  1. 严格校验 tv.json / multi.json / rules/xbpq/*.json 的 JSON 语法
  2. 检查 tv.json 中引用的所有相对路径文件（./...）是否存在
  3. (--update-md5) 自动计算本地 ./jar/*.jar 的 MD5 并写回 tv.json 的 ;md5; 字段
  4. (--check-urls) 探测配置中所有远程 HTTP(S) 链接的连通性
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TV_JSON = ROOT / "tv.json"
MULTI_JSON = ROOT / "multi.json"
XBPQ_DIR = ROOT / "rules" / "xbpq"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 11; TV) AppleWebKit/537.36 Chrome/120.0.0.0"
}


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def strip_jar_md5(value: str) -> str:
    return value.split(";md5;")[0].strip()


def check_json_file(path: Path) -> dict | list | None:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        print(f"[OK] JSON 语法合法: {path.relative_to(ROOT)}")
        return data
    except Exception as exc:
        print(f"[FAIL] JSON 语法错误: {path.relative_to(ROOT)} -> {exc}")
        return None


def update_local_jar_md5(tv_data: dict) -> bool:
    changed = False

    def process_jar_field(raw: str) -> str:
        nonlocal changed
        if not isinstance(raw, str) or not raw.startswith("./"):
            return raw
        rel_part = strip_jar_md5(raw)
        jar_path = (ROOT / rel_part).resolve()
        if jar_path.is_file():
            digest = md5_file(jar_path)
            new_val = f"{rel_part};md5;{digest}"
            if new_val != raw:
                print(f"[MD5更新] {rel_part} -> {digest}")
                changed = True
            return new_val
        return raw

    if "spider" in tv_data and isinstance(tv_data["spider"], str):
        tv_data["spider"] = process_jar_field(tv_data["spider"])

    for site in tv_data.get("sites", []):
        if isinstance(site, dict) and isinstance(site.get("jar"), str):
            site["jar"] = process_jar_field(site["jar"])

    if changed:
        with TV_JSON.open("w", encoding="utf-8", newline="\n") as f:
            json.dump(tv_data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print("[OK] 已自动将最新本地 jar MD5 写回 tv.json")
    else:
        print("[INFO] 没有需要更新的本地 jar MD5")
    return changed


def verify_relative_paths(tv_data: dict) -> list[str]:
    warnings: list[str] = []

    def check_ref(label: str, val: object) -> None:
        if not isinstance(val, str):
            return
        v = val.strip()
        if not v.startswith("./"):
            return
        rel = strip_jar_md5(v)
        target = (ROOT / rel).resolve()
        if target.exists():
            print(f"[OK] 本地文件存在: {label} -> {rel}")
        else:
            msg = f"本地引用缺失: {label} -> {rel}"
            print(f"[WARN] {msg}")
            warnings.append(msg)

    check_ref("spider", tv_data.get("spider"))
    for idx, site in enumerate(tv_data.get("sites", [])):
        if not isinstance(site, dict):
            continue
        name = site.get("name") or site.get("key") or f"site[{idx}]"
        check_ref(f"{name}.jar", site.get("jar"))
        check_ref(f"{name}.api", site.get("api"))
        check_ref(f"{name}.ext", site.get("ext"))

    return warnings


def probe_url(url: str, timeout: int = 8) -> tuple[bool, str]:
    req = urllib.request.Request(url, headers=HEADERS, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return True, f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        if e.code in (403, 405):
            # 某些托管站不支持 HEAD，回退 GET 读首字节
            req_get = urllib.request.Request(url, headers=HEADERS, method="GET")
            try:
                with urllib.request.urlopen(req_get, timeout=timeout) as resp:
                    resp.read(128)
                    return True, f"HTTP {resp.status} (GET)"
            except Exception as e2:
                return False, str(e2)
        return False, f"HTTP {e.code}"
    except Exception as exc:
        return False, str(exc)


def collect_remote_urls(tv_data: dict, multi_data: dict | None) -> list[tuple[str, str]]:
    urls: list[tuple[str, str]] = []

    def add_if_http(label: str, val: object) -> None:
        if isinstance(val, str):
            clean = strip_jar_md5(val)
            if clean.startswith(("http://", "https://")) and "example.com" not in clean and "你的用户名" not in clean:
                urls.append((label, clean))

    add_if_http("tv.spider", tv_data.get("spider"))
    for site in tv_data.get("sites", []):
        if isinstance(site, dict):
            name = site.get("name") or site.get("key") or "site"
            add_if_http(f"{name}.jar", site.get("jar"))
            add_if_http(f"{name}.api", site.get("api"))
            add_if_http(f"{name}.ext", site.get("ext"))

    if isinstance(multi_data, dict):
        for item in multi_data.get("urls", []):
            if isinstance(item, dict):
                add_if_http(f"multi:{item.get('name', 'url')}", item.get("url"))

    return urls


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 TV 配置仓库语法、本地路径与远端连通性")
    parser.add_argument("--update-md5", action="store_true", help="自动计算本地 ./jar/*.jar 的 MD5 并回填 tv.json")
    parser.add_argument("--check-urls", action="store_true", help="联网检测远程链接存活状态")
    parser.add_argument("--strict", action="store_true", help="若本地文件缺失则返回非零退出码")
    args = parser.parse_args()

    errors = 0

    tv_data = check_json_file(TV_JSON)
    if not isinstance(tv_data, dict):
        errors += 1

    multi_data = None
    if MULTI_JSON.exists():
        multi_data = check_json_file(MULTI_JSON)
        if not isinstance(multi_data, dict):
            errors += 1

    if XBPQ_DIR.exists():
        for jf in sorted(XBPQ_DIR.glob("*.json")):
            if check_json_file(jf) is None:
                errors += 1

    if errors > 0 or not isinstance(tv_data, dict):
        print(f"\n校验失败：发现 {errors} 处 JSON 语法错误。")
        return 1

    if args.update_md5:
        update_local_jar_md5(tv_data)

    warnings = verify_relative_paths(tv_data)
    if args.strict and warnings:
        print(f"\n严格模式失败：存在 {len(warnings)} 处缺失的本地引用。")
        return 2

    if args.check_urls:
        remote_urls = collect_remote_urls(tv_data, multi_data)
        if not remote_urls:
            print("[INFO] 当前没有需要探测的真实远程 URL（已自动跳过示例占位地址）。")
        else:
            print(f"\n开始探测 {len(remote_urls)} 个远程链接...")
            dead = 0
            for label, url in remote_urls:
                ok, detail = probe_url(url)
                status = "OK" if ok else "DEAD"
                if not ok:
                    dead += 1
                print(f"  [{status}] {label}: {url} ({detail})")
            if dead:
                print(f"\n注意：有 {dead} 个远程链接不可访问，建议更换或移除。")

    print("\n全部校验完成。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
