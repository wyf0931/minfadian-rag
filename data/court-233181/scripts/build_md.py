# -*- coding: utf-8 -*-
"""从 court.gov.cn 页面 HTML 提取 div#container 内 div.detail 正文，输出带 YAML frontmatter 的 Markdown。
注意：该页面正文中存在未包裹在 <p> 内的游离文本与 <br/>，故采用“标记替换 + 切段”的方式保证不漏段。
"""
import hashlib, json, re
from datetime import datetime, timezone
from bs4 import BeautifulSoup

SRC = "raw/page.html"
OUT = "processed/中华人民共和国民法典.md"
URL = "https://www.court.gov.cn/zixun/xiangqing/233181.html"
SEP, BOLDMARK = "\x01", "\x00"

soup = BeautifulSoup(open(SRC, encoding="utf-8", errors="replace").read(), "html.parser")
detail = soup.select_one("div#container div.detail") or soup.select_one("div.detail")
assert detail, "未找到正文容器"

title = detail.select_one("div.title").get_text(strip=True)
mes = [li.get_text(strip=True) for li in detail.select(".detail_mes li")]
source = next((m.split("：", 1)[1] for m in mes if m.startswith("来源")), "")
published = next((m.split("：", 1)[1] for m in mes if m.startswith("发布时间")), "")
etr = detail.select_one("div.txt_etr")
editor = etr.get_text(strip=True).split("：", 1)[1] if etr and "：" in etr.get_text() else ""

html = detail.select_one("#zoom").decode_contents()
html = re.sub(r"<br\s*/?>", SEP, html, flags=re.I)
html = re.sub(r"<strong>(.*?)</strong>", BOLDMARK + r"\1" + BOLDMARK, html, flags=re.S | re.I)
html = re.sub(r"</?p[^>]*>|</?div[^>]*>|</?span[^>]*>", SEP, html, flags=re.I)

blocks = []
for seg in re.split(SEP, html):
    seg = seg.strip()
    if not seg:
        continue
    bold = seg.startswith(BOLDMARK) and seg.endswith(BOLDMARK)
    txt = BeautifulSoup(seg, "html.parser").get_text()
    txt = re.sub(r"[ \t\u00a0\r\n]+", "", txt).strip()
    txt = txt.strip(BOLDMARK).strip()
    if not txt:
        continue
    blocks.append(f"**{txt}**" if bold else txt)

if blocks and blocks[0].strip("*") == title:
    blocks[0] = f"# {title}"

md_body = "\n\n".join(blocks)
plain = re.sub(r"\*+", "", md_body)

D = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
U = {'十': 10, '百': 100, '千': 1000}
def cn2int(s):
    total = num = 0
    for ch in s:
        if ch in D: num = D[ch]
        elif ch in U: total += (num or 1) * U[ch]; num = 0
    return total + num
arts = [cn2int(m.group(1)) for m in re.finditer(r"(?m)^第([一二三四五六七八九十百千零]+)条", md_body)]
arts = sorted({a for a in arts if a})
missing = [i for i in range(1, (arts[-1] if arts else 0) + 1) if i not in set(arts)]

fm = {
    "title": title,
    "source": source,
    "published_at": published,
    "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "url": URL,
    "site": "中华人民共和国最高人民法院",
    "channel": "法院资讯 / 要闻",
    "editor": editor,
    "lang": "zh-CN",
    "selector": "div#container > div.detail（正文 #zoom）",
    "converter": "scripts/build_md.py (BeautifulSoup4 -> Markdown)",
    "normalization": "以 <br/> 与块级标签切段；去除段首全角缩进与行内空白；整行 <strong> 转为加粗",
    "paragraphs": len(blocks),
    "article_count": len(arts),
    "article_range": f"第1条 - 第{arts[-1] if arts else 0}条",
    "missing_articles": missing,
    "char_count": len(re.sub(r"\s", "", plain)),
    "content_sha256_16": hashlib.sha256(plain.encode()).hexdigest()[:16],
}
yaml = "---\n" + "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fm.items()) + "---\n\n"
open(OUT, "w", encoding="utf-8").write(yaml + md_body + "\n")
print(json.dumps(fm, ensure_ascii=False, indent=2))
