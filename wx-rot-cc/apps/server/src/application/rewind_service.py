"""rewind 服务:四步时序编排(校验→停笔→截三件)。

转录是 CC 唯一长期记忆,截它=真失忆;先 close_session 再动文件,
追加与重写绝不并发。

架构红线:application 层不得 import infrastructure(test_architecture),
转录定位/计数/截断三函数由组装根(src/main.py)注入 transcript 模块
(infrastructure.transcript),本层只认鸭子类型。"""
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
    transcript,  # infrastructure.transcript:定位/计数/截断三函数
) -> str:
    if runner.is_busy(cc_session_id):
        raise RewindError("任务进行中,等它完成再回滚")
    p = transcript.transcript_path(cwd, cc_session_id)
    if not p.exists():
        raise RewindError(f"转录不存在:{cc_session_id[:8]}")
    total = transcript.count_user_turns(p)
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
