"""管理命令行。

子命令：
- init-admin：初始化唯一 admin 账号（密码通过交互或环境变量传入，不落日志）
- create-user：创建普通用户
- sync-items：从 TrendRadar 输出目录同步资讯
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from airadar.api.security import hash_password
from airadar.storage.db import session_scope
from airadar.storage.models import Item, User


def cmd_init_admin(args: argparse.Namespace) -> int:
    password = args.password or os.environ.get("AIRADAR_ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("admin 密码（不会回显，不会写入日志）: ")
    if len(password) < 12:
        print("密码长度至少 12 位", file=sys.stderr)
        return 1

    with session_scope() as db:
        existing = db.execute(select(User).where(User.role == "admin")).scalars().first()
        if existing is not None:
            print(f"admin 已存在: {existing.username}。如需重置请使用 create-user 或数据库操作。")
            return 1
        user = User(
            username=args.username,
            password_hash=hash_password(password),
            role="admin",
            status="active",
        )
        db.add(user)
        db.flush()
        print(f"已创建 admin 账号: {user.username} (id={user.id})")
    return 0


def cmd_create_user(args: argparse.Namespace) -> int:
    password = args.password or os.environ.get("AIRADAR_USER_PASSWORD")
    if not password:
        password = getpass.getpass(f"{args.username} 密码: ")
    if len(password) < 8:
        print("密码长度至少 8 位", file=sys.stderr)
        return 1

    with session_scope() as db:
        exists = db.execute(
            select(User).where(User.username == args.username)
        ).scalar_one_or_none()
        if exists is not None:
            print(f"用户名已存在: {args.username}", file=sys.stderr)
            return 1
        user = User(
            username=args.username,
            password_hash=hash_password(password),
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        print(f"已创建用户: {user.username} (id={user.id})")
    return 0


def cmd_sync_items(args: argparse.Namespace) -> int:
    """从 TrendRadar 输出的 JSON 文件同步资讯到 AIRadar。

    只读上游产物，不修改 TrendRadar 内部表。
    """
    source = Path(args.path)
    if not source.exists():
        print(f"源文件不存在: {source}", file=sys.stderr)
        return 1

    payload = json.loads(source.read_text(encoding="utf-8"))
    rows = payload if isinstance(payload, list) else payload.get("items", [])

    created = 0
    updated = 0
    with session_scope() as db:
        for row in rows:
            url = row.get("url") or row.get("link")
            title = row.get("title")
            if not url or not title:
                continue
            canonical = url.rstrip("/")
            existing = db.execute(
                select(Item).where(Item.canonical_url == canonical)
            ).scalar_one_or_none()
            published = row.get("published_at") or row.get("time")
            published_dt = None
            if published:
                try:
                    published_dt = datetime.fromisoformat(str(published).replace("Z", "+00:00"))
                except ValueError:
                    published_dt = None

            if existing is None:
                db.add(
                    Item(
                        external_item_id=str(row.get("id") or "") or None,
                        title=title,
                        url=url,
                        canonical_url=canonical,
                        summary=row.get("summary") or row.get("description"),
                        source=row.get("source") or row.get("platform") or "unknown",
                        source_tier=row.get("source_tier") or "unknown",
                        published_at=published_dt,
                        score=float(row.get("score") or 0.0),
                        tags=list(row.get("tags") or []),
                        upstream_version=args.upstream_version,
                    )
                )
                created += 1
            else:
                existing.title = title
                existing.summary = row.get("summary") or existing.summary
                existing.score = float(row.get("score") or existing.score or 0.0)
                existing.tags = list(row.get("tags") or existing.tags or [])
                updated += 1

    print(f"同步完成：新增 {created}，更新 {updated}")
    return 0


def cmd_sync_trendradar(args: argparse.Namespace) -> int:
    """从 TrendRadar 的 SQLite 存储投影资讯（只读上游）。"""
    from airadar.resources.trendradar import sync_items

    with session_scope() as db:
        result = sync_items(db, Path(args.path), days=args.days)
    print(
        f"TrendRadar 同步完成：读取 {result['read']}，新增 {result['created']}，"
        f"更新 {result['updated']}，跳过 {result['skipped']}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="airadar", description="AIRadar 管理命令")
    sub = parser.add_subparsers(dest="command", required=True)

    p_admin = sub.add_parser("init-admin", help="初始化唯一 admin 账号")
    p_admin.add_argument("--username", default="admin")
    p_admin.add_argument("--password", default=None, help="不推荐，优先用环境变量")
    p_admin.set_defaults(func=cmd_init_admin)

    p_user = sub.add_parser("create-user", help="创建普通用户")
    p_user.add_argument("username")
    p_user.add_argument("--password", default=None)
    p_user.set_defaults(func=cmd_create_user)

    p_sync = sub.add_parser("sync-items", help="同步 TrendRadar 资讯")
    p_sync.add_argument("--path", required=True)
    p_sync.add_argument("--upstream-version", default="v6.12.0")
    p_sync.set_defaults(func=cmd_sync_items)

    p_tr = sub.add_parser("sync-trendradar", help="从 TrendRadar 存储投影资讯")
    p_tr.add_argument(
        "--path",
        default="/opt/airadar/vendor/trendradar/output",
        help="TrendRadar 输出目录",
    )
    p_tr.add_argument("--days", type=int, default=3, help="读取最近几天的数据")
    p_tr.set_defaults(func=cmd_sync_trendradar)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
