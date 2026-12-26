"""已读回执（反射 #42 残余：送达时延不可控）。

「发出去了」与「被接听了」是两件事。发件方原先只能靠 require（对方空闲却未回音）
猜，或者干脆不知道消息是躺在死信箱还是排在别人轮末。接听方 ``answer()`` 时自动
回一条 ``receipt``：
- 不响铃、不进 PendingCall（回执本身不是一封需要接听的信）；
- 只采信可归属的回执（伪造回执能骗清发件方的 require 账）；
- 发件方由此看见送达时延（忙时消费有多慢），require 账也随之清掉。
"""

from __future__ import annotations

from pathlib import Path

from zeta_signing import make_svc

from fp_core.plugins.zeta import audit, codec
from fp_core.plugins.zeta.domain import Envelope, MsgKind, Payload
from fp_core.plugins.zeta.peer import RECEIPT_TOPIC, PeerService
from fp_core.plugins.zeta.transport import DirTransport


def _svc(name: str, root: Path, injected: list[tuple[str, str]]) -> PeerService:
    return make_svc(name, root, lambda k, c, *, wake=False: injected.append((k, c)))


def test_answer_sends_receipt_to_sender(tmp_path: Path):
    """A 发信 → B 接听 → A 收到 peer_receipt（含送达时延），且不产生新来电。"""
    inj_a: list[tuple[str, str]] = []
    inj_b: list[tuple[str, str]] = []
    a = _svc("A", tmp_path, inj_a)
    b = _svc("B", tmp_path, inj_b)

    a.send("B", "正文", topic="chat")
    assert b.poll() == 1
    assert "【铃声】" in inj_b[-1][1]
    b.answer()

    assert a.poll() == 0, "回执不是来电，不计入 poll() 的新来电数"
    kinds = [k for k, _ in inj_a]
    assert kinds == ["peer_receipt"], "回执只注入轻提示，不该响铃（peer_ring）"
    assert "已接听" in inj_a[-1][1]
    assert a.pending() == [], "回执不是一封要接听的信"
    assert a.answer() == "没有待接来电。"


def test_receipt_marks_inbound_for_require(tmp_path: Path):
    """回执记 _inbound_at：发件方的 require 账按「真的被接听」清掉。"""
    inj_a: list[tuple[str, str]] = []
    inj_b: list[tuple[str, str]] = []
    a = _svc("A", tmp_path, inj_a)
    b = _svc("B", tmp_path, inj_b)

    a.send("B", "正文", topic="chat")
    assert a.last_inbound_from("B") == 0.0
    b.poll()
    b.answer()
    a.poll()
    assert a.last_inbound_from("B") > 0.0


def test_receipt_is_not_a_pending_call(tmp_path: Path):
    """回执不进 PendingCall：B 的铃不响、待接列表不因回执增长。"""
    inj_a: list[tuple[str, str]] = []
    inj_b: list[tuple[str, str]] = []
    a = _svc("A", tmp_path, inj_a)
    b = _svc("B", tmp_path, inj_b)

    a.send("B", "正文", topic="chat")
    b.poll()
    b.answer()
    n_before = len(inj_b)
    a.poll()
    assert len(inj_b) == n_before


def test_untrusted_receipt_is_rejected_not_injected(tmp_path: Path):
    """未签名的回执：不许注入（伪造回执能骗清 require 账）——留痕拒收。"""
    inj: list[tuple[str, str]] = []
    svc = _svc("B", tmp_path, inj)
    env = Envelope(
        id="r1",
        correlation_id="c1",
        from_="A",
        to="B",
        kind=MsgKind.SEMANTIC,
        payload=Payload(topic=RECEIPT_TOPIC, body="peer:A 已接听你的信"),
        sent_at=1.0,
    )
    DirTransport(tmp_path).deliver("B", codec.encode(env))
    assert svc.poll() == 0
    assert inj == []
    assert svc.last_inbound_from("A") == 0.0, "未验证回执不得记账"
    events = [str(e.get("event")) for e in audit.tail(50, root=tmp_path / "zeta-state")]
    assert any("reject" in e for e in events)
