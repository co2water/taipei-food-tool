"""在自己電腦上收集不接受（或時常擋下）雲端主機連線的部落格，產生給線上更新用的結果檔。

    python -m pipeline.local_blogs                      # 只收集
    python -m pipeline.local_blogs --upload OWNER/REPO  # 再用 gh 上傳到該 repo 的 blog-facts release

只處理 data/blogs.json 裡標了 "collect": "local" 或 "both" 的站，規則和其他站完全相同：
先查 robots.txt、表明身分、間隔 2 秒、只留標題、連結與事實。網站若連一般連線也拒絕，就不收集。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date
from pathlib import Path

from .live import collect_blogs

RELEASE = "blog-facts"
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "data" / ".cache" / "local"  # 結果檔是這裡的 blogs.json


def main(output_dir=OUTPUT_DIR, **options):
    _posts, status = collect_blogs(output_dir, pick=lambda b: b.get("collect") in ("local", "both"), **options)
    for source in status:
        print(f"{source['name']}：{source['posts']} 篇（{source['updated_at'] or '沒有資料'}）")
    return status


def upload(repo, path=OUTPUT_DIR / "blogs.json", run=subprocess.run):
    """放在 release 附件而不 commit：每次覆蓋，作者要求移除時不會留在 git 歷史裡。"""
    run(["gh", "release", "upload", RELEASE, str(path), "--clobber", "--repo", repo], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="在自己電腦上收集不接受雲端主機連線的部落格")
    parser.add_argument("--upload", metavar="OWNER/REPO", help="收集後用 gh 上傳給線上更新使用")
    args = parser.parse_args()
    started = date.today().isoformat()
    status = main()
    if args.upload:
        upload(args.upload)
        print(f"已上傳到 {args.upload}")
    sys.exit(any((s["updated_at"] or "") < started for s in status))  # 有站沒抓到時回傳 1，排程紀錄看得出來
