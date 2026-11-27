"""修复 turn_event「提问与回复错位一轮」(生产 session_id=1 实证,2026-11-27)。

根因:池化会话忙时 submit 仍写 stdin,当前 CC 把轮中消息并进正在跑的
那轮(不单独产 result);排队的 future 截走**下一轮**的 result,事件
按队首归属——从链起点 S 起每轮错一格,直到池进程死亡(空闲回收/指纹
切换/重启)才断,历史数据里是间歇出现的「链」。

映射规则(与生产 927 链逐行核对):
  - 链起点 S(空轮:prompt 之后直到下一 prompt 的行全部标 S-1 且含
    S-1 的 result)的 prompt 行本身 → S-1(被并进前一轮,属那一轮输入);
  - 其后每个 prompt 轮 M:段(P_M, P_{M+1})内标 M-1 的行 → M(产出
    由 P_M 发起,被链上等待者 M-1 截走);链尾最后一段到行尾同规则;
  - 段内一旦出现标 M 的行 = 链已断(正常独立轮),延伸停止;
    927 并入段(标 926 的合并轮产出)保持不动——归属本就正确。
  修复后每轮 M = 自己的 prompt + 自己的产出(含 result),rewind 按
  turn_no >= N 截断的语义随之归位;重跑判据不再命中(幂等)。

默认 dry-run(只打印映射,不改库),只处理 --from-turn 起的链(缺省
自动取最新链);--list-all 列出全部历史链不修;--apply 才执行 UPDATE。
用法:
  uv run python scripts/fix_turn_mislabel.py --session 1            # dry-run 最新链
  uv run python scripts/fix_turn_mislabel.py --session 1 --list-all # 全部链概览
  uv run python scripts/fix_turn_mislabel.py --session 1 --apply    # 实改(先备份)
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "data" / "open-go-work.db"


def load(db: sqlite3.Connection, session_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT id, turn_no, seq, kind, text, created_at FROM turn_event "
        "WHERE session_id = ? ORDER BY id", (session_id,)).fetchall()


def find_chain_starts(rows: list[sqlite3.Row]) -> list[int]:
    """全部链起点轮号。

    空段(prompt 后段内行全标 S-1 且含 S-1 的 result)判据对链上每个
    成员都成立——错一格链的每一段都是"空段"形态;连续轮号的命中集是
    **同一条链**(链起点 + 其后被截走的轮),分组取最小者为真正起点。
    """
    prompts = [r for r in rows if r["kind"] == "prompt"]
    hits: list[int] = []
    for i in range(1, len(prompts) - 1):
        s = prompts[i]
        nxt = prompts[i + 1]
        seg = [r for r in rows if s["id"] < r["id"] < nxt["id"]]
        if seg and {r["turn_no"] for r in seg} == {s["turn_no"] - 1} and any(
                r["kind"] == "result" for r in seg):
            hits.append(s["turn_no"])
    starts: list[int] = []
    for n in hits:
        if starts and n == starts[-1] + 1:
            continue  # 链上后续成员,不是新链
        if starts and n == starts[-1]:
            continue
        starts.append(n)
    return starts


def build_plan(rows: list[sqlite3.Row], start: int,
               quiet: bool = False) -> dict[int, int]:
    """链内映射:{row_id: new_turn}。起点 prompt → S-1;其后纯段 M-1 → M。"""
    prompts = {p["turn_no"]: p for p in rows if r_kind_is_prompt(p)}
    plan: dict[int, int] = {}
    if start not in prompts:
        return plan
    p_start = prompts[start]
    plan[p_start["id"]] = start - 1  # 链起点 prompt 并入前一轮
    max_turn = max(prompts)
    for m in range(start + 1, max_turn + 1):
        pm = prompts.get(m)
        if pm is None:
            continue  # 轮号可能不连续(他链/异常),跳过
        pn = prompts.get(m + 1)
        seg = [r for r in rows if pm["id"] < r["id"] < (
            pn["id"] if pn is not None else float("inf"))]
        turns = {r["turn_no"] for r in seg}
        if m in turns or not seg:
            # 段内有标 M 的行 = 链已断(该轮是正常独立轮);空段同停
            break
        if turns != {m - 1}:
            if not quiet:
                print(f"  [警告] 轮 {m} 段轮号混合 {sorted(turns)},链在此中断,"
                      "其后未映射,请人工核对(链尾仍在产生新数据时属预期,"
                      "重跑本脚本即可覆盖)", file=sys.stderr)
            break
        for r in seg:
            plan[r["id"]] = m
    return plan


def r_kind_is_prompt(r: sqlite3.Row) -> bool:
    return r["kind"] == "prompt"


def report(rows: list[sqlite3.Row], plan: dict[int, int]) -> None:
    by_id = {r["id"]: r for r in rows}
    by_new: dict[int, list[int]] = {}
    for rid, new in plan.items():
        by_new.setdefault(new, []).append(rid)
    for new in sorted(by_new):
        ids = sorted(by_new[new])
        kinds: dict[str, int] = {}
        for rid in ids:
            kinds[by_id[rid]["kind"]] = kinds.get(by_id[rid]["kind"], 0) + 1
        first, last = by_id[ids[0]], by_id[ids[-1]]
        print(f"  {ids[0]}..{ids[-1]}  turn {first['turn_no']} → {new}"
              f"  {dict(sorted(kinds.items()))}"
              f"  [{first['created_at'][:19]}..{last['created_at'][:19]}]")
    print(f"共 {len(plan)} 行待改")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", type=int, required=True)
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--from-turn", type=int, default=None,
                    help="链起点轮号(缺省自动取最新链)")
    ap.add_argument("--list-all", action="store_true", help="仅列全部历史链")
    ap.add_argument("--apply", action="store_true", help="实改(默认 dry-run)")
    args = ap.parse_args()

    db = sqlite3.connect(args.db)
    db.row_factory = sqlite3.Row
    rows = load(db, args.session)
    starts = find_chain_starts(rows)
    print(f"session {args.session}:{len(rows)} 行;"
          f"检测到 {len(starts)} 条错位链起点:{starts[-8:] if starts else '无'}"
          f"{' ...(更早省略)' if len(starts) > 8 else ''}")
    if args.list_all or not starts:
        return 0

    start = args.from_turn if args.from_turn is not None else None
    if start is None:
        # 链上成员的空段判据各自命中(927/929/931 同属一条链):对每个
        # 候选试延伸,覆盖到最新轮号的最早起点 = 真链头
        best, best_cov = 0, -1
        for s in starts:
            cov = max(build_plan(rows, s, quiet=True).values(), default=s - 1)
            if cov > best_cov:
                best, best_cov = s, cov
        start = best
    if start not in starts:
        print(f"轮 {start} 不是候选链起点(候选:{starts})——请核对")
        return 1
    plan = build_plan(rows, start)
    if not plan:
        print("映射为空(可能已修复)。")
        return 0
    print(f"修复链:起点 S = {start}(该 prompt 并入 {start - 1}),映射如下:")
    report(rows, plan)

    if args.apply:
        backup = Path(args.db).with_suffix(f".pre-fix-turn.{args.session}.bak")
        if not backup.exists():
            backup.write_bytes(Path(args.db).read_bytes())
            print(f"已备份 → {backup}")
        db.execute("BEGIN")
        for rid, new in plan.items():
            db.execute("UPDATE turn_event SET turn_no = ? WHERE id = ?",
                       (new, rid))
        db.commit()
        print(f"已更新 {len(plan)} 行")
    else:
        print("dry-run:未写库(--apply 执行)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
