# -*- coding: utf-8 -*-
import re, json
from bs4 import BeautifulSoup
s = BeautifulSoup(open('raw/page.html', encoding='utf-8', errors='replace').read(), 'html.parser')
raw = re.sub(r'\s', '', s.select_one('#zoom').get_text())
md = open('processed/中华人民共和国民法典.md', encoding='utf-8').read()
head, body = md.split('---\n\n', 1)
plain = re.sub(r'[\s*#]+', '', body)
print('字符数一致(忽略加粗/H1标记):', raw == plain, len(raw), len(plain))
print('frontmatter 字段数:', len([l for l in head.splitlines() if re.match(r'^\w+:', l)]))
print('代码块/表格/HTML残留:', body.count('```'), body.count('|'), len(re.findall(r'<(p|div|br|strong)', body)))
print('段落数:', len([p for p in body.split('\n\n') if p.strip()]))
