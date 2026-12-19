import csv
import json
import random
import re
from pathlib import Path
from urllib.parse import unquote

CSV_PATH = Path("marvel-wikia-data.csv")
OUT_PATH = Path("data/characters.json")
TARGET_COUNT = 5000


def clean_slug(raw: str) -> str:
    slug = raw.strip().replace("\\/", "/")
    slug = re.sub(r"^/?wiki/", "", slug)
    return unquote(slug).strip("/")


def main():
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"未找到 {CSV_PATH}，请先将 CSV 放到仓库根目录")

    seen = set()
    rows = []

    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            slug = clean_slug(row.get("urlslug", ""))
            name = (row.get("name") or "").strip()
            if not slug or not name or slug in seen:
                continue
            seen.add(slug)

            try:
                appearances = int(float(row.get("APPEARANCES") or 0))
            except ValueError:
                appearances = 0

            rows.append({
                "name": name,
                "urlslug": slug,
                "appearances": appearances,
                "first_appearance": (row.get("FIRST APPEARANCE") or "").strip(),
                "year": (row.get("YEAR") or "").strip(),
            })

    rows.sort(key=lambda x: x["appearances"], reverse=True)
    top = rows[:TARGET_COUNT]

    # 拆分为头部/腰部/冷门三池：头部按热度保留顺序，腰部和冷门固定种子打散
    head = top[:250]
    mid = top[250:1250]
    tail = top[1250:]

    rng = random.Random(42)
    rng.shuffle(mid)
    rng.shuffle(tail)

    interleaved = []
    while head or mid or tail:
        for _ in range(1):
            if head:
                interleaved.append(head.pop(0))
        for _ in range(2):
            if mid:
                interleaved.append(mid.pop(0))
        for _ in range(4):
            if tail:
                interleaved.append(tail.pop(0))

    schedule = []
    for idx, item in enumerate(interleaved, start=1):
        schedule.append({
            "index": idx,
            **item,
            "status": "pending",  # pending | published | skipped
            "tweet_id": None,
            "posted_at": None,
        })

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(schedule, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已生成 {len(schedule)} 条角色排期 -> {OUT_PATH}")


if __name__ == "__main__":
    main()
