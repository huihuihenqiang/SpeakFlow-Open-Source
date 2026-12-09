"""Operator reconciliation of ambiguous upstream calls; run on the app server."""

import argparse
import math

from .core import db


def reconcile(kind, ident, confirmed_cost):
    if not math.isfinite(confirmed_cost) or confirmed_cost < 0:
        raise ValueError("金额必须为非负有限数字")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if kind == "live":
            row = c.execute(
                """UPDATE live_sessions SET status='reconciled', final_reason='operator_reconciled',
                               reconciled_usd=?, closed_at=unixepoch()
                               WHERE id=? AND status IN ('unconfirmed','expired_unconfirmed')""",
                (confirmed_cost, ident),
            )
        else:
            row = c.execute(
                """UPDATE usage_ledger SET status='reconciled',cost_usd=?,reserved_usd=0
                               WHERE id=? AND status='uncertain'""",
                (confirmed_cost, ident),
            )
        if not row.rowcount:
            raise ValueError("找不到这条待核对记录，或该记录状态已变更")


def main():
    parser = argparse.ArgumentParser(
        description="通过服务商记录核对未结算用量。请在后台已停止后操作。"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("kind", choices=["live", "text"])
    resolve.add_argument("id")
    resolve.add_argument("--confirmed-usd", type=float, required=True)
    resolve.add_argument("--verified-at-provider", action="store_true", required=True)
    args = parser.parse_args()
    if args.command == "list":
        with db() as c:
            for row in c.execute("""SELECT id,provider_id,created_at FROM live_sessions
                                  WHERE status IN ('unconfirmed','expired_unconfirmed')"""):
                print("live", *tuple(row))
            for row in c.execute(
                """SELECT id,model,created_at FROM usage_ledger WHERE status='uncertain'"""
            ):
                print("text", *tuple(row))
    else:
        reconcile(args.kind, args.id, args.confirmed_usd)
        print("已保存人工核对记录。")


if __name__ == "__main__":
    main()
