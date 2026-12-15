# FP Agent 文档中心

> **文档根目录** — 全项目文档统一入口

---

## 📋 目录

| 分类 | 文档 | 描述 |
|------|------|------|
| ⚖️ **宪章** | [CHARTER.md](CHARTER.md) | **FP 的自我判据**（人类已签署生效）——约束 FP 以什么方式修改自己 |
| 🤖 **自举手册** | [self/README.md](self/README.md) | **FP 自己阅读的索引**（分发后拓展自身的能力边界+查找地图） |
| | [self/扩展工具.md](self/扩展工具.md) | 工具 Tool（FP 主动调用，自举核心）— 加载器+范例 |
| | [self/扩展命令.md](self/扩展命令.md) | 命令 Command（面向用户的 /xxx，FP 不可主动调用） |
| | [self/扩展插件.md](self/扩展插件.md) | 插件 Plugin（后台钩子，横切关注点，慎写） |
| | [self/技能与记忆.md](self/技能与记忆.md) | 记忆 Memory（FP 主动读写的知识库） |
| 📖 **使用指南** | [guide/快速开始.md](guide/快速开始.md) | 安装→初始化→内置系统→插件扩展，全流程入门 |
| | [guide/配置指南.md](guide/配置指南.md) | config.json 字段详解、环境变量 |
| | [guide/CLI入门.md](guide/CLI入门.md) | 基本用法、命令行参数、快捷键 |
| | [guide/命令参考.md](guide/命令参考.md) | 全部 16 个斜杠命令参考（14 内置 + /sc、/task 插件注入） |
| | [guide/会话管理.md](guide/会话管理.md) | 自动保存、恢复、Fork 分支 |
| | [guide/工具概览.md](guide/工具概览.md) | 核心工具、插件工具、调用流程 |
| | [guide/记忆系统.md](guide/记忆系统.md) | 跨会话持久化、记忆格式、管理 |
| | [guide/插件系统.md](guide/插件系统.md) | 生命周期钩子、内置插件 |
| | [guide/WebUI手册.md](guide/WebUI手册.md) | 浏览器界面启动、API 参考、WebSocket 协议 |
| | [guide/FAQ.md](guide/FAQ.md) | 10 个常见问题及解答 |
| 🔧 **开发者文档** | [dev/项目概览.md](dev/项目概览.md) | 定位、技术栈、目录结构 |
| | [dev/架构设计.md](dev/架构设计.md) | 分层架构、数据流、生命周期系统 |
| | [dev/引擎.md](dev/引擎.md) | Agent 主干类 API、LifecycleManager |
| | [dev/LLM通信.md](dev/LLM通信.md) | LLM Client、流式、think 标签提取 |
| | [dev/会话模块.md](dev/会话模块.md) | SessionManager API |
| | [dev/配置系统.md](dev/配置系统.md) | 三级优先级、配置项一览 |
| | [dev/显示层.md](dev/显示层.md) | 6 类输出、LLMStreamer、Spinner |
| | [dev/命令系统.md](dev/命令系统.md) | 命令格式、自动发现、开发指南 |
| | [dev/工具系统.md](dev/工具系统.md) | ToolRegistry、核心工具、插件工具开发 |
| | [dev/插件系统.md](dev/插件系统.md) | Plugin 基类、钩子注册、NotificationPlugin |
| | [dev/zeta_协议.md](dev/zeta_协议.md) | 邻居协议：名片/信封/协商、契约 schema、铃声注入 |
| | [dev/数据持久化.md](dev/数据持久化.md) | 会话/记忆/任务存储格式 |
| | [dev/中断机制.md](dev/中断机制.md) | Ctrl+C 双重检查、恢复策略 |
| | [dev/自我修改.md](dev/自我修改.md) | 自修改流程、测试、回滚 |
| | [dev/测试.md](dev/测试.md) | 测试体系、会话隔离、防漂移门禁 |
| | [dev/文件命名约定.md](dev/文件命名约定.md) | 「文件即开关」通用规则（Plugin/Skill/Command/Tool 共用） |
| 🔌 **ACP 协议** | [acp/README.md](acp/README.md) | ACP 协议索引（完整落地页见 [packages/fp-acp.md](packages/fp-acp.md)） |
| 📦 **包文档** | [packages/fp.md](packages/fp.md) | 主包 fp-agent：安装入口、命令行、配置、随包离线文档 |
| | [packages/fp-core.md](packages/fp-core.md) | 引擎内核：Agent 主干、50 个生命周期钩子、插件/工具注册 API |
| | [packages/fp-terminal.md](packages/fp-terminal.md) | 终端 TUI：交互键位、14 个内置命令（另有 /sc、/task 插件注入）、面板与显示 |
| | [packages/fp-webui.md](packages/fp-webui.md) | Web 界面：流式对话、会话管理、文件中枢 |
| | [packages/fp-acp.md](packages/fp-acp.md) | ACP v1 适配层：stdio JSON-RPC、能力协商、会话语义 |
| 📋 **项目信息** | [CHANGELOG.md](CHANGELOG.md) | 版本历史：0.2.3（迭代记录见 CHANGELOG） |
| | [CONTRIBUTING.md](CONTRIBUTING.md) | PR 流程、代码风格、Commit 规范 |

---

## 🗺️ 文档架构

```
docs/
├── README.md                  ← 本文档 — 文档总索引
├── CHARTER.md                 ← ⚖️ FP 的自我判据（人类签署生效）
│
├── self/                      ← 🤖 自举手册（FP 自己阅读）
│   ├── README.md               分发后环境定位 + 四类扩展总览
│   ├── 扩展命令.md              命令 Command（面向用户，FP 不可主动调用）
│   ├── 扩展工具.md              工具 Tool（FP 主动调用，自举核心）
│   ├── 扩展插件.md              插件 Plugin（后台钩子，慎写）
│   └── 技能与记忆.md            记忆 Memory（FP 主动读写）
│
├── guide/                     ← 📖 使用指南（用户视角）
│   ├── 快速开始.md             从零安装与启动
│   ├── 配置指南.md             config.json + 环境变量
│   ├── CLI入门.md              基本用法、快捷键
│   ├── 命令参考.md              16 个内置命令详解
│   ├── 会话管理.md              自动保存、恢复、Fork
│   ├── 工具概览.md              所有可用工具
│   ├── 记忆系统.md              跨会话记忆
│   ├── 插件系统.md              生命周期钩子、内置插件
│   ├── WebUI手册.md             Web 界面使用
│   └── FAQ.md                  常见问题
│
├── dev/                       ← 🔧 开发者文档（模块视角）
│   ├── 项目概览.md              定位、技术栈、目录结构
│   ├── 架构设计.md              分层架构、数据流
│   ├── 引擎.md                  Agent + LifecycleManager API
│   ├── LLM通信.md               LLM Client 实现
│   ├── 会话模块.md               SessionManager API
│   ├── 配置系统.md               三级优先级
│   ├── 显示层.md                 输出函数、Streamer
│   ├── 命令系统.md               命令格式、开发指南
│   ├── 工具系统.md               ToolRegistry、工具开发
│   ├── 插件系统.md               Plugin 基类、钩子注册
│   ├── 数据持久化.md             存储格式
│   ├── 中断机制.md               Ctrl+C 处理
│   ├── 自我修改.md               自修改流程
│   ├── 测试.md                   测试体系、隔离、防漂移
│   └── 文件命名约定.md            文件即开关（四类扩展共用）
│
├── acp/                       ← 🔌 ACP 协议规范
│   └── README.md                协议索引（完整落地页在 packages/fp-acp.md）
│
├── packages/                  ← 📦 各包落地页（PyPI 展示页的唯一主文档）
│   ├── fp.md                    主包 fp-agent：安装入口、命令行
│   ├── fp-core.md               引擎内核：Agent、钩子、插件/工具
│   ├── fp-terminal.md           终端 TUI
│   ├── fp-webui.md              Web 界面
│   └── fp-acp.md                ACP v1 适配层
│
├── CHANGELOG.md                ← 版本历史
└── CONTRIBUTING.md             ← 贡献指南
```

> **注**：`prompts/agent.md` 是系统提示词模板，由运行时加载。
>
> **注**：`packages/*.md` 是 `packages/*/README.md` 的**唯一主文档**。包内 README 是
> 由 `python scripts/check_docs_sync.py --sync` 生成的产物（顶部带「生成物」横幅），
> **不要直接编辑**；两者不一致时门禁会阻断提交。选脚本而非软链的原因见
> [dev/资产分发系统.md](dev/资产分发系统.md) §4.2（git 只存链接、clone 到断链、
> 发布物无内容；Windows CI 会把软链 checkout 成文本文件）。

---

## 🔗 外部引用

- 根目录 `README.md` 中的文档链接指向本目录下各文件
- 本目录是文档的**唯一实体**：`CHANGELOG.md` / `CONTRIBUTING.md` 均直接存放于此，根目录不再保留同名文件或符号链接
