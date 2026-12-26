"""Grounding 确定性校验层（S5）——纯函数，无 IO 副作用（只读语料文本）。

门禁（G-01/G-02/G-03/G-04）在代码里强制执行，**不依赖 LLM 自觉**。
契约见 USER_STORIES.md §7.3；本实现向后兼容地增加了可选关键字参数
``query`` / ``refuse_threshold`` / ``direct_hit`` / ``coverage``，用于落地：

- AC-5.5 第③条域外拒答触发（ADR-07 管辖域判定，替代纯词表命中）；
- QD-02 双分数分离（ADR-08）：``top_score`` 只来自 BM25 检索，条号直达用 ``direct_hit``；
- QD-05 绝对相关性下限：BM25 分 + 查询词覆盖率双条件。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from app import corpus
from app.numeral import iter_article_mentions
from app.text import normalize

# 实质结论性表述（用于 G-01：无引用却有结论 → 拒答）
_SUBSTANTIVE = (
    "可以", "应当", "有权", "无效", "有效", "不得", "须", "属于", "构成",
    "承担", "赔偿", "返还", "解除", "支持", "无权", "视为", "推定", "成立",
)
# 纯"未规定/无法回答"型表述（允许无引用通过）
_NO_ANSWER = ("未规定", "无法回答", "超出", "不属于民法典", "没有相关", "未涉及", "无法确定")

# --------------------------------------------------------------------------- #
# 管辖域判定（ADR-07）
# 民法典调整的是平等主体之间的人身/财产关系（总则、物权、合同、人格权、婚姻家庭、
# 继承、侵权责任）。下列领域由**专门法**调整：命中即拒答，并说明"可能涉及 X 法"。
# 分级：
#   hard  —— 领域专属词，直接判域外；
#   soft  —— 歧义词（如"罚款/起诉/工资"也可能出现在民事语境），仅当整句没有
#            ``_CIVIL_ANCHORS`` 中的民事锚点时才判域外。
# --------------------------------------------------------------------------- #
_DOMAINS: tuple[tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "刑法",
        ("《中华人民共和国刑法》",),
        ("刑法", "刑事", "犯罪", "判刑", "判几年", "坐牢", "醉驾", "酒驾", "盗窃",
         "诈骗", "抢劫", "故意伤害", "杀人", "毒品", "有期徒刑", "无期徒刑", "死刑", "缓刑"),
        (),
    ),
    (
        "劳动法",
        ("《中华人民共和国劳动法》", "《中华人民共和国劳动合同法》",
         "《中华人民共和国劳动争议调解仲裁法》"),
        ("劳动仲裁", "劳动法", "劳动合同", "工伤", "社保", "公积金", "劳动局",
         "加班费", "五险一金", "最低工资", "试用期"),
        ("工资", "辞退", "裁员", "离职补偿"),
    ),
    (
        "税法",
        ("《中华人民共和国个人所得税法》", "《中华人民共和国税收征收管理法》"),
        ("税率", "个税", "所得税", "增值税", "纳税", "交税", "缴税", "避税", "偷税",
         "发票", "税务"),
        (),
    ),
    (
        "公司法",
        ("《中华人民共和国公司法》",),
        ("公司法", "公司章程", "股东", "分红", "股权", "注册资本", "股东会", "董事会",
         "监事会", "破产", "公司注销", "企业注销", "公司清算", "企业清算", "注销公司"),
        (),
    ),
    (
        "行政法",
        ("《中华人民共和国行政处罚法》", "《中华人民共和国行政诉讼法》"),
        ("行政处罚", "行政诉讼", "行政拘留", "拘留", "吊销", "交警", "户籍", "护照", "签证"),
        ("罚款", "政府"),
    ),
    (
        "知识产权法",
        ("《中华人民共和国专利法》", "《中华人民共和国商标法》", "《中华人民共和国著作权法》"),
        ("专利", "商标", "著作权登记", "知识产权局", "版权登记"),
        (),
    ),
    (
        "民事诉讼法",
        ("《中华人民共和国民事诉讼法》",),
        ("起诉流程", "立案", "上诉", "申请执行", "强制执行", "诉讼费", "管辖法院", "执行局"),
        ("起诉", "执行"),
    ),
    (
        "非法律",
        (),
        ("焦虑", "抑郁", "想哭", "心理", "股票", "基金", "房价", "天气", "编程", "python"),
        (),
    ),
)

# 搭配型硬信号：单个词（注销/清算/解散）在民法典里有民事用法（注销抵押登记、
# 法人解散清算），只有与"公司/企业"同现时才是公司法专属事务（ADR-07 扩展）。
_HARD_PATTERNS: tuple[tuple[re.Pattern[str], str, tuple[str, ...]], ...] = (
    (
        re.compile(r"(公司|企业)[^，。；？]{0,8}(注销|清算|解散)"),
        "公司法",
        ("《中华人民共和国公司法》", "《中华人民共和国企业破产法》"),
    ),
    (
        re.compile(r"(注销|清算|解散)[^，。；？]{0,6}(公司|企业)"),
        "公司法",
        ("《中华人民共和国公司法》",),
    ),
)


# 民事锚点：出现这些词说明问题落在民法典调整范围内（用于软化 soft 信号）。
_CIVIL_ANCHORS = (
    "合同", "协议", "条款", "违约", "赔偿", "租赁", "借款", "买卖", "婚姻", "夫妻",
    "离婚", "抚养", "继承", "遗嘱", "侵权", "损害", "物权", "所有权", "抵押", "质押",
    "保证", "定金", "押金", "赠与", "代理", "时效", "民事", "人格", "隐私", "名誉",
    "监护", "收养", "债务", "财产", "居住权", "地役权", "占有",
)


# 程序性/刑事性信号（QD-27）：这些词出现时，无论是否有民事锚点，都视为混合域。
# - 刑事/行政程序：报警、判刑、坐牢、罚款多少、行政处罚… → 拒答并说明民事部分可参考；
# - 纯程序：起诉、仲裁、上诉、立案、强制执行… → 保留实体法作答，但显式切分程序部分。
_CRIMINAL_ADMIN_SIGNALS = (
    "报警", "判刑", "判几年", "坐牢", "有期徒刑", "无期徒刑", "死刑", "缓刑",
    "行政处罚", "行政拘留", "拘留", "罚款多少", "吊销", "交警", "户籍", "护照", "签证",
)
_PROCEDURAL_SIGNALS = (
    "起诉", "仲裁", "上诉", "立案", "强制执行", "执行局", "诉讼费", "管辖法院",
    "去法院", "法院告", "打官司", "诉讼程序",
)


@dataclass(frozen=True)
class ScopeResult:
    """管辖域判定结果。``out=True`` 表示超出民法典调整范围。"""

    out: bool
    signal: str = ""
    domains: tuple[str, ...] = ()
    laws: tuple[str, ...] = ()
    mixed: bool = False
    criminal_admin: bool = False
    procedural: bool = False

    @property
    def reason(self) -> str:
        if not self.out:
            return ""
        if self.criminal_admin:
            return (
                "该问题包含报警/刑事或行政程序信号，超出本助手范围"
                "（本助手仅覆盖《民法典》民事条文，不回答刑事、行政处罚与诉讼程序）。"
                "民事部分可参考民法典一般条款，但以下内容不构成结论。"
            )
        if self.domains == ("非法律",):
            return "该问题不属于法律咨询范畴（本助手仅回答《民法典》相关的民事法律问题）。"
        laws = "、".join(self.laws) if self.laws else "相关专门法律"
        return (
            f"该问题可能涉及{laws}，超出本助手范围"
            "（本助手仅覆盖《民法典》1260 条，不含其他法律与诉讼程序）。"
        )

    @property
    def mixed_note(self) -> str:
        """混合域（程序+实体）作答时的显式切分说明。"""
        if not self.mixed or self.out:
            return ""
        return (
            "\n\n> ⚠️ 该问题包含程序性部分（起诉/立案/管辖/诉讼费/仲裁等），"
            "程序法内容超出本助手范围；以下仅就《民法典》实体法部分作答。"
        )


@dataclass
class Verdict:
    pass_: bool
    violations: list[dict] = field(default_factory=list)
    final_md: str = ""
    refused: bool = False
    confidence: str = "high"

    def as_dict(self) -> dict:
        return {
            "pass_": self.pass_,
            "violations": self.violations,
            "final_md": self.final_md,
            "refused": self.refused,
            "confidence": self.confidence,
        }


def disclaimer_text() -> str:
    """G-03 免责声明（含效力未核验）。"""
    ver = corpus.corpus_version()
    promulgated = ver.get("promulgated_at") or "2020-05-28"
    return (
        "\n\n---\n"
        "> ⚠️ 本回答由 AI 依据《中华人民共和国民法典》条文自动生成，仅供参考，"
        "**不构成法律意见，也不构成律师意见**。"
        f"所引条文为 {promulgated} 颁布原文，**效力未核验**（可能与现行有效版本存在差异）。"
        "涉及具体权益，请咨询执业律师。"
    )


def detect_scope(query: str) -> ScopeResult:
    """管辖域判定 + 程序/刑事双通道（ADR-07 / QD-27）。

    1. 先按领域收集 hard/soft 信号；hard → 域外。
    2. soft + 民事锚点 → 留在域内（避免"合同约定罚款条款"被误伤）。
    3. 程序/刑事信号（QD-27）：
       - 报警/判刑/坐牢/罚款多少/行政处罚… → 混合域且域外（拒答 + 民事参考）；
       - 起诉/仲裁/上诉/立案… → 混合域但留在域内（实体法作答 + 程序部分声明）。
    """
    q = query or ""
    criminal_admin = next((s for s in _CRIMINAL_ADMIN_SIGNALS if s in q), "")
    procedural = next((s for s in _PROCEDURAL_SIGNALS if s in q), "")
    has_civil_anchor = any(a in q for a in _CIVIL_ANCHORS)

    domains: list[str] = []
    laws: list[str] = []
    signals: list[str] = []
    has_hard = False
    for pattern, domain, domain_laws in _HARD_PATTERNS:
        m = pattern.search(q)
        if m:
            domains.append(domain)
            laws.extend(domain_laws)
            signals.append(m.group(0))
            has_hard = True
    for domain, domain_laws, hard, soft in _DOMAINS:
        hit = ""
        hard_hit = next((s for s in hard if s in q), "")
        if hard_hit:
            hit = hard_hit
            has_hard = True
        else:
            hit = next((s for s in soft if s in q), "")
        if hit:
            domains.append(domain)
            laws.extend(domain_laws)
            signals.append(hit)

    # 刑事/行政程序信号：即使有民事锚点也判混合域 → 拒答并提示民事部分可参考。
    if criminal_admin:
        return ScopeResult(
            True,
            criminal_admin,
            tuple(domains) or ("刑事/行政程序",),
            tuple(dict.fromkeys(laws)),
            mixed=True,
            criminal_admin=True,
            procedural=bool(procedural),
        )

    if not domains:
        return ScopeResult(
            False, "", (), (), mixed=bool(procedural), procedural=bool(procedural)
        )
    if not has_hard and has_civil_anchor:
        # 歧义词 + 民事锚点 → 留在域内；程序信号只加声明，不拒答。
        return ScopeResult(
            False, "", (), (), mixed=bool(procedural), procedural=bool(procedural)
        )
    return ScopeResult(
        True,
        signals[0],
        tuple(domains),
        tuple(dict.fromkeys(laws)),
        mixed=bool(procedural),
        procedural=bool(procedural),
    )


# 依赖上文的指代式追问：会话无上文时无法确定指向，应请用户补充完整问题，
# 而不是凭字面检索出一批"可能相关"的条文糊弄（Round-3：ADR-10 §边界）。
_DANGLING_LEADS = ("那", "那么", "还有", "然后")
_DANGLING_PRONOUNS = ("它", "其例外", "上述", "前面", "刚才", "这条", "那条")


def detect_dangling_reference(query: str) -> bool:
    """是否为"离开上文就无法解释"的指代式追问。"""
    q = (query or "").strip()
    if not q:
        return False
    if any(p in q for p in _DANGLING_PRONOUNS):
        return True
    return q.startswith(_DANGLING_LEADS) and len(normalize(q)) <= 10


def is_out_of_scope(query: str) -> tuple[bool, str]:
    """判断问题是否明确超出民法典范围。返回 (是否域外, 命中信号)。"""
    scope = detect_scope(query)
    return scope.out, scope.signal


def _has_substantive_claim(md: str) -> bool:
    if any(w in md for w in _NO_ANSWER):
        return False
    return any(w in md for w in _SUBSTANTIVE)


_QUOTE_CONTEXT = 24


@lru_cache(maxsize=64)
def _allowed_texts(allowed: tuple[int, ...]) -> tuple[str, ...]:
    """已检索条文的归一化全文（用于识别"正文里的原文引用"）。"""
    return tuple(normalize(corpus.article_text(no) or "") for no in allowed)


def _inside_allowed_quote(answer_md: str, start: int, end: int, allowed: set[int]) -> bool:
    """判断某处条号是否落在"已检索条文的原文引用"内。

    已检索条文的正文里常带交叉引用（第358条正文写『依据本法第二百四十三条的
    规定…』）。模型原样引用该条时，这个条号属于被引条文自身内容，不算"引用了
    未检索条号"。判定方式：取条号右侧 8 个归一化字符（不足则左侧 8 字），若它
    出现在任一已检索条文的正文里，则视为原文引用。
    """
    if not allowed:
        return False
    # 探针至少 6 个归一化字，否则"可以/应当"这类通用短语会造成假阳性。
    tail = normalize(answer_md[end : end + _QUOTE_CONTEXT])[:12]
    head = normalize(answer_md[max(0, start - _QUOTE_CONTEXT) : start])[-12:]
    probes = [p for p in (tail, head) if len(p) >= 6]
    if not probes:
        return False
    for text in _allowed_texts(tuple(sorted(allowed))):
        if any(probe in text for probe in probes):
            return True
    return False


def mentioned_article_nos(answer_md: str, allowed: set[int]) -> list[int]:
    """回答里"模型自己写出"的条号（去重保序）。

    排除落在**已检索条文原文引用**里的条号（法典正文常含交叉引用，如第497条
    正文里写"本法第五百零六条"）。Grounding 的 G-04 与评测侧的"幻觉条号"统计
    共用本函数，避免两边口径漂移。
    """
    out: list[int] = []
    for no, start, end in iter_article_mentions(answer_md or ""):
        if _inside_allowed_quote(answer_md, start, end, allowed):
            continue
        if no not in out:
            out.append(no)
    return out


def _article_whitelist_ok(no: int, allowed: set[int]) -> bool:
    return no in allowed and corpus.in_range(no)


_PROBE_MIN = 8
_PROBE_MAX = 32


@lru_cache(maxsize=1)
def _verbatim_probes() -> tuple[tuple[int, tuple[str, ...]], ...]:
    """为每条条文生成自适应原文探针（QD-24）。

    窗口 = ``min(条长, 32)``：短条（如第4条 18 字）用整条原文，长条在首段/
    1/4/1/2 处滑窗。这样 74 条 <24 字的短条不再漏检。
    """
    probes: list[tuple[int, tuple[str, ...]]] = []
    for no, art in corpus.load_articles().items():
        text = normalize(art["text"])
        length = len(text)
        if length < _PROBE_MIN:
            continue
        window = min(length, _PROBE_MAX)
        if length <= _PROBE_MAX:
            windows = [text]
        else:
            starts = {0, length // 4, length // 2, max(0, length - window)}
            windows = [text[s : s + window] for s in sorted(starts)]
        probes.append((no, tuple(windows)))
    return tuple(probes)


def _find_unallowed_verbatim(answer_md: str, allowed: set[int]) -> int | None:
    """检测正文是否原样透出「未检索条文」的连续原文（QD-11 / QD-24）。"""
    body = normalize(answer_md)
    if len(body) < _PROBE_MIN:
        return None
    allowed_text = "".join(
        normalize(corpus.article_text(n) or "") for n in allowed if corpus.in_range(n)
    )
    for no, windows in _verbatim_probes():
        if no in allowed:
            continue
        for w in windows:
            if w in body and w not in allowed_text:
                return no
    return None


def build_refusal(reason: str, related: list[dict] | None = None, hint: str = "") -> str:
    """结构化拒答模板：原因 + 可覆盖部分 + 免责声明。"""
    lines = [f"**无法依据民法典条文回答该问题。**\n\n原因：{reason}"]
    if related:
        lines.append("\n\n**可能相关的条文（供人工判断，未作为结论依据）：**")
        for r in related[:5]:
            label = r.get("article_label") or f"第{r.get('article_no')}条"
            ctx = r.get("context_header", "")
            lines.append(f"\n- {label}（{ctx}）")
    if hint:
        lines.append(f"\n\n{hint}")
    lines.append("\n\n你可以尝试更具体地描述民事纠纷事实（如合同、租赁、婚姻、继承、侵权等）。")
    # G-03：拒答同样必须携带免责声明（含效力未核验）
    lines.append(disclaimer_text())
    return "".join(lines)


def validate(
    answer_md: str,
    citations: list[dict],
    allowed_article_nos: set[int],
    retrieved_any: bool,
    top_score: float,
    *,
    query: str | None = None,
    refuse_threshold: float | None = None,
    direct_hit: bool = False,
    coverage: float | None = None,
    min_coverage: float | None = None,
    tool_error: dict | None = None,
    no_hit: bool = False,
    weak: bool = False,
    confidence: str | None = None,
    mixed_note: str = "",
    declared_ids: list[int] | None = None,
) -> Verdict:
    """确定性校验。返回 Verdict（pass_/violations/final_md/refused）。

    参数约定（ADR-08 双分数分离）：
    - ``top_score``：本轮 **BM25 检索**的最高分（条号直达/取全文不计入，恒为 0）。
    - ``direct_hit``：本轮证据是否来自条号直达（用户直接问「第X条」）——按命中处理，
      不参与阈值判定。
    - ``coverage``：top-1 条文的查询词覆盖率（0–1）；**仅用于重排**，不再单独拒答。
    - ``no_hit``：检索层按"相对+绝对"双条件判定的无命中（ADR-10）。
    - ``weak``：有弱证据，应走低置信作答而非硬拒答。
    - ``mixed_note``：混合域（程序+实体）的显式切分声明。
    - ``tool_error``：检索工具返回的错误（如 INDEX_MISSING / NOT_IMPLEMENTED），
      无证据时据此给出可读拒答（QD-12）。
    - ``declared_ids``：模型在围栏块里**自己声明**的引用条号集合（ADR-13）。仅作
      **附加证据通道**：出现白名单外条号 → 追加一条 G-04（与正文正则同条号去重）；
      全部合法时不影响任何既有判定（G-01 原文子串 / G-02 三态 / 所有阈值均不变）。
      ``None``（模型未输出围栏块）→ 彻底回落到改动前的正则口径。
    """
    violations: list[dict] = []
    answer_md = answer_md or ""
    citations = citations or []
    allowed = set(int(x) for x in (allowed_article_nos or set()))

    # ---------- G-02 拒答触发 ----------
    scope = detect_scope(query) if query is not None else ScopeResult(False)
    threshold = 0.0 if refuse_threshold is None else refuse_threshold
    _floor = 0.0 if min_coverage is None else min_coverage  # 仅保留兼容，不再拒答

    if scope.out:
        return Verdict(
            pass_=False,
            violations=[{"gate": "G-02", "detail": f"域外信号: {scope.signal}（{','.join(scope.domains)}）"}],
            final_md=build_refusal(scope.reason),
            refused=True,
        )
    if not retrieved_any:
        if tool_error and tool_error.get("message"):
            if tool_error.get("code") == "OUT_OF_RANGE":
                # 不把用户输入的条号原样回显（防注入/回显敏感数字）；范围本身已足够可操作
                reason = "条号超出范围(1-1260)：民法典共 1260 条，未检索到该条。"
            else:
                reason = (
                    f"检索工具返回错误（{tool_error.get('code', 'ERROR')}）："
                    f"{tool_error['message']}"
                )
        else:
            reason = "未在民法典中检索到相关条文。"
        return Verdict(
            pass_=False,
            violations=[{"gate": "G-02", "detail": "无检索结果"}],
            final_md=build_refusal(reason),
            refused=True,
        )
    # ---------- G-02 相对相关性门禁（ADR-10）----------
    if no_hit:
        related = [
            {"article_no": c.get("article_no"), "article_label": c.get("article_label"),
             "context_header": c.get("context_header", "")}
            for c in citations
        ]
        return Verdict(
            pass_=False,
            violations=[{"gate": "G-02", "detail": "相对相关性低于下限（no_hit）"}],
            final_md=build_refusal(
                "未找到足够相关的条文（检索候选为空或相关度低于语料校准下限）。",
                related=related,
            ),
            refused=True,
        )
    if not direct_hit and threshold > 0 and top_score < threshold and not weak:
        # 保留旧的绝对阈值语义，供 QD-02 故障演练/回归；生产默认 threshold=0。
        return Verdict(
            pass_=False,
            violations=[{"gate": "G-02",
                         "detail": f"最高相关度 {top_score:.3f} < 阈值 {threshold}"}],
            final_md=build_refusal(
                f"检索到的条文相关度过低（最高 {top_score:.2f} < 阈值 {threshold:.2f}）。"
            ),
            refused=True,
        )

    # ---------- G-04 条号白名单 ----------
    _ = mentioned_article_nos  # 见下方同口径函数（评测侧共用）
    # 只扫描"非引文"部分：已检索条文的原文里常含交叉引用（如第358条正文写
    # 『依据本法第二百四十三条的规定…』）。原样引用已检索条文时，这类条号属于
    # 被引条文的自身内容，不构成"引用未检索条号"（Round-3 修复）。
    flagged_mention: set[int] = set()
    for no in mentioned_article_nos(answer_md, allowed):
        if not _article_whitelist_ok(no, allowed):
            flagged_mention.add(no)
            violations.append(
                {"gate": "G-04", "detail": f"回答引用了未检索/越界条号: 第{no}条"}
            )

    # ---------- G-04 模型自声明引用（ADR-13）----------
    # 本项**唯一**新增的失败路径：只收模型自己在 cited_ids 里声明的条号，
    # 与上面正则已标记的条号去重（同一条号不重复计数）。
    for no in declared_ids or []:
        if not isinstance(no, int) or isinstance(no, bool):
            continue
        if _article_whitelist_ok(no, allowed) or no in flagged_mention:
            continue
        flagged_mention.add(no)
        detail = f"模型自声明引用未检索条号: 第{no}条"
        if not corpus.in_range(no):
            detail += "（越界：民法典共 1260 条）"
        violations.append({"gate": "G-04", "detail": detail})

    # ---------- G-04 原文归属（QD-11）----------
    leaked_no = _find_unallowed_verbatim(answer_md, allowed)
    if leaked_no is not None:
        violations.append(
            {"gate": "G-04", "detail": f"正文透出未检索条文原文: 第{leaked_no}条（无条号也算违规）"}
        )

    # ---------- G-01 引用落地 ----------
    valid_citations: list[dict] = []
    for c in citations:
        no = c.get("article_no")
        snippet = c.get("snippet", "")
        text = corpus.article_text(no) if isinstance(no, int) else None
        if text is None:
            violations.append({"gate": "G-01", "detail": f"引用条号无原文: {no}"})
            continue
        if len(snippet) < 10:
            violations.append({"gate": "G-01", "detail": f"第{no}条 snippet < 10 字，丢弃"})
            continue
        if normalize(snippet) not in normalize(text):
            violations.append({"gate": "G-01", "detail": f"第{no}条 snippet 非原文子串，丢弃"})
            continue
        if isinstance(no, int) and no not in allowed:
            violations.append({"gate": "G-04", "detail": f"引用条号第{no}条不在白名单"})
            continue
        valid_citations.append(c)

    # 引用被清空但正文有实质结论 → 转拒答（AC-5.4 / AC-5.3）
    if not valid_citations and _has_substantive_claim(answer_md):
        violations.append(
            {"gate": "G-01", "detail": "无有效引用但含实质结论"}
        )

    # ---------- 汇总 ----------
    blocking = [v for v in violations if v["gate"] in ("G-01", "G-04")]
    if blocking:
        related = [
            {"article_no": c.get("article_no"), "article_label": c.get("article_label"),
             "context_header": c.get("context_header", "")}
            for c in citations
        ]
        # 可恢复：先允许上层一次重写（AC-5.2）；若重写仍失败，agent 将拒绝。
        # final_md 为安全拒答模板，即便未被重写也不会透出违规文本。
        return Verdict(
            pass_=False,
            violations=violations,
            final_md=build_refusal(
                "生成内容未通过引用/条号校验（可能引用了不存在或未检索的条文）。",
                related=related,
            ),
            refused=False,
        )

    # 通过：正文 + 混合域声明 + 免责声明
    final_md = answer_md.rstrip() + mixed_note + disclaimer_text()
    conf = confidence or ("low" if weak else "high")
    return Verdict(pass_=True, violations=[], final_md=final_md, refused=False, confidence=conf)


def rebuild_instruction(violations: list[dict]) -> str:
    """生成给 LLM 的重写提示（一次）。"""
    details = "；".join(v["detail"] for v in violations)
    return (
        "你上一次的回答未通过校验，问题如下：" + details + "。"
        "请仅依据本轮工具返回的条文作答，必须引用 article_label，"
        "不得出现任何未在工具结果中的条号；若无依据请明确说明并拒答。"
    )
