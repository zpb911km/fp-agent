# static/vendor —— 自托管的前端渲染库

这些文件**不是**我们写的代码，是第三方发行版的原样拷贝。放在这里只有一个理由：
**首屏不能依赖境外 CDN**。

## 为什么必须自托管（2026-12-27 实测事故）

`index.html` 里的 `<script defer src="https://cdn.jsdelivr.net/...">` 会**阻塞
DOMContentLoaded**；而前端是 `type=module`（天然 defer），module 要等 DCL 才执行。
于是 CDN 一慢，整个前端就卡在登录遮罩后面——不是"图渲染慢"，是**页面根本起不来**。

当天实测：

| 取法 | 结果 |
| --- | --- |
| jsdelivr 拉 `mermaid.min.js` | 150s 只下到 188KB（≈1.2KB/s），`curl --max-time 120` 直接超时 |
| npmmirror 拉同一个文件 | 2.75MB / **0.79s** |
| 挂 CDN 时的 e2e | `page.goto` 15s 上限逐个超时，20 个用例 ~16s/个全 ERROR，全量套件 >18min |
| 自托管后的 e2e | 94 passed / 9 skipped，**192s** |

同一个坑更早在网页字体上踩过一次：e2e 一直靠 `--host-resolver-rules` 把
`fonts.googleapis.com` 钉到不可达地址才跑得动——那是**测试侧**兜底，真实用户没有。
所以这次把契约钉在产品侧，并加了不需要浏览器的回归护栏
（`tests/test_static_first_paint.py`）。

## 清单与版本

| 文件 | 上游 | 版本 |
| --- | --- | --- |
| `marked.min.js` | npm `marked` | 15.0.6 |
| `purify.min.js` | npm `dompurify` `dist/purify.min.js` | 3.2.4 |
| `katex.min.js` / `katex.min.css` | npm `katex` `dist/` | 0.16.21 |
| `auto-render.min.js` | npm `katex` `dist/contrib/auto-render.min.js` | 0.16.21 |
| `fonts/*.woff2` | npm `katex` `dist/fonts/`（`katex.min.css` 里相对引用 `fonts/`） | 0.16.21 |
| `mermaid.min.js` | npm `mermaid` `dist/mermaid.min.js`（UMD，末尾挂 `globalThis["mermaid"]`） | 11.12.1 |

体积合计约 3.4MB，其中 mermaid 独占 2.7MB —— 所以它是**按需懒加载**的：
`js/components/mermaid.js` 只在页面真的出现 `.mermaid` 节点时才注入 `<script>`，
普通对话一次都不下载；取不到就静默降级为代码块。其余四个是首屏功能依赖，随
`index.html` 一起 `defer` 加载（本地毫秒级）。

## 许可证（再分发义务）

`licenses/` 存四份上游许可证原文，随 wheel 一起分发：

| 包 | 许可 | 文件 |
| --- | --- | --- |
| marked | MIT | `licenses/marked-LICENSE.md` |
| DOMPurify | **MPL-2.0 OR Apache-2.0**（双许可，全文 27KB） | `licenses/dompurify-LICENSE` |
| KaTeX | MIT | `licenses/katex-LICENSE` |
| mermaid | MIT | `licenses/mermaid-LICENSE` |

新增库必须一并带上许可证：`tests/test_static_first_paint.py::test_vendored_libs_ship_their_licenses`
按「文件 → 上游包」映射逐个查，缺一个就红（不是查目录非空）。

## 怎么更新

```bash
V=15.0.6   # 以 marked 为例
curl -sL -o marked.min.js \
  https://registry.npmmirror.com/marked/$V/files/marked.min.js
```

npmmirror 在本机可达且快；jsdelivr 理论上同源但实测限速到不可用。换源后**核对版本串**
（`grep -o 'marked v[0-9.]*' marked.min.js`），别把半截下载产物留在这里——
`test_static_first_paint.py` 会查文件大小与 mermaid 的 UMD 尾巴，但那只挡得住明显截断。

## ⚠️ 新增文件必须 `git add`

`packages/fp-webui/pyproject.toml` 的 `package-data = ["static/*"]` 配合
setuptools_scm 的 git 文件查找器工作：**未被 git 跟踪的文件不会进 wheel**。
实测未 `git add` 时构建出的 wheel 里 `static/vendor/` 整个目录缺席（安装后前端 404），
`git add` 后 26 个文件齐全。加完记得实际构建一次确认：

```bash
cd packages/fp-webui && rm -rf build && python -m pip wheel . -w /tmp/whl --no-deps
python -c "import zipfile,glob;print([n for n in zipfile.ZipFile(glob.glob('/tmp/whl/*.whl')[0]).namelist() if 'vendor' in n])"
```

（`rm -rf build` 不能省：setuptools 会把 `build/lib` 里的**陈旧**文件一并打进 wheel。
实测旧构建目录让 wheel 里同时躺着分目录重构前的 `app.js`/`base.css` 和重构后的 `js/`。）