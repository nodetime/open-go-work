"""rewind 服务:四步时序编排(校验→停笔→截三件)。

转录是 CC 唯一长期记忆,截它=真失忆;先 close_session 再动文件,
追加与重写绝不并发。

expect_text 文本锚定(可选,推荐必传):事件轮号与转录天然可能错位——
失败轮(转录没写行)、历史回填、compact 浓缩都会让 turn_event 的轮号
对不上转录真人类行计数(实测有 6 轮事件对 2 条人类行的会话)。锚定
非空时**以文本定位替代轮号**:在转录里找含该片段的最后一条真人类行,
以其序号截断;n 此时仅作参考。定位不到才拒(只读,失败零副作用);
空串退回纯轮号语义(API 可编程直连)。

架构红线:application 层不得 import infrastructure(test_architecture),
转录定位/计数/取原文/截断/文本定位五函数由组装根(src/main.py)注入
transcript 模块(infrastructure.transcript),本层只认鸭子类型。"""
import contextlib
from pathlib import Path


class RewindError(Exception):
    """面向用户的回滚失败原因。"""


async def rewind_session(
    runner,
    turn_events,
    cwd: Path,
    cc_session_id: str,
    db_session_id: int,
    n: int,
    *,
    transcript,  # infrastructure.transcript:定位/计数/取原文/截断/文本定位
    expect_text: str = "",  # 非空则以文本定位截断点(轮号错位的治根方案)
) -> str:
    if runner.is_busy(cc_session_id):
        raise RewindError("任务进行中,等它完成再回滚")
    p = transcript.transcript_path(cwd, cc_session_id)
    if not p.exists():
        raise RewindError(f"转录不存在:{cc_session_id[:8]}")
    total = transcript.count_user_turns(p)
    if expect_text:
        # 文本定位:prompt 事件存 composed 文本,用户原文是其子串,故取
        # 去空白前 24 字在全部真人类行里找(同文多条取最后=最近那条)。
        # 定位与校验都是纯读,放停笔/截断之前——失败零副作用。
        m = transcript.find_user_by_text(p, expect_text)
        if m == 0:
            raise RewindError(
                "这条消息在转录中找不到(可能已被压缩或属于别的会话线),无法回滚")
        n = m  # 以文本定位为准,轮号仅参考
    if not 1 <= n <= total:
        raise RewindError(f"轮号需在 1~{total} 范围")
    await runner.close_session(cc_session_id)  # 先停笔
    try:
        transcript.truncate_before_nth_user(p, n)
    except OSError as e:  # 截断失败即整体失败(备份已在 .bak)
        raise RewindError(f"转录截断失败:{e}") from e
    removed = turn_events.trim_from(db_session_id, n)
    with contextlib.suppress(Exception):
        turn_events.append(
            db_session_id, n, kind="rewind", text=f"已回滚到第 {n} 条消息之前"
        )
    return f"已回滚:移除第 {n} 条人类消息起的 {removed} 条事件记录,下条消息冷启动接上"
