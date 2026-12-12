/* ═══════════════════════════════════════════════════════════
   FP WebUI — UI 渲染层（barrel）
   ───────────────────────────────────────────────────────────
   原 1568 行单体已按职责拆入 components/，本文件只做聚合导出：
   外部（app.js / main.js）的 import 面保持 53 个导出不变。
   组件之间互相 import 各自文件、不经过本 barrel（避免环）；
   组件内各自持有副作用，本文件尾部另聚合 halo / proj 两个
   副作用组件（见文件末注释）。
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

export * from './components/state.js';
export * from './components/util.js';
export * from './components/statusbar.js';
export * from './components/scroll.js';
export * from './components/markdown.js';
export * from './components/messages.js';
export * from './components/thinking.js';
export * from './components/tools.js';
export * from './components/stream.js';
export * from './components/control.js';
export * from './components/history.js';
export * from './components/mermaidzoom.js';
export * from './components/mermaid.js';

/* ── halo / proj 已迁移至 addon（halo-proj）──────────────────
   原为 ui 聚合面的副作用 import，现由 main.js 动态 import
   /addons/halo-proj/index.js 加载。 */
