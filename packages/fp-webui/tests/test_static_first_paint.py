"""首屏交付契约：渲染库一律本地自托管，且没有任何东西阻塞 DOMContentLoaded。

由来（2026-12-27 实测事故，全量 pytest >18min 且 e2e 几乎全红）：
index.html 里四条 `<script defer src="https://cdn.jsdelivr.net/...">` 会**阻塞
DOMContentLoaded**，而前端是 `type=module`（天然 defer）——module 要等 DCL 才执行。
于是境外 CDN 一慢，整个前端卡在登录遮罩后面：mermaid 3.5MB 那次实测 DCL 58.6s，
e2e 的 `page.goto(..., wait_until="domcontentloaded")` 15s 上限逐个超时，
看起来像"服务器挂了"/"我的改动把页面搞坏了"，排查成本极高。

同一坑此前已在字体上踩过一次（e2e 靠 `--host-resolver-rules` 把 fonts.googleapis.com
钉到不可达地址才跑得动）——那是**测试侧**兜底，真实用户没有。故本文件把契约钉在
**产品侧**：

1. 不得有外链 `<script>`（渲染库全部 `/static/vendor/`，见 vendor/README.md）；
2. 外链样式表只允许**非阻塞**装载（`media="print"` + `onload` 切回 `all`）；
3. 引用的 vendor 文件必须真实存在且完整（截断的下载产物不算）；
4. mermaid 必须**懒加载**：它 2.7MB 且只在有图时才需要，不得回到 index.html 的
   静态 script 标签里。

这些断言不需要浏览器，纯解析 index.html + 查磁盘，毫秒级。
"""

from __future__ import annotations

import os
import re

from fp_webui import main

_SCRIPT_RE = re.compile(r"<script\b[^>]*>", re.I)
_LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
_SRC_RE = re.compile(r"""src\s*=\s*["']([^"']+)["']""", re.I)
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)


def _index_html() -> str:
    with open(os.path.join(main._static_dir, "index.html"), encoding="utf-8") as f:
        return f.read()


def _vendor_files() -> list[str]:
    """index.html + 前端 js 里引用到的 /static/vendor/ 相对路径（去重保序）。"""
    root = main._static_dir
    texts = [_index_html()]
    for dirpath, _dirs, files in os.walk(os.path.join(root, "js")):
        for fn in files:
            if fn.endswith(".js"):
                with open(os.path.join(dirpath, fn), encoding="utf-8") as f:
                    texts.append(f.read())
    found: list[str] = []
    for text in texts:
        for rel in re.findall(r"/static/vendor/([A-Za-z0-9_./-]+)", text):
            if rel not in found:
                found.append(rel)
    return found


def test_no_external_script_blocks_dcl():
    """外链 script 一律禁止：defer 会挡 DCL，async 也会让 module 依赖的全局量缺席。"""
    offenders = [
        src
        for tag in _SCRIPT_RE.findall(_index_html())
        if (m := _SRC_RE.search(tag)) and (src := m.group(1)).startswith(("http://", "https://", "//"))
    ]
    assert not offenders, f"index.html 仍有外链 script（会阻塞/竞争 DCL）：{offenders}；请自托管到 static/vendor/"


def test_external_stylesheets_are_non_blocking():
    """外链样式表（字体）只允许 media=print + onload 切回 all 的非阻塞装载法。"""
    bad = []
    for tag in _LINK_RE.findall(_index_html()):
        if "stylesheet" not in tag.lower():
            continue
        m = _HREF_RE.search(tag)
        if not m or not m.group(1).startswith(("http://", "https://", "//")):
            continue
        low = tag.lower()
        if 'media="print"' not in low or "onload" not in low:
            bad.append(m.group(1))
    assert not bad, f"外链样式表阻塞首屏（缺 media=print + onload）：{bad}"


def test_referenced_vendor_files_exist_and_are_complete():
    """引用到的 vendor 文件必须在磁盘上、非空、且不是半截下载产物。"""
    rels = _vendor_files()
    assert rels, "没解析到任何 /static/vendor/ 引用——渲染库又挂回 CDN 了？"
    for rel in rels:
        path = os.path.join(main._static_dir, "vendor", rel)
        assert os.path.isfile(path), f"引用了不存在的 vendor 文件：{rel}"
        assert os.path.getsize(path) > 1024, f"vendor 文件过小，疑似截断：{rel}"
    # mermaid 的 UMD 尾巴：文件末尾必须真的把库挂上全局，截断的下载产物没有这一行
    mermaid = os.path.join(main._static_dir, "vendor", "mermaid.min.js")
    with open(mermaid, encoding="utf-8") as f:
        tail = f.read()[-400:]
    assert 'globalThis["mermaid"]' in tail, "mermaid.min.js 不完整（UMD 尾巴缺失），多半是下载被截断"


def test_vendored_libs_ship_their_licenses():
    """再分发第三方发行版必须随附许可证原文（MIT 项目分发 MPL/Apache 双许可的 DOMPurify 尤其）。

    判据是「每个 vendor 顶层 js/css 都有对应 licenses/<pkg>-LICENSE*」，
    而不是「licenses 目录非空」——后者加一个库忘了带许可证时照样绿。
    """
    vendor = os.path.join(main._static_dir, "vendor")
    # 文件名 → 上游包名（katex 的 css/字体/auto-render 同属 katex 一个包）
    owner = {
        "marked.min.js": "marked",
        "purify.min.js": "dompurify",
        "katex.min.js": "katex",
        "katex.min.css": "katex",
        "auto-render.min.js": "katex",
        "mermaid.min.js": "mermaid",
    }
    files = [f for f in os.listdir(vendor) if f.endswith((".js", ".css"))]
    assert files, "vendor 目录里没有 js/css——自托管被撤了？"
    for fn in files:
        pkg = owner.get(fn)
        assert pkg, f"新增 vendor 文件 {fn} 未登记上游包名（ licenses 归属不明）"
        hits = [p for p in os.listdir(os.path.join(vendor, "licenses")) if p.startswith(pkg + "-LICENSE")]
        assert hits, f"{fn}（{pkg}）缺许可证原文：vendor/licenses/{pkg}-LICENSE*"
        for h in hits:
            size = os.path.getsize(os.path.join(vendor, "licenses", h))
            assert size > 500, f"{h} 过小（{size}B），疑似占位/截断"


def test_mermaid_is_lazy_not_a_static_tag():
    """mermaid 2.7MB 且只在有图时需要：不得出现在 index.html 的 script 标签里。"""
    html = _index_html()
    assert "mermaid.min.js" not in html, "mermaid 又回到 index.html 静态标签了——它会阻塞 DCL（见文件头事故）"
    with open(os.path.join(main._static_dir, "js", "components", "mermaid.js"), encoding="utf-8") as f:
        js = f.read()
    assert "/static/vendor/mermaid.min.js" in js, "mermaid.js 必须按需注入本地 vendor 脚本"
    assert "createElement('script')" in js or 'createElement("script")' in js, "mermaid.js 必须懒加载而非依赖全局"
