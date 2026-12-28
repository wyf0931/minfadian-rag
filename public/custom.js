/* public/custom.js — 外壳补丁（UI_SPEC_UX_FIX.md §2.0 基础设施）
 *
 * 由 .chainlit/config.toml 的 custom_js 加载（defer）。职责只有三件：
 *   1. i18n / a11y：<html lang="zh-CN">、图标按钮 aria-label、主题按钮 sr-only 文本改中文；
 *   2. 首屏：标题 + 一行说明 + 演示模式细横幅（Chainlit 2.12 欢迎屏无标题槽位，
 *      且发消息会让 #welcome-screen 连同 Starter 一起卸载 → 只能注入）；
 *   3. 打标（tagging）：给状态条 / 可信度行 / 引用卡 / Action 行挂 data-* 属性，
 *      并给引用卡挂 click / Enter / Space 展开与复制按钮。视觉一律由 CSS 按 data-* 决定，
 *      JS 失效时退化为「静态卡片」，仍可阅读。
 *
 * 运行态标记来源（data-ux-mock / data-ux-debug 由 app/ui.py 写到 <script> 标签上，
 * 见 scripts/qa_ui_css_guard.py 的口径说明）：不读凭据、不写 cookie、不发请求。
 * 幂等：可重复执行；晚挂载的节点由 MutationObserver 补打标。
 */
(function () {
  "use strict";

  var LANG = "zh-CN";
  var HEAD_TITLE = "民法典条文咨询助手";
  var HEAD_TAGLINE = "基于《民法典》1260 条原文作答，不构成法律意见；条文效力未核验。";
  var MOCK_BANNER = "演示模式 · 未接入生成模型，回答为条文摘要模板";
  var TRUST_PREFIX = "可信度：";

  /* 状态条标题 → data-status（与 app/present.py STATUS_TEXTS 一一对应） */
  var STATUS_BY_TITLE = {
    "生成失败": "error",
    "演示模式": "mock",
    "未找到直接依据": "low"
  };
  /* 可信度文案 → data-tier（与 app/present.py TRUST_TIERS 一一对应） */
  var TIER_BY_TEXT = [
    ["证据充分", "high"],
    ["可能有相关条文", "weak"],
    ["没有找到依据", "no_hit"]
  ];

  var LABELS = {
    "new-chat-button": "新建对话",
    "theme-toggle": "切换主题（浅色 / 深色 / 跟随系统）",
    "chat-submit": "发送",
    "upload-button": "上传附件（本产品未启用）",
    "readme-button": "说明",
    "api-keys-button": "API 配置",
    "chat-profiles": "对话配置",
    "chat-input": "描述你的情况",
    "chat-settings-header-button": "设置"
  };

  var me = document.currentScript;
  var MOCK = !!(me && me.dataset && me.dataset.uxMock === "1");
  var DEBUG_BRIDGE = !!(me && me.dataset && me.dataset.uxDebug === "1");

  /* ------------------------------------------------------------------ */
  /* 1) 语言与运行态标记                                                */
  /* ------------------------------------------------------------------ */
  function setLang() {
    var html = document.documentElement;
    if (html && html.getAttribute("lang") !== LANG) {
      html.setAttribute("lang", LANG);
    }
  }

  function debugFromQuery() {
    try {
      var params = new URLSearchParams(window.location.search || "");
      if (params.get("debug") === "1") {
        window.localStorage.setItem("ux_debug", "1");
        return true;
      }
      if (params.get("debug") === "0") {
        window.localStorage.removeItem("ux_debug");
        return false;
      }
    } catch (_err) {
      /* 隐私模式 / 沙箱：忽略 */
    }
    try {
      return window.localStorage.getItem("ux_debug") === "1";
    } catch (_err) {
      return false;
    }
  }

  function markDebug() {
    if (DEBUG_BRIDGE || debugFromQuery()) {
      document.documentElement.dataset.debug = "1";
    }
  }

  /* ------------------------------------------------------------------ */
  /* 2) 首屏：演示模式细横幅 + 标题 + 一行说明                          */
  /* ------------------------------------------------------------------ */
  function patchWelcomeHead() {
    var screen = document.getElementById("welcome-screen");
    if (!screen) return;

    var logo = screen.querySelector("img.logo");
    if (logo) logo.style.display = "none";

    if (MOCK && !document.getElementById("ux-mock-banner")) {
      var banner = document.createElement("div");
      banner.id = "ux-mock-banner";
      banner.setAttribute("role", "note");
      banner.textContent = MOCK_BANNER;
      screen.insertBefore(banner, screen.firstChild);
    }

    if (!document.getElementById("ux-welcome-head")) {
      var head = document.createElement("h1");
      head.id = "ux-welcome-head";
      head.textContent = HEAD_TITLE;
      var line = document.createElement("p");
      line.id = "ux-welcome-line";
      line.textContent = HEAD_TAGLINE;
      screen.insertBefore(line, screen.firstChild);
      screen.insertBefore(head, line);
    }
  }

  /* ------------------------------------------------------------------ */
  /* 3) 图标按钮 aria-label + 主题按钮 sr-only 中文                     */
  /* ------------------------------------------------------------------ */
  function patchLabels() {
    Object.keys(LABELS).forEach(function (id) {
      var el = document.getElementById(id);
      if (!el) return;
      if (!el.getAttribute("aria-label")) {
        el.setAttribute("aria-label", LABELS[id]);
      }
      if (el.tagName === "BUTTON" && !el.getAttribute("title")) {
        el.setAttribute("title", LABELS[id]);
      }
    });

    var toggle = document.getElementById("theme-toggle");
    if (toggle) {
      var hidden = toggle.querySelector(".sr-only");
      if (hidden && /toggle\s*theme/i.test(hidden.textContent || "")) {
        hidden.textContent = "切换主题";
      }
    }
  }

  /* 诊断模式专用字段：密钥输入不做明文展示。 */
  function maskApiKey() {
    var input = document.getElementById("api-key");
    if (!input) input = document.getElementById("api_key");
    if (input && input.tagName === "INPUT" && input.type !== "password") {
      input.type = "password";
      input.setAttribute("autocomplete", "off");
      input.setAttribute("autocapitalize", "off");
      input.setAttribute("spellcheck", "false");
    }
  }

  /* ------------------------------------------------------------------ */
  /* 4) 打标：状态条 / 可信度 / 卡片 / Action                           */
  /* ------------------------------------------------------------------ */
  function tagStatusBars() {
    document
      .querySelectorAll(".ai-message .prose:not(.inline-text) blockquote")
      .forEach(function (bq) {
        if (bq.dataset.status) return;
        /* 2.12 把 **粗体** 渲染成 <span class="font-bold">（不是 <strong>，实测 EVIDENCE ②） */
        var strong = bq.querySelector("strong, .font-bold");
        var title = strong ? (strong.textContent || "").trim() : "";
        var key = STATUS_BY_TITLE[title];
        if (key) bq.dataset.status = key;
      });
  }

  function tierOf(text) {
    for (var i = 0; i < TIER_BY_TEXT.length; i += 1) {
      if (text.indexOf(TIER_BY_TEXT[i][0]) >= 0) return TIER_BY_TEXT[i][1];
    }
    return "";
  }

  /* 把「可信度：● 证据充分」的圆点包成 span（文字内容不变），色点才可单独上色。 */
  function decorateTier(el) {
    var raw = (el.textContent || "").trim();
    var body = raw.slice(TRUST_PREFIX.length).trim();
    var dot = body.charAt(0);
    if (dot !== "●" && dot !== "○") return;
    var rest = body.slice(1).trim();
    var span = document.createElement("span");
    span.className = "ux-dot";
    span.textContent = dot;
    el.textContent = TRUST_PREFIX;
    el.appendChild(span);
    el.appendChild(document.createTextNode(" " + rest));
  }

  function tagTrustTiers() {
    document
      .querySelectorAll(".ai-message .prose:not(.inline-text) *")
      .forEach(function (el) {
        if (el.dataset.tier) return;
        if (el.children.length) return;
        var text = (el.textContent || "").trim();
        if (text.indexOf(TRUST_PREFIX) !== 0) return;
        var tier = tierOf(text);
        if (!tier) return;
        el.dataset.tier = tier;
        decorateTier(el);
      });
  }

  function articleNo(label) {
    var m = (label || "").match(/第[一二三四五六七八九十百千零〇0-9]+条/);
    return m ? m[0] : "";
  }

  function setExpanded(card, open) {
    card.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      card.dataset.open = "1";
    } else {
      delete card.dataset.open;
    }
    var copy = card.querySelector(".ux-copy");
    if (copy) copy.setAttribute("tabindex", open ? "0" : "-1");
    var kind = card.dataset.cite;
    var label = articleNo(card.dataset.article || "");
    if (kind === "source") {
      card.setAttribute(
        "aria-label",
        (open ? "收起依据：" : "展开依据：") + label
      );
    } else if (kind === "related") {
      card.setAttribute(
        "aria-label",
        (open ? "收起可能相关的条文：" : "展开可能相关的条文：") + label
      );
    } else {
      card.setAttribute("aria-label", open ? "收起诊断信息" : "展开诊断信息");
    }
  }

  function bindCopy(card, body) {
    if (card.querySelector(".ux-copy")) return;
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "ux-copy";
    btn.textContent = "复制";
    btn.setAttribute("aria-label", "复制条文");
    btn.setAttribute("tabindex", "-1");
    btn.addEventListener("click", function (event) {
      event.stopPropagation();
      var article = body.querySelector(".inline-text") || body;
      var text = (article.textContent || "").trim();
      var done = function () {
        btn.textContent = "已复制";
        btn.dataset.done = "1";
        window.setTimeout(function () {
          btn.textContent = "复制";
          delete btn.dataset.done;
        }, 1500);
      };
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(done, function () {
            /* 无剪贴板权限：保持原文案，不做假成功 */
          });
          return;
        }
      } catch (_err) {
        /* 降级到 execCommand */
      }
      try {
        var area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "readonly");
        area.style.position = "fixed";
        area.style.opacity = "0";
        document.body.appendChild(area);
        area.select();
        document.execCommand("copy");
        document.body.removeChild(area);
        done();
      } catch (_err) {
        /* 无法复制时保持原文案 */
      }
    });
    body.appendChild(btn);
  }

  function bindCard(card, title) {
    card.dataset.article = title;
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");
    setExpanded(card, false);

    card.addEventListener("click", function (event) {
      if (event.target && event.target.closest && event.target.closest(".ux-copy")) return;
      setExpanded(card, card.getAttribute("aria-expanded") !== "true");
    });
    card.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
        event.preventDefault();
        setExpanded(card, card.getAttribute("aria-expanded") !== "true");
      }
    });
  }

  function tagCards() {
    document.querySelectorAll(".inline-text").forEach(function (body) {
      var card = body.closest("div.bg-card");
      if (!card) return;
      if (card.dataset.cite) return;
      var titleEl = card.querySelector(".text-2xl, [class*='text-2xl']");
      var title = titleEl ? (titleEl.textContent || "").trim() : "";
      var kind = "source";
      if (title.indexOf("可能相关") === 0) {
        kind = "related";
      } else if (title.indexOf("诊断") >= 0) {
        kind = "debug";
        document.documentElement.dataset.debug = "1";
      }
      card.dataset.cite = kind;
      // 卡片组容器由 JS 打标（2.12 里 .message-content 也是 flex-col gap-2，直接按 class 选会误伤正文列）
      if (card.parentElement) card.parentElement.dataset.uxGroup = "1";

      var bodyBox = card.querySelector("div.p-6.pt-0") || body.parentElement;
      bindCard(card, title);
      if (kind === "source") bindCopy(card, bodyBox);
    });
  }

  function tagActions() {
    document.querySelectorAll(".ai-message button").forEach(function (btn) {
      var text = (btn.textContent || "").trim();
      var name = "";
      if (text === "有帮助") name = "feedback_up";
      else if (text === "没帮助") name = "feedback_down";
      else if (text === "换个说法") name = "rephrase";
      else if (text.indexOf("追问：") === 0) name = "followup";
      if (!name) return;
      btn.dataset.uxAction = name;
      var row = btn.closest("div");
      if (row) row.dataset.uxActions = "1";
    });
  }

  /* 设置面板：⚙️ 二次点击关闭（A-36）。Chainlit 2.12 第一次点击只打开，不 toggle。 */
  var settingsBusy = false;
  function bindSettingsToggle() {
    var trigger = document.getElementById("chat-settings-header-button");
    if (!trigger || trigger.dataset.uxBound === "1") return;
    trigger.dataset.uxBound = "1";
    trigger.addEventListener(
      "click",
      function (event) {
        if (settingsBusy) return;
        var aside = document.querySelector("aside");
        if (!aside) return; /* 未打开：交给 Chainlit 打开 */
        var closer = findAsiderCloser(aside);
        if (!closer) return;
        event.preventDefault();
        event.stopPropagation();
        settingsBusy = true;
        closer.click();
        window.setTimeout(function () {
          settingsBusy = false;
        }, 300);
      },
      true
    );
  }

  function findAsiderCloser(aside) {
    var buttons = Array.prototype.slice.call(aside.querySelectorAll("button"));
    var i;
    for (i = 0; i < buttons.length; i += 1) {
      var aria = (buttons[i].getAttribute("aria-label") || "").toLowerCase();
      if (/close|back|返回|关闭/.test(aria)) return buttons[i];
    }
    for (i = 0; i < buttons.length; i += 1) {
      var text = (buttons[i].textContent || "").trim();
      if (text) continue;
      if (buttons[i].querySelector("svg")) return buttons[i];
    }
    return null;
  }

  function tagAll() {
    setLang();
    markDebug();
    patchWelcomeHead();
    patchLabels();
    maskApiKey();
    tagStatusBars();
    tagTrustTiers();
    tagCards();
    tagActions();
    bindSettingsToggle();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", tagAll, { once: true });
  } else {
    tagAll();
  }

  /* React 是客户端渲染：卡片 / Action / 设置面板都可能晚于脚本挂载。 */
  var pending = false;
  var observer = new MutationObserver(function () {
    if (pending) return;
    pending = true;
    window.requestAnimationFrame(function () {
      pending = false;
      tagAll();
    });
  });
  if (document.body) {
    observer.observe(document.body, { childList: true, subtree: true });
  }
})();
