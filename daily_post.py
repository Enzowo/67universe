import io
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from openai import OpenAI
from PIL import Image, ImageDraw, ImageFont, ImageOps

DATA_PATH = Path("data/characters.json")
OUTPUT_DIR = Path("output")
CARD_PATH = OUTPUT_DIR / "card.png"
PREVIEW_PATH = OUTPUT_DIR / "preview.txt"
FONTS_DIR = Path("fonts")

FANDOM_API = "https://marvel.fandom.com/api.php"
HEADERS = {"User-Agent": "MarvelDailyArchiveBot/1.0"}


def x_weighted_len(text: str) -> int:
    # 保守估算 X 权重：基础拉丁及常见符号记 1，中文与 Emoji 记 2
    return sum(1 if ord(ch) <= 0x10FF else 2 for ch in text)


def load_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = sorted(list(FONTS_DIR.glob("*.ttf")) + list(FONTS_DIR.glob("*.otf")))
    if not candidates:
        raise FileNotFoundError("fonts/ 目录下未找到 .ttf 或 .otf 中文字体文件")
    return ImageFont.truetype(str(candidates[0]), size)


def clean_wikitext(raw: str) -> str:
    text = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"<ref[^/>]*/>", "", text)
    text = re.sub(r"<br\s*/?>", ", ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", text)
    for _ in range(3):
        text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    return re.sub(r"\s+", " ", text).strip()


def fetch_fandom_character(slug: str) -> dict | None:
    params = {
        "action": "query",
        "format": "json",
        "redirects": 1,
        "titles": slug,
        "prop": "pageimages|revisions",
        "pithumbsize": 800,
        "rvprop": "content",
        "rvslots": "main",
    }
    resp = requests.get(FANDOM_API, params=params, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    if not pages:
        return None

    page = next(iter(pages.values()))
    if "missing" in page:
        return None

    img_url = page.get("thumbnail", {}).get("source")
    if not img_url:
        return None

    img_resp = requests.get(img_url, headers=HEADERS, timeout=25)
    img_resp.raise_for_status()
    portrait = Image.open(io.BytesIO(img_resp.content)).convert("RGB")

    wikitext = (
        page.get("revisions", [{}])[0]
        .get("slots", {})
        .get("main", {})
        .get("*", "")
    )

    m_first = re.search(r"\|\s*First\s*=\s*(.+)", wikitext)
    first_comic = clean_wikitext(m_first.group(1)) if m_first else ""

    return {
        "title": page.get("title", slug),
        "portrait": portrait,
        "first_comic": first_comic[:120],
        "lore": clean_wikitext(wikitext)[:3500],
    }


def generate_copy(entry: dict, fetched: dict) -> dict:
    client = OpenAI(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ.get("LLM_BASE_URL", "https://api.deepseek.com"),
    )
    model = os.environ.get("LLM_MODEL", "deepseek-chat")

    system_prompt = (
        "你是漫威漫画档案账号编辑，文风克制、有趣、有冷知识质感，像老美漫迷讲档案一样自然。"
        "你必须只输出合法 JSON，不要包含 Markdown 代码块。"
    )
    user_prompt = f"""请根据以下资料生成一条 X (Twitter) 帖子文案与角色卡文字：
编号：#{entry['index']:04d}/5000
英文原名：{entry['name']}
初次登场年月：{entry['first_appearance'] or '未知'}
初次登场漫画：{fetched['first_comic'] or '未知'}
Wiki 摘要：{fetched['lore']}

返回 JSON 字段：
- "name_cn": 中文常见译名（若无通用译名则音译）
- "first_comic_clean": 简洁版初次登场漫画名，如 "Amazing Fantasy #15"（若不明写 "Marvel Comics Archive"）
- "hook": 20~38 个汉字的一句话反常识简介或冷知识，适合印在卡片上
- "tweet_body": 65~95 个汉字的正文（不要带编号、不要带 #标签、不要堆砌感叹号，讲清核心设定 + 1 个有趣细节或冷知识）
"""
    completion = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.7,
    )
    raw = completion.choices[0].message.content.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    return json.loads(raw)


def wrap_by_width(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    lines, cur = [], ""
    for ch in text.replace("\n", " "):
        test = cur + ch
        if draw.textlength(test, font=font) <= max_width:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = ch
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    elif cur and lines:
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def render_card(entry: dict, copy_data: dict, portrait: Image.Image) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    W, H = 1200, 675
    bg_color = (246, 240, 226)
    ink = (24, 24, 24)
    accent = (196, 45, 38)
    muted = (95, 90, 82)

    img = Image.new("RGB", (W, H), bg_color)
    draw = ImageDraw.Draw(img)

    draw.rectangle([16, 16, W - 16, H - 16], outline=ink, width=5)

    px, py, pw, ph = 46, 48, 410, 579
    draw.rectangle([px + 7, py + 7, px + pw + 7, py + ph + 7], fill=ink)
    fitted = ImageOps.fit(portrait, (pw, ph), method=Image.Resampling.LANCZOS, centering=(0.5, 0.2))
    img.paste(fitted, (px, py))
    draw.rectangle([px, py, px + pw, py + ph], outline=ink, width=4)

    rx, max_w = 505, 640
    f_badge = load_font(22)
    f_title = load_font(54)
    f_sub = load_font(26)
    f_meta_label = load_font(18)
    f_meta_val = load_font(26)
    f_hook = load_font(27)
    f_foot = load_font(18)

    badge_text = f"NO. {entry['index']:04d} / 5000"
    bw = int(draw.textlength(badge_text, font=f_badge)) + 34
    draw.rectangle([rx, 52, rx + bw, 94], fill=accent)
    draw.text((rx + 17, 59), badge_text, font=f_badge, fill=(255, 255, 255))

    y = 122
    name_cn = copy_data.get("name_cn", entry["name"]).strip()
    for line in wrap_by_width(draw, name_cn, f_title, max_w, 2):
        draw.text((rx, y), line, font=f_title, fill=ink)
        y += 66

    en_name = re.sub(r"\s*\(Earth-616\)\s*", "", entry["name"]).strip()
    en_lines = wrap_by_width(draw, en_name, f_sub, max_w, 1)
    if en_lines:
        draw.text((rx, y + 6), en_lines[0], font=f_sub, fill=muted)
    y += 58

    draw.line([(rx, y), (rx + max_w, y)], fill=ink, width=3)
    y += 28

    first_year = entry["year"] or (entry["first_appearance"][-4:] if entry["first_appearance"] else "—")
    first_comic = copy_data.get("first_comic_clean") or entry["first_appearance"] or "Marvel Comics"
    draw.text((rx, y), "FIRST APPEARANCE", font=f_meta_label, fill=accent)
    y += 28
    meta_line = f"{first_year}  ·  {first_comic}"
    for line in wrap_by_width(draw, meta_line, f_meta_val, max_w, 2):
        draw.text((rx, y), line, font=f_meta_val, fill=ink)
        y += 36

    y += 28
    hook = copy_data.get("hook", "").strip()
    hook_lines = wrap_by_width(draw, hook, f_hook, max_w - 28, 3)
    block_h = max(44, len(hook_lines) * 40)
    draw.rectangle([rx, y, rx + 7, y + block_h - 6], fill=accent)
    for i, line in enumerate(hook_lines):
        draw.text((rx + 24, y + i * 40), line, font=f_hook, fill=ink)

    draw.line([(rx, 588), (rx + max_w, 588)], fill=(185, 178, 162), width=2)
    draw.text((rx, 602), "MARVEL ARCHIVE  ·  EARTH-616", font=f_foot, fill=muted)

    img.save(CARD_PATH, format="PNG", optimize=True)


def build_tweet_text(entry: dict, copy_data: dict) -> str:
    name_cn = copy_data.get("name_cn", "").strip()
    en_clean = re.sub(r"\s*\(Earth-616\)\s*", "", entry["name"]).strip()
    header = f"#{entry['index']:04d}/5000 {name_cn}"
    if name_cn and name_cn.lower() != en_clean.lower():
        header += f" ({en_clean})"
    tags = "\n\n#Marvel #漫威 #67宇宙 #67"
    body = copy_data.get("tweet_body", "").strip()

    full = f"{header}\n\n{body}{tags}"
    while x_weighted_len(full) > 272 and len(body) > 10:
        body = body[:-2].rstrip("，。；、 ")
        full = f"{header}\n\n{body}…{tags}"
    return full


def send_to_telegram(text: str, image_path: Path) -> str | None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token and not chat_id:
        print("未配置 Telegram Secrets，跳过手机推送（成品已保存到 output/ 供下载）。")
        return None
    if not token or not chat_id:
        print("警告：TELEGRAM_BOT_TOKEN 或 TELEGRAM_CHAT_ID 缺一项，跳过推送。")
        return None

    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    with image_path.open("rb") as f:
        resp = requests.post(
            url,
            data={"chat_id": chat_id, "caption": text},
            files={"photo": f},
            timeout=30,
        )
    resp.raise_for_status()
    payload = resp.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram 推送失败: {payload}")
    return str(payload["result"]["message_id"])


def main():
    dry_run = os.environ.get("DRY_RUN", "false").lower() == "true"
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))

    attempts = 0
    chosen = None
    fetched = None

    for entry in data:
        if entry["status"] != "pending":
            continue
        attempts += 1
        print(f"尝试拉取 #{entry['index']:04d} {entry['name']} ({entry['urlslug']})")
        result = fetch_fandom_character(entry["urlslug"])
        if result:
            chosen, fetched = entry, result
            break

        print("  缺图或词条失效，标记 skipped")
        if not dry_run:
            entry["status"] = "skipped"
        if attempts >= 3:
            break

    if not chosen:
        if not dry_run:
            DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        raise RuntimeError("连续 3 个待发角色均无法获取图片，本次中止")

    copy_data = generate_copy(chosen, fetched)
    render_card(chosen, copy_data, fetched["portrait"])
    tweet_text = build_tweet_text(chosen, copy_data)
    PREVIEW_PATH.write_text(tweet_text, encoding="utf-8")

    print("=== 生成文案预览 ===")
    print(tweet_text)
    print(f"加权长度: {x_weighted_len(tweet_text)}")

    msg_id = send_to_telegram(tweet_text, CARD_PATH)
    if msg_id:
        print(f"Telegram 推送成功！message_id: {msg_id}")

    if dry_run:
        print("DRY_RUN 模式：未更新 data/characters.json 进度。")
        return

    chosen["status"] = "delivered"
    chosen["telegram_message_id"] = msg_id
    chosen["delivered_at"] = datetime.now(timezone.utc).isoformat()
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已更新进度：#{chosen['index']:04d} -> delivered")


if __name__ == "__main__":
    main()
