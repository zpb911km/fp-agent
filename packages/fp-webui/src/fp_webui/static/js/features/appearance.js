/* ═══════════════════════════════════════════════════════════
   FP WebUI — 外观（主题切换，localStorage 持久化）
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

// 本模块零外部依赖：只碰 document/localStorage/window。
// ── 主题切换 ──
export function applyTheme(isLight) {
  var root = document.documentElement;
  var btn = document.getElementById('themeBtn');
  if (isLight) {
    root.classList.add('light-theme');
    if (btn) btn.innerHTML = '<span aria-hidden="true">🌙</span>';
    localStorage.setItem('webui_theme', 'light');
  } else {
    root.classList.remove('light-theme');
    if (btn) btn.innerHTML = '<span aria-hidden="true">☀️</span>';
    localStorage.setItem('webui_theme', 'dark');
  }
}

export function toggleTheme() {
  var root = document.documentElement;
  applyTheme(!root.classList.contains('light-theme'));
}

// ── 光环背景开关已迁移至 halo-proj addon ──