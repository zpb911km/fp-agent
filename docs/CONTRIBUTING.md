# 贡献指南

感谢你考虑为 FP Agent 贡献代码！这份指南帮助你快速了解如何参与项目。

> **在开始之前，请先阅读 [项目原则](PRINCIPLES.md) —— 它告诉你这个项目是怎么被创造出来的。**
> 简而言之：代码由 FP 在与人类的对话中编写。如果你有想法，先对话，再改代码。

## 📋 目录

- [行为准则](#行为准则)
- [如何贡献](#如何贡献)
- [开发环境搭建](#开发环境搭建)
- [代码风格](#代码风格)
- [提交规范](#提交规范)
- [PR 流程](#pr-流程)
- [Issue 指南](#issue-指南)
- [测试](#测试)

## 行为准则

本项目采用 [贡献者契约](https://www.contributor-covenant.org/) 行为准则。参与者应：

- 使用友好包容的语言
- 尊重不同的观点和经验
- 优雅地接受建设性批评
- 以社区利益为重

## 如何贡献

### 报告 Bug

1. **先搜索** 是否已有相关 Issue
2. 使用 Bug 报告模板创建 Issue
3. 包含：
   - 清晰的标题和描述
   - 复现步骤（最小化示例）
   - 预期行为和实际行为
   - 环境信息（OS、Python 版本、依赖版本）
   - 日志或截图（如有）

### 提交新功能

1. 先开 Issue 讨论，避免做无用功
2. 说明功能动机和预期用法
3. 维护者确认后再开始编码

### 改进文档

文档永远有改进空间！修正错别字、补充示例、翻译都是很好的贡献。

## 开发环境搭建

```bash
# 1. 克隆仓库
git clone https://github.com/zpb911km/fp-agent.git
cd fp-agent

# 2. 创建虚拟环境（推荐）
python3 -m venv .venv
source .venv/bin/activate

# 3. 安装（五包 editable + 测试依赖；测试依赖只登记在 dev 文档，不进 pyproject）
for d in fp-core fp-terminal fp-webui fp-acp fp; do
  pip install -e "./packages/$d" --no-build-isolation
done
pip install pytest

# 4. 配置 LLM 连接（三项均必填，无内置默认值）
#    最简：直接运行 fp，缺配置时会进入交互式配置向导
#    或编辑 ~/.config/fp/config.json / export 环境变量，见 docs/guide/快速开始.md
export LLM_API_KEY=sk-...
export LLM_API_BASE_URL=https://api.deepseek.com/v1
export LLM_MODEL=deepseek-chat

# 5. 验证安装
fp --version
```

### ⚠️ 环境约定：pip 是唯一入口，不要在仓库根用 `uv run`

本仓是**多包源码树**（5 个可安装包），根 `pyproject.toml` 只登记构建后端和 ruff/pytest 配置——
**没有 `[project]`、没有 `requires-python`、没有依赖**。这给 `uv` 留下了一个安静的陷阱：

| 你以为 | 实际发生 |
|---|---|
| `uv run pytest` 只是换个前缀跑测试 | uv 按默认 `>=3.13` 新建一个**空** `.venv`，再把 `.venv/bin` 前置到 `PATH` |
| 往 `.venv` 里 `uv pip install` 补齐就能用 | 下次 `uv run` 的隐式 `uv sync`（精确模式）把它剪回空壳 |
| `uv run pyright` 也一样只是前缀 | pyright 按 `PATH` 上的 `python` 判定解析环境 → 空 venv → 61 个 Import 未解析，级联成**上千个 strict 假错** |

而 `.venv/` 与 `uv.lock`（52 字节空壳）都被 `.gitignore` 忽略，于是它成了一套**看不见的第二环境**。
2026-11-14 就发生过这样的事故：`pyright` 从 0 错跳到 1027 错，一度误判为“仓库积了大量类型债”，
实际是 `uv run` 造的野 venv 在 `PATH` 上被 pyright 当成了依赖来源。

因此本仓的约定是：

- **依赖只走 pip**（上方搭建步骤）。测试与门禁命令**一律不加 `uv run` 前缀**：
  `pytest`、`ruff check .`、`pyright`、`pre-commit run --files ...`。
- 想引入 uv 之前，先把根 `pyproject.toml` 补成真项目（`[project]` + `requires-python` +
  dev 依赖组 + `[tool.uv]` workspace 收编 5 个包），并在 `pyrightconfig.json` 里显式写
  `venvPath` / `venv` 固定解析环境。**没有这一步就不要用 uv**——半配置比不配置更糟。
- 排障口诀：门禁或 `pyright` 突然爆出成百上千个错误时，先 `which python` 看 `PATH` 首位有没有
  野生 venv，再裸跑一次 `pyright` 对照；**先怀疑环境，别先改代码**。

## 代码风格

### Python

- **缩进**: 4 空格（禁止 Tab）
- **行宽**: 120 字符（与根 pyproject 的 `ruff.line-length` 一致）
- **引号**: 双引号
- **类型注解**: 所有函数参数和返回值必须标注类型
- **命名约定**:
  - 类名: `PascalCase`
  - 函数/变量: `snake_case`
  - 常量: `UPPER_SNAKE_CASE`
  - 私有成员: 前缀下划线 `_private_method`

### 文件组织

```
一个新功能/插件至少包含：
├── 功能代码       — 实现逻辑
├── 类型注解       — 完整的类型签名
├── 文档字符串     — 模块/类/函数的三引号文档
└── 测试（可选）   — 单元测试或集成测试
```

`scripts/` 为仓库维护工具（L3 层，非 FP 本体），现有：
`check_docs_sync.py`（文档同步门禁）、`check_dep_layers.py`（依赖层级）、
`check_charter.py`（宪章哈希）、`bump_docs.py`、
`migrate_memory_tree.py`（记忆树迁移/回滚，实现见
[guide/记忆系统](guide/记忆系统.md)）、
`fix_zeta_inbox_prefix.py`（Zeta 历史错位收件箱归位，一次性修复工具：
以信封 `to` 为准重新寻址，默认 dry-run、`--apply` 才动盘）、
`e2e_webui_stream_cards.py`（WebUI 消息卡片端到端回归：stub 掉 WebSocket，
用真实 `app.js`/`ui.js` 驱动假事件流并断言实际 DOM 卡片序列——命令轮保卡、
普通轮不重复、工具轮、中断/重连幽灵卡、空 delta 不造思考块、思考栏状态行实时刷新与「纯思考+工具调用」轮次自动折叠、轮次中收到 `history_changed` 不打断在途流（挂起到收尾才重拉），`css_snapshot.py`（CSS 级联回归快照：抓页面计算样式+根变量+截图落盘，
`--diff` 前后对比，改 @layer/拆样式文件时验证零差异）。新增脚本时同步此清单，
并跑 `check_docs_sync.py --audit` 确认被 `DOC_RULES` 覆盖。

### Commit 规范

使用 [Conventional Commits](https://www.conventionalcommits.org/) 格式：

```
<类型>(<作用域>): <描述>

[可选的正文]
[可选的脚注]
```

**类型说明**:

| 类型 | 用途 | 示例 |
|------|------|------|
| `feat` | 新功能 | `feat(tools): 添加文件搜索工具` |
| `fix` | 修复 Bug | `fix(agent): 修复空消息导致的空指针` |
| `refactor` | 重构 | `refactor(core): 提取公共方法` |
| `docs` | 文档 | `docs: 更新 README 安装步骤` |
| `style` | 格式 | `style: 移除多余空格` |
| `test` | 测试 | `test: 添加中断处理单元测试` |
| `chore` | 杂项 | `chore: 更新依赖版本` |

**示例**:

```
feat(plugins): 添加天气查询插件

- 支持城市名自动补全
- 支持摄氏/华氏度切换
- 通过 lifecycle 钩子注入

Closes #42
```

## PR 流程

```
1. Fork 仓库
2. 创建功能分支: git checkout -b feat/xxx
3. 开发并本地测试
4. 提交代码（遵循 commit 规范）
5. 推送到你的 Fork
6. 创建 Pull Request
```

### PR 检查清单

提交 PR 前请确认：

- [ ] 代码通过了语法检查（`python3 -c "import ast; ast.parse(open('xxx.py').read())"`）
- [ ] 代码风格符合项目规范
- [ ] 添加了必要的文档字符串
- [ ] 已更新相关文档（如有 API 变更）
- [ ] 所有现有测试通过
- [ ] Commit 信息遵循规范

### PR 审查

- 至少需要 1 位维护者批准
- 审查者可能要求修改，请保持耐心
- CI 检查必须全部通过

## Issue 指南

### Bug 报告

```markdown
**描述 Bug**
清晰的 Bug 描述

**复现步骤**
1. 运行 `fp`
2. 输入 `/help`
3. 回车后崩溃

**期望行为**
应该显示帮助信息

**环境信息**
- OS: Ubuntu 22.04
- Python: 3.14
- Agent 版本: 0.3.0
```

### 功能请求

```markdown
**动机**
为什么这个功能有用？

**方案描述**
你期望的 API 或行为

**备选方案**
其他可能的实现方式
```

## 测试

### 全量测试（pytest）

```bash
python -m pytest -q                              # 仓库根全量（根 pyproject 已登记各包 pythonpath，自洽）
python -m pytest packages/fp-core/tests -q       # 仅核心包
```

当前 **53 个测试文件 / 863 个用例**（861 通过 + 2 跳过，跳过项为需
`FP_BENCHMARK=1` 的性能基准与需 `ZETA_A2A_E2E_URL` 的真实端到端）。
测试依赖的安装清单见 [dev/测试.md](dev/测试.md) 的「准备」小节；
测试体系详见 [dev/测试.md](dev/测试.md)。

> **会话隔离**：`tests/conftest.py` 通过 autouse fixture 把 `SESSIONS_DIR`
> 指向临时目录，测试不会写入真实会话目录。

### 语法检查

```bash
# 检查单个文件
python3 -c "import ast; ast.parse(open('packages/fp-core/src/fp_core/core/agent.py').read()); print('OK')"

# 检查所有 Python 文件
find . -name "*.py" -type f -exec python3 -c "
import ast, sys
for f in sys.argv[1:]:
    try:
        ast.parse(open(f).read())
        print(f'✅ {f}')
    except SyntaxError as e:
        print(f'❌ {f}: {e}')
" {} +
```

### 手动测试

修改代码后，用会话注入快速验证：

```bash
echo "你好" | fp                    # 测试基本对话
echo "运行 ls -la" | fp             # 测试工具调用
echo "你是谁" | fp                   # 测试系统提示词
```

### 文档同步（防漂移门禁）

项目有自动化门禁，防止「文档与代码异步」：

- **提交时（提醒+阻断）**：pre-commit 钩子 `docs-sync` 检查本次 git 变更：
  如果**代码变了、而相关文档没同步变**，输出受影响文档清单并**拒绝提交**。
  判定基于 git 变更流（代码路径 → 关联文档的映射规则在
  `scripts/check_docs_sync.py`），不依赖文本比对——新增/改名都能发现。
  **按变更类型分层**：内容修改（改现有文件）只要求 dev 行为文档确认；
  结构变更（新增/删除/重命名文件）额外要求 README / guide 参考 / self 扩展
  等清单类文档确认。所以「改一行注释」不会误报 README，只有「新增/删除
  命令、工具、钩子」这类结构性变化才提醒清单文档。
- **测试文件同样纳入门禁**：`packages/fp-core/tests/*.py`、`packages/fp/tests/*.py`
  与 `packages/fp-terminal/tests/*.py` 变更会要求 [dev/测试.md](dev/测试.md)
  确认（尤其新增测试文件时，文件清单表需同步）。WebUI 前端静态资源
  （`static/*.js|css|html`）关联 [guide/WebUI手册.md](guide/WebUI手册.md)，
  根 `pyproject.toml`（工具链配置）同样关联测试文档；**包级** `packages/*/pyproject.toml`
  同理（`pytest.pythonpath`、测试依赖、构建元数据都会影响「怎么跑测试」——这条规则曾
  漏登记，某次给 `packages/fp-core/pyproject.toml` 加 `pythonpath` 时门禁静默放行）。
- **类型门禁（pyright strict）**：pre-commit 钩子 `pyright` 以
  [pyrightconfig.json](../pyrightconfig.json)（`typeCheckingMode: strict`、
  Python 3.14）做**全仓**判定（`pass_filenames: false`，不按本次文件切片），
  任何 error 即**拒绝提交**——与 ruff 同级，**无放行口**（修类型而不是绕钩子）。
  手动触发：`pyright`。全仓类型债已于 2026-08-28 清零（2840→0），此后一度
  因缺钩子守护累积回 115 错，故本钩子是**防复发**的硬约束。
  strict 下的典型修法：`isinstance(x, dict)` 会把 `Any` 收窄成
  `dict[Unknown, Unknown]` 并级联出一批 Unknown，必须紧跟
  `cast(dict[str, Any], x)` 切断（单纯加变量注解无效）；`field(default_factory=list)`
  需补泛型实参（`list[str]` / `dict[str, Node]`）；模块级大写常量只允许赋值一次。
- **依赖层级守卫（方向防混乱）**：pre-commit 钩子 `dep-layers` 由
  `scripts/check_dep_layers.py` 执行，AST 全量扫描 `packages/*/src` 与
  `scripts/` 的静态 import，按四层模型（L0–L4，见
  [self/README.md §3](self/README.md)）校验依赖方向：内核 import 扩展、
  L2 跨单元互依等 ERROR 即**拒绝提交**（无放行口——修代码而不是绕钩子）；
  入口分发、加载器动态回环为 WARN/INFO 不阻断。
  手动触发：`python scripts/check_dep_layers.py [--mermaid]`。
- **宪章守卫（判据防漂移）**：pre-commit 钩子 `charter-guard` 由
  `scripts/check_charter.py` 执行，对比 `docs/CHARTER.md` 的内容哈希与锚点，
  不一致即**拒绝提交**——判据（CHARTER.md）不得被静默修改（宪章第 0 条）。
  确为有意修宪时显式放行：
  `FP_CHARTER_ALLOW=1 git commit -m "charter:amend — <理由>"`，
  并同步更新脚本中的 `ANCHOR` 常量。
- **显式放行**：确认本次改动确实不影响文档时，用
  `FP_DOCS_SYNC_ALLOW=1 git commit`（仅输出提醒，不阻断）。
- **包 README 是生成物（不要手改）**：`docs/packages/*.md` 是各包说明的
  **唯一权威主文档**，`packages/*/README.md`（PyPI 展示页）由脚本从主文档
  渲染生成（相对链接自动改写为仓库绝对 URL）。两者不一致 → 阻断提交，
  修复命令 `python scripts/check_docs_sync.py --sync`。
  直接修改 `packages/*/README.md` 会被点名警告，且下次 `--sync` 覆盖——
  要改文案请改 `docs/packages/<pkg>.md`。登记表是脚本里的 `SYNC_PAIRS`。
- **CI 兜底**：`.github/workflows/ci.yml` 的 `quality` job 也会执行
  `check_docs_sync.py` 与 `--audit`，防止 `git commit --no-verify` 绕过钩子。
- **游离文档警告**：每次运行都会全仓扫描 `*.md`，凡「不在 `docs/` 树、
  也不是登记过的生成物、又不在白名单（GitHub 模板 / SECURITY /
  CODE_OF_CONDUCT / 提示词资产 / `.fp` 记忆 / **第三方资产元数据**
  `fp-webui/.../static/vendor/`——那份 README 描述的是同目录的发行版拷贝与许可证，
  随资产走才有意义，产品行为仍写在 `docs/guide/WebUI手册.md`）」的散落 Markdown 会被列出
  （仅警告，不阻断）。处置：归档进 `docs/`、登记进 `SYNC_PAIRS` 或白名单，
  确认是过程产物则删除——避免文档脱离统一管理。
- **手动主动触发**：`python scripts/check_docs_sync.py --since HEAD~N`
  检查最近 N 次提交的代码变更与文档是否同步。
- **规则审计**：`python scripts/check_docs_sync.py --audit`
  列出所有未被任何文档规则覆盖的代码文件（新增代码目录/文件时先跑一次，
  确认它们被登记到 `DOC_RULES`，否则门禁对它们不设防），
  同时校验 `DOC_LINKS` 反向关联：文档登记的「源码真相」代码文件若已不存在
  （被重构/改名），会报链接断裂；并列出游离文档与生成物漂移。
- **CHANGELOG 覆盖度召回**：`python scripts/check_docs_sync.py --changelog`
  列出自最新发布 tag 起、**面向使用者的 feat:/fix:** 提交里在 changelog 顶部
  （最新已发版段 / `[Unreleased]`）找不到近似命中的条目，供发版对账时人工逐条核对。
  按类型分诊：`refactor/docs/ci/test/style/chore` **不计为缺口**（CHANGELOG 遵循
  Keep a Changelog，只记用户可见变化，不是 commit 流水账）；keyword 是近似匹配、
  抗措辞差异，命中判定只做**提醒**（打钩备查），不做强一致、永不阻断。
  发版流程中（动手补 changelog 的那个提交）也会随 `docs sync check` 自动提示。
  取词口径（2026-12-27 修）：在**整句**上取一组关键词——标识符（含 `_`/`.`，如
  `last_active`/`host.emit`）+ CJK 连续段，**任一命中即算覆盖**；两类都过泛词表
  （「修复/增加/若干」等动词量词、`fix/core/webui` 等类型与包名），整段由泛词拼成的
  主语（「修复若干问题」）取不到判别词 → 列候选交人类定夺，不判「已覆盖」。
  旧实现只取首个语义段的第一个词，常取到动词，7 条**已写进 changelog** 的提交被误召回；
  召回一旦假阳性成灾就会被当噪声无视 = 机制失效。行为由
  `test_changelog_coverage_kw.py` 锁住（真已覆盖必命中 + 真缺口必召回 + 泛词不得掩盖）。

代码变更文件与受影响文档的对应规则集中在 `scripts/check_docs_sync.py`
的 `DOC_RULES`（命令/工具/钩子/核心/界面层/脚本各自关联到对应文档；
TUI 交互层 `fp_cli/tui*.py`、`keys_panel.py` 关联 `docs/dev/显示层.md`
与 `docs/guide/CLI入门.md`——键位/面板行为一变，两处用户可见的键位表必然漂移）；
反向的 `DOC_LINKS`（文档 → 关联代码文件）用于：
文档变更时提醒关联代码未同步变更（**不阻断**，文档允许先行编写/补充说明），
以及 `--audit` 时校验文档里的代码引用是否仍存在。
变更一个未被规则覆盖的文件时，脚本会**输出提醒但不阻断**（这是规则盲区，
不是滞后；盲区由 `--audit` 统一暴露）。

**不要**养成用 `git commit --no-verify` 绕过门禁的习惯——漂移一旦入库，
无人会再注意到它（这正是本机制要消灭的问题）。

---

## 发版清单

版本号**不写死在任何文件**：五包均 `dynamic = ["version"]` + `setuptools_scm`
（`root = "../.."`、`local_scheme = "no-local-version"`），**打 tag 即全包生效**。
推送 `[0-9]*` 标签触发 `.github/workflows/release.yml`，走 **OIDC Trusted Publishing**
发 PyPI（无 token），并把根 `docs/` 注入 `src/fp/docs/` 随包分发。

1. **CHANGELOG 归档**：`[Unreleased]` 改为 `## [x.y.z] — 日期`；
   `python scripts/check_docs_sync.py --changelog` 召回归零（人工逐条核对，别照抄数字）。
   许可证/使用条款变更必须显式成条。
2. **全量测试绿**：`uv run pytest`（含 e2e）。
3. **提交 → 打附注标签 → 推 dev 与 tag**：
   `git tag -a x.y.z -m "…" && git push origin dev --tags`。
4. **默认分支跟上**（易漏）：`git fetch . dev:main && git push origin main`。
   GitHub 默认分支是 `main`；只推 dev 会让首页 README/LICENSE 停在旧版本，
   而 PyPI 已是新版——**0.3.0 实际踩过：tag 与 PyPI 都到位，main 仍在 0.2.3**。
5. **验收（两项都要，缺一不可）**：
   - `gh run watch <release_run_id> --exit-status` 到 success；
   - **干净环境装真包**：`uv venv /tmp/rel && uv pip install --python /tmp/rel/bin/python "fp-agent[all]==x.y.z"`
     → `fp --version` 对版本、`fp docs --list` 验离线文档、
     抽检随包资产（如 `fp_webui/static/vendor/` 及其 `licenses/`）。
     本地 `dist/` 存在**不等于** PyPI 上的包可用。

**CI 判读**：`macos-15` job 会因 runner 容量紧张被**平台**在排队 15min 后 `cancelled`
（`timeout-minutes` 管不到排队段）。判据是 `gh api …/actions/jobs/<id>` 的
**`steps` 为空** = 从未拿到 runner，**不是代码失败**；同一 commit 的 ubuntu/Windows 全绿即可放行，
或 `gh run rerun <id> --failed` 重跑。为减少抢占，macOS job 只在 `main` 与版本 tag 上跑
（见 [dev/测试.md](dev/测试.md)）——dev 推送不会触发它。

---

**再次感谢你的贡献！🎉**
