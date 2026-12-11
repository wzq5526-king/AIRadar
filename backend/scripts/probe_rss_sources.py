#!/usr/bin/env python3
"""RSS 源稳定性探测。

用途：新增或更换 TrendRadar 的 RSS 信源前，先在目标服务器上实测
可达性与稳定性——单次成功不代表稳定，本脚本多轮连打并统计成功率。

用法：
    # 探测内置候选集
    python probe_rss_sources.py

    # 探测单个候选源
    python probe_rss_sources.py --url "https://example.com/feed" --name "示例"

    # 探测文件里的候选（每行：名称 URL）
    python probe_rss_sources.py --file candidates.txt

在服务器上用：
    docker cp probe_rss_sources.py airadar-airadar-api-1:/tmp/
    docker exec airadar-airadar-api-1 /opt/venv/bin/python /tmp/probe_rss_sources.py
"""

from __future__ import annotations

import argparse
import concurrent.futures
import ssl
import sys
import time
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# 默认候选：当前配置里的源，便于对照。
DEFAULT_CANDIDATES = [
    ("huggingface-blog", "https://hf-mirror.com/blog/feed.xml"),
    ("openai-news", "https://openai.com/news/rss.xml"),
    ("infoq-cn", "https://www.infoq.cn/feed"),
    ("techcrunch-ai", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("aws-ml-blog", "https://aws.amazon.com/blogs/machine-learning/feed/"),
    ("nvidia-blog", "https://blogs.nvidia.com/feed/"),
    (
        "arxiv-ai-ml",
        "http://export.arxiv.org/api/query?search_query=cat:cs.AI"
        "&sortBy=submittedDate&sortOrder=descending&max_results=30",
    ),
]


def one_shot(url: str) -> tuple[bool, float, int]:
    started = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        resp = urllib.request.urlopen(req, timeout=25, context=ssl.create_default_context())
        raw = resp.read()
        text = raw.decode("utf-8", errors="ignore")
        count = text.count("<entry") + text.count("<item")
        return True, time.monotonic() - started, count
    except Exception:
        return False, time.monotonic() - started, 0


def probe_all(candidates: list[tuple[str, str]], rounds: int) -> dict:
    stats = {name: {"ok": 0, "times": [], "counts": []} for name, _ in candidates}

    for r in range(rounds):
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            futures = {name: pool.submit(one_shot, url) for name, url in candidates}
            results = {name: fut.result() for name, fut in futures.items()}
        line = []
        for name, (ok, elapsed, count) in results.items():
            if ok:
                stats[name]["ok"] += 1
                stats[name]["times"].append(elapsed)
                stats[name]["counts"].append(count)
            line.append(f"{name}:{'Y' if ok else 'N'}")
        print(f"第 {r + 1} 轮 -> {' '.join(line)}")
        if r < rounds - 1:
            time.sleep(6)

    return stats


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="单个待探测的 URL")
    parser.add_argument("--name", default="custom", help="配合 --url 使用的名称")
    parser.add_argument("--file", help="每行「名称 URL」的候选文件")
    parser.add_argument("--rounds", type=int, default=3, help="探测轮数")
    args = parser.parse_args()

    candidates: list[tuple[str, str]] = []
    if args.url:
        candidates.append((args.name, args.url))
    elif args.file:
        with open(args.file, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    parts = line.split()
                    candidates.append((parts[0], parts[1]))
    else:
        candidates = DEFAULT_CANDIDATES

    stats = probe_all(candidates, args.rounds)

    print()
    print("=" * 92)
    print(f"{'名称':<24}{'成功率':<10}{'平均耗时':<12}{'最慢':<10}{'条目数'}")
    print("-" * 92)
    ranked = sorted(
        stats.items(),
        key=lambda kv: (-kv[1]["ok"], kv[1]["times"][0] if kv[1]["times"] else 999),
    )
    for name, st in ranked:
        rate = f"{st['ok']}/{args.rounds}"
        if st["times"]:
            print(
                f"{name:<24}{rate:<10}"
                f"{sum(st['times']) / len(st['times']):<12.2f}"
                f"{max(st['times']):<10.2f}{max(st['counts'])}"
            )
        else:
            print(f"{name:<24}{rate:<10}{'全部失败':<12}{'-':<10}{'-'}")

    # 成功率不足 2/3 的源不建议上线
    unstable = [n for n, st in stats.items() if st["ok"] * 3 < args.rounds * 2]
    if unstable:
        print(f"\n不建议上线的源（成功率 < 2/3）：{', '.join(unstable)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
