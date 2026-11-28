"""前端 ES 模块「链接期」静态校验：每个 import 的具名符号，目标模块必须真的导出。

为什么需要这条测试：
  浏览器里 ES 模块是**链接期**报错的——`import { x } from './a.js'` 里 x 若不存在，
  报的不是运行期警告，而是 SyntaxError，**整个模块图不加载**：页面白屏/卡在
  「连接中…」，后端日志一行不吭。而 WebUI 的静态文件是**即时生效**的（改磁盘即
  生效，不需要重启进程），所以这类笔误能在一秒钟内把线上前端打死。
  2026 实测事故：把 state.js 的 setLiveMsgIndex 写成从 messages.js 导入。

覆盖：具名导入（含 `a as b`）/ `export * from` 桶转发 / 重导出 `export {a} from`。
不覆盖：动态 import()、短路求值、TS 类型（前端是 // @ts-nocheck 的纯 JS）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "fp_webui" / "static" / "js"

# import { a, b as c } from './x.js'
_RE_NAMED_IMPORT = re.compile(
    r"import\s*(?:[A-Za-z_$][\w$]*\s*,\s*)?\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]",
    re.S,
)
# import Default from './x.js'  /  import * as ns from './x.js'  —— 不做具名检查
_RE_OTHER_IMPORT = re.compile(r"import\s+(?:\*\s*as\s+[A-Za-z_$][\w$]*|[A-Za-z_$][\w$]*)\s*from\s*['\"]([^'\"]+)['\"]")
# export function f / export const f / export let f / export var f / export class C
_RE_EXPORT_DECL = re.compile(
    r"^export\s+(?:async\s+)?(?:function\*?|const|let|var|class)\s+([A-Za-z_$][\w$]*)",
    re.M,
)
# export { a, b as c }
_RE_EXPORT_LIST = re.compile(r"^export\s*\{([^}]*)\}\s*(?:from\s*['\"]([^'\"]+)['\"])?", re.M)
# export * from './x.js'
_RE_EXPORT_STAR = re.compile(r"^export\s*\*\s*from\s*['\"]([^'\"]+)['\"]", re.M)


def _resolve(base: Path, spec: str) -> Path | None:
    """把 import 的 specifier 解析成磁盘文件；非相对路径（裸模块）返回 None。"""
    if not spec.startswith("."):
        return None
    p = (base.parent / spec).resolve()
    return p if p.is_file() else None


_cache: dict[Path, tuple[set[str], list[Path], set[str]]] = {}


def _exports(path: Path, seen: frozenset[Path] = frozenset()) -> tuple[set[str], list[Path]]:
    """返回 (直接导出名集合, 再导出目标列表)。再导出（export *）单独返回，由调用方
    递归展开——展开时靠 seen 防环。"""
    if path in _cache:
        names, targets, _ = _cache[path]
        return names, targets
    src = path.read_text(encoding="utf-8")
    names = set(_RE_EXPORT_DECL.findall(src))
    targets: list[Path] = []
    for inner, frm in _RE_EXPORT_LIST.findall(src):
        items = []
        for part in inner.split(","):
            part = part.strip()
            if not part:
                continue
            items.append(part.split(" as ")[-1].strip())
        if frm:  # export {a} from './x.js' —— 转发
            p = _resolve(path, frm)
            if p is not None:
                targets.append(p)
            names.update(items)
        else:  # 本地重导出
            names.update(items)
    for spec in _RE_EXPORT_STAR.findall(src):
        p = _resolve(path, spec)
        if p is not None:
            targets.append(p)
    _cache[path] = (names, targets, set())
    return names, targets


def _all_exports(path: Path, seen: frozenset[Path] = frozenset()) -> set[str]:
    if path in seen:
        return set()
    seen = seen | {path}
    names, targets = _exports(path)
    out = set(names)
    for t in targets:
        out |= _all_exports(t, seen)
    return out


def _iter_js() -> list[Path]:
    return sorted(p for p in STATIC.rglob("*.js") if p.is_file())


@pytest.mark.parametrize("js", _iter_js(), ids=lambda p: p.name)
def test_named_imports_resolve(js: Path) -> None:
    """每个具名 import 都必须在目标模块的（递归展开后的）导出集合里。"""
    src = js.read_text(encoding="utf-8")
    problems: list[str] = []
    for inner, spec in _RE_NAMED_IMPORT.findall(src):
        target = _resolve(js, spec)
        if target is None:
            continue  # 裸模块（浏览器端不需要，忽略）
        available = _all_exports(target)
        for part in inner.split(","):
            part = part.strip()
            if not part:
                continue
            name = part.split(" as ")[0].strip()
            if name and name not in available:
                problems.append(f"{js.name} → {spec}: 没有导出 `{name}`")
    assert not problems, "ESM 链接期必失败（整页白屏，后端不报错）：\n  " + "\n  ".join(problems)


def test_no_star_export_cycle_bomb() -> None:
    """桶文件互相 `export *` 成环时，浏览器与我们的展开器都会静默丢符号——
    这里只要求展开器能在有环时收敛（不死循环），并给出至少一份可用导出表。"""
    barrel = STATIC / "ui.js"
    if barrel.is_file():
        _all_exports(barrel)  # 不抛异常即可
