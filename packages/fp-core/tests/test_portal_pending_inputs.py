"""接口组正门：``portal.run.pending_human_inputs``

## 为什么需要这个属性

前端重连要重建 ⏳ 气泡（用户排的队）。这些消息处在一个**两头都不在**的位置：

  · 不在 transcript 里 —— 环顶还没消费它；
  · 不在事件流里 —— ``queued`` 事件早在旧连接上发过了，新连接收不到。

于是前端只能问一次「现在排着哪些」。L2 不许直接碰 ``fp_core.core``
（``test_api_surface.py::test_frontend_import_whitelist``），所以由接口组正门给出。

## 被锁住的语义

只有**人类话语**该上界面。机械注入（后台任务终态、邻居消息…）按注入身份
协议带 ``⁂[<kind>]`` 标头，把它画成「用户说了这句话」是纯粹的误导 —— 用户会
以为自己发过，然后在下一轮追问里对不上账。
"""

from __future__ import annotations

import pytest

from fp_core.api.portal import Portal
from fp_core.core import jobs as jobs_impl


@pytest.fixture(autouse=True)
def _clean_queue():
    """pending_inject 是进程级全局队列：进出都清，避免与其他用例串味"""
    jobs_impl.pending_inject.clear()
    yield
    jobs_impl.pending_inject.clear()


def test_pending_human_inputs_excludes_injected() -> None:
    """人话进、机械注入不进；顺序保持入队顺序（排队就该有先后）。"""
    jobs_impl.inject_event("user_input", "排队的第一句", human=True)
    jobs_impl.inject_event("job_done", "后台任务完成", wake=True)
    jobs_impl.inject_event("user_input", "排队的第二句", human=True)

    run = Portal().run
    assert run.pending_human_inputs == ["排队的第一句", "排队的第二句"]


def test_pending_human_inputs_empty_when_queue_clear() -> None:
    """空队列 → 空列表（不是 None）：前端 ``(live.queued || [])`` 直接可用。"""
    assert Portal().run.pending_human_inputs == []


def test_pending_human_inputs_is_read_only() -> None:
    """只读探针：取快照不能把队列吃掉（那会把用户的排队消息凭空吞掉）。"""
    jobs_impl.inject_event("user_input", "这句话不该被读走", human=True)

    run = Portal().run
    assert run.pending_human_inputs == ["这句话不该被读走"]
    assert run.pending_human_inputs == ["这句话不该被读走"], "二次读取必须还在"
    assert len(jobs_impl.pending_inject) == 1
