/* ═══════════════════════════════════════════════════════════
   FP WebUI — WS 事件注册表（分发中枢）
   ─────────────────────────────────────────────────────────
   把 app.js 的 27-case switch 换成 on(type, fn) 注册：
   · 新事件 = 一处注册，不再改分发函数本体
   · 未知类型 → console.warn 兜底：不抛错（e2e test_06 要求
     页面可交互、无 JS error），也不静默吞（区别于旧行为）
   · 注册顺序无关，浏览器侧无状态依赖
   ═══════════════════════════════════════════════════════════ */
// @ts-nocheck

const handlers = new Map();

/** 注册一个事件处理器。重复注册是编程错误 → warn（契约测试静态兜底双注册）。 */
export function on(type, fn) {
  if (handlers.has(type)) {
    console.warn('[events] 重复注册事件处理器:', type);
  }
  handlers.set(type, fn);
}

/**
 * 分发一条 WS 事件。
 * 未知类型：warn 一条（console warn 不进 e2e 错误账本），绝不抛错——
 * 单条坏事件不能打断整条消息流。
 */
export function dispatch(data) {
  const type = data && data.type;
  const fn = handlers.get(type);
  if (fn) {
    fn(data);
    dispatchToSubscribers(type, data);
    return;
  }
  if (subs.has(type)) {
    dispatchToSubscribers(type, data);
    return;
  }
  console.warn('[events] 未知事件类型已忽略:', type);
}

/** 已注册类型（调试/契约自省用）。 */
export function registeredTypes() {
  return Array.from(handlers.keys());
}

/* ── 副订户（多订阅者） ─────────────────────────────────────
   on() 是**单值** Map（一个类型一个 handler，重复注册即 warn 并顶掉）。
   addon 需要订阅事件（host.on）时不能去抢那个槽位 —— 那是内置 handler 的，
   顶掉它整个渲染链就断了。故另开一条**只增不改**的副通道：
   subscribe(type, fn) 可以挂任意多个，dispatch 时在主 handler 之后逐个调用；
   没有主 handler 但有副订户的类型不再报「未知事件类型」。 */

const subs = new Map(); // type -> Set<fn>

/** 订阅一个事件的**附加**处理器（不占用 on() 的单值槽位）。返回退订函数。 */
export function subscribe(type, fn) {
  let set = subs.get(type);
  if (!set) {
    set = new Set();
    subs.set(type, set);
  }
  set.add(fn);
  return function off() {
    set.delete(fn);
    if (!set.size) subs.delete(type);
  };
}

/** 该类型是否已有订户（主 handler 或副订户）——dispatch 的「未知类型」判据。 */
export function hasSubscribers(type) {
  return handlers.has(type) || subs.has(type);
}

/** 分发到副订户（dispatch 内部调用；单个订户抛错不影响其余）。 */
export function dispatchToSubscribers(type, data) {
  const set = subs.get(type);
  if (!set) return;
  set.forEach(function (fn) {
    try {
      fn(data);
    } catch (e) {
      console.warn('[events] 副订户处理 ' + type + ' 出错:', e);
    }
  });
}
