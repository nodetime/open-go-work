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
    """链内映射:{row_id: new_turn}。状态机(覆盖链尾轮中重复形态):

    - active = 当前产出归属的提问轮(被截走的等待位对应的真实提问)。
    - 空段(prompt 轮中重复,被并入当前 CC 轮,自己无产出):prompt →
      active(如 933/934 → 932)。
    - 非空段(P_m):第一个 result(含)之前的行 → active(产出延续,
      跨过空段);result 之后的行 → m(新一轮由 P_m 发起)。
    - 段内出现标 m 的行 = 正常独立轮,链断停止。
    - 段含 result 后 active ← 下一个非空段的 prompt 轮。
    不变量:每个轮号 = 自己的 prompt(可多条,轮中重复)+ 产出 + 恰一个
    result;rewind 按 turn_no >= N 截断恰含整轮。
    """
    prompts = {p["turn_no"]: p for p in rows if r_kind_is_prompt(p)}
    plan: dict[int, int] = {}
    if start not in prompts:
        return plan
    plan[prompts[start]["id"]] = start - 1  # 链起点 prompt 并入前一轮
    turns_seq = sorted(t for t in prompts if t > start)
    segs: list[tuple[int, list[sqlite3.Row]]] = []
    for i, m in enumerate(turns_seq):
        pm = prompts[m]
        nxt = prompts[turns_seq[i + 1]] if i + 1 < len(turns_seq) else None
        seg = [r for r in rows if pm["id"] < r["id"] < (
            nxt["id"] if nxt is not None else float("inf"))]
        segs.append((m, seg))

    active = start + 1 if start + 1 in prompts else (
        turns_seq[0] if turns_seq else start)
    warned_tail = False
    for m, seg in segs:
        pm = prompts[m]
        if not seg:
            plan[pm["id"]] = active  # 轮中重复:并入当前 CC 轮
            continue
        turns = {r["turn_no"] for r in seg}
        if m in turns:
            break  # 正常独立轮:链已断
        # 第一个 result 为界:之前(含)→ active(当前轮产出/延续);
        # 之后 → m(P_m 发起的新一轮;链尾仍在生长时属进行中产出)
        cut = next((i for i, r in enumerate(seg) if r["kind"] == "result"),
                   None)
        head = seg if cut is None else seg[: cut + 1]
        tail = [] if cut is None else seg[cut + 1:]
        for r in head:
            plan[r["id"]] = active
        for r in tail:
            plan[r["id"]] = m
        if tail:
            pass  # prompt 留在 m:本段 result 后的新一轮由 P_m 发起
        else:
            # 无新一轮跟进:P_m 是轮中重复(被并入 active 轮的输入)
            plan[pm["id"]] = active
        if cut is not None:
            if tail and not warned_tail and not quiet:
                print(f"  [提示] 轮 {m}:result 后仍有 "
                      f"{len(tail)} 行(新一轮产出,含进行中)映射 → {m}",
                      file=sys.stderr)
                warned_tail = True
            nxt_m = next((mm for mm, s in segs if mm > m and s), None)
            active = nxt_m if nxt_m is not None else m
    by_turn = {r["id"]: r["turn_no"] for r in rows}
    return {rid: new for rid, new in plan.items() if by_turn[rid] != new}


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
