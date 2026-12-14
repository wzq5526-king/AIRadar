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
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from airadar.api.security import hash_password
from airadar.core.retention import is_expired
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
        exists = db.execute(select(User).where(User.username == args.username)).scalar_one_or_none()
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
    skipped = 0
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

            # 保留策略：只保留近半年的内容。
            # published_dt 是内容发布日；缺失时用当前时间兜底
            # （上游产物通常是刚抓取的）。
            if existing is None and is_expired(published_dt, fallback_seen_at=datetime.now(UTC)):
                skipped += 1
                continue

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

    print(f"同步完成：新增 {created}，更新 {updated}，超过保留期跳过 {skipped}")
    return 0


def cmd_translate_items(args: argparse.Namespace) -> int:
    """翻译英文条目标题为中文。"""
    import asyncio

    from airadar.resources.trendradar import translate_items_async

    with session_scope() as db:
        items = list(db.execute(select(Item)).scalars())
        if args.limit:
            items = items[: args.limit]
        pending = [i for i in items if not i.title_zh and i.title]
        print(f"总条数 {len(items)} | 待翻译 {len(pending)}")
        if not pending:
            print("无需翻译")
            return 0
        count = asyncio.run(translate_items_async(db, pending))

    print(f"翻译完成：{count}/{len(pending)}")
    return 0


def cmd_reclassify_items(args: argparse.Namespace) -> int:
    """重新计算所有条目的分类标签。"""
    from airadar.resources.classify import category_labels, classify_item

    with session_scope() as db:
        items = list(db.execute(select(Item)).scalars())
        changed = 0
        for item in items:
            categories = classify_item(item.title)
            tags = category_labels(categories)
            if item.categories != categories or item.tags != tags:
                item.categories = categories
                item.tags = tags
                changed += 1
        db.commit()

    print(f"重新分类完成：共 {len(items)} 条，更新 {changed} 条")
    return 0


def cmd_sync_trendradar(args: argparse.Namespace) -> int:
    """从 TrendRadar 的 SQLite 存储投影资讯（只读上游）。"""
    from airadar.resources.trendradar import sync_items

    with session_scope() as db:
        result = sync_items(
            db,
            Path(args.path),
            days=args.days,
            vertical_only=not args.include_community,
        )
    print(
        f"TrendRadar 同步完成：读取 {result['read']}，新增 {result['created']}，"
        f"更新 {result['updated']}，跳过 {result['skipped']}，"
        f"非 AI 过滤 {result.get('filtered', 0)}，"
        f"非垂直源过滤 {result.get('not_vertical', 0)}"
    )
    return 0


def cmd_prune_non_ai(args: argparse.Namespace) -> int:
    """清理 items 表中的非 AI 资讯条目。

    用于信源收敛后清掉历史脏数据。执行前自动备份数据库。

    默认只保留 AI 垂直信源（官方博客、arXiv 等）的条目；
    加 --keep-community 可保留社区源中命中 AI 的条目。
    """
    import shutil

    from airadar.core.config import get_settings
    from airadar.resources.trendradar import AI_VERTICAL_SOURCES, is_ai_related

    settings = get_settings()
    db_path = settings.database_url.replace("sqlite:///", "")
    if not Path(db_path).exists():
        print(f"数据库不存在: {db_path}")
        return 1

    if not args.dry_run:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = Path(f"{db_path}.bak-{stamp}")
        shutil.copy2(db_path, backup)
        print(f"数据库已备份: {backup}")

    with session_scope() as db:
        items = db.execute(select(Item)).scalars().all()
        total = len(items)
        keep = []
        drop = []
        for item in items:
            is_ai = is_ai_related(item.title, item.summary)
            from_vertical = item.source in AI_VERTICAL_SOURCES
            if is_ai and (args.keep_community or from_vertical):
                keep.append(item)
            else:
                drop.append(item)

        print(f"总条数 {total} | 保留 {len(keep)} | 删除 {len(drop)}")

        if drop and not args.dry_run:
            by_source: dict[str, int] = {}
            for item in drop:
                by_source[item.source or "unknown"] = by_source.get(item.source or "unknown", 0) + 1
            print("将删除的来源分布:")
            for source, n in sorted(by_source.items(), key=lambda kv: -kv[1]):
                print(f"  {source}: {n}")

            for item in drop:
                db.delete(item)
            db.flush()

    if args.dry_run:
        print("dry-run 模式，未做任何修改")
    else:
        print("清理完成")
    return 0


def cmd_prune_expired(args: argparse.Namespace) -> int:
    """清理超出保留期的资讯条目。

    保留期以**内容发布日期**为准（默认半年）：半年以前的资讯
    既不会被检索命中，也进不了报告，纯占空间。

    没有发布日期的条目用入库时间兜底；两者都没有的保留
    ——宁可多留，不可误删。

    执行前自动备份数据库。
    """
    import shutil

    from airadar.core.config import get_settings
    from airadar.core.retention import RETENTION_DAYS, cutoff, is_expired

    settings = get_settings()
    db_path = settings.database_url.replace("sqlite:///", "")
    if not Path(db_path).exists():
        print(f"数据库不存在: {db_path}")
        return 1

    limit = cutoff()

    with session_scope() as db:
        items = db.execute(select(Item)).scalars().all()
        keep: list = []
        drop: list = []
        for item in items:
            fallback = item.created_at or item.first_seen_at
            if is_expired(item.published_at, fallback_seen_at=fallback):
                drop.append(item)
            else:
                keep.append(item)

        print(f"总条数 {len(items)} | 保留 {len(keep)} | 删除 {len(drop)}")
        print(f"保留期: 近 {RETENTION_DAYS} 天（{limit.date()} 之前的内容视为过期）")

        # 没有过期内容就不备份——定时任务每天都会跑，
        # 每次都备份一份会白白堆出大量重复副本。
        if not drop:
            print("没有过期内容，无需修改")
            return 0

        if not args.dry_run:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = Path(f"{db_path}.bak-{stamp}")
            shutil.copy2(db_path, backup)
            print(f"数据库已备份: {backup}")

        if not args.dry_run:
            by_source: dict[str, int] = {}
            for item in drop:
                key = item.source or "unknown"
                by_source[key] = by_source.get(key, 0) + 1
            print("将删除的来源分布:")
            for source, n in sorted(by_source.items(), key=lambda kv: -kv[1]):
                print(f"  {source}: {n}")

            for item in drop:
                db.delete(item)
            db.flush()

    if args.dry_run:
        print("dry-run 模式，未做任何修改")
    else:
        print("清理完成")
    return 0


def cmd_export_model_env(args: argparse.Namespace) -> int:
    """把数据库中的默认模型配置导出为环境变量文件。

    GPT Researcher 通过容器环境变量读取模型与密钥，
    无法直接访问 AIRadar 数据库，因此由部署流程调用本命令同步。
    密钥只写入目标文件，不打印到终端。
    """
    from pathlib import Path

    from sqlalchemy import select

    from airadar.core.config import get_settings
    from airadar.storage.models import ModelConfig

    settings = get_settings()
    output = Path(args.output)
    with session_scope() as db:
        config = (
            db.execute(
                select(ModelConfig).where(
                    ModelConfig.is_default.is_(True), ModelConfig.deleted_at.is_(None)
                )
            )
            .scalars()
            .first()
        )
        if config is None or not config.enabled:
            print("没有可用的默认模型配置，跳过导出")
            return 1

        base_url = config.base_url.rstrip("/")
        # 上游 provider 名与 AIRadar 的 provider_type 不同，这里按已知组合映射。
        provider = "deepseek" if "deepseek" in base_url else "openai"
        lines = [
            f"LLM_API_KEY={config.api_key}",
            f"LLM_BASE_URL={base_url}",
            f"LLM_FAST_MODEL={config.fast_model}",
            f"LLM_RESEARCH_MODEL={config.research_model}",
            # 上游用 provider:model 形式指定模型，且直接读取这些变量名
            # （env_file 注入容器环境，不参与 compose 插值）。
            # STRATEGIC_LLM 必须一起给：上游规划阶段只用 strategic_llm，
            # 默认值是 openai:gpt-5.4，不设置会用不存在的 OpenAI 凭据而失败。
            f"FAST_LLM={provider}:{config.fast_model}",
            f"SMART_LLM={provider}:{config.research_model}",
            f"STRATEGIC_LLM={provider}:{config.research_model}",
            # 上游 deepseek provider 读取 DEEPSEEK_API_KEY；
            # openai provider 读取 OPENAI_API_KEY。两者都写，避免切换厂商时漏配。
            f"DEEPSEEK_API_KEY={config.api_key}",
            f"OPENAI_API_KEY={config.api_key}",
            f"OPENAI_BASE_URL={base_url}",
            # 检索复用 AIRadar 的内部检索端点，与本系统共用同一套检索实现。
            # 上游 custom 检索器的契约：GET 端点?query=... → list[{url, raw_content}]
            # RETRIEVER_ARG_* 会被上游作为查询参数附加到请求上，
            # 因此这里用 token 作为参数名，与端点校验保持一致。
            "RETRIEVER=custom",
            f"RETRIEVER_ENDPOINT={settings.internal_search_endpoint}",
            f"RETRIEVER_ARG_token={settings.internal_search_token}",
            # 抓取用 BeautifulSoup，不依赖浏览器内核。
            "SCRAPER=bs",
            "CONTEXT_FILTER=keyword",
            f"GPTR_REASONING_EFFORT={config.reasoning_effort}",
            f"GPTR_MAX_TOKENS={config.max_tokens}",
        ]

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # 密钥文件只允许属主读写；部分文件系统不支持 chmod，失败不影响功能。
    try:
        output.chmod(0o600)
    except OSError:
        print("警告：无法设置密钥文件权限，请自行确认权限", file=sys.stderr)
    print(f"已导出模型环境变量到 {output}（密钥不打印）")
    return 0


def cmd_rotate_transport_key(args: argparse.Namespace) -> int:
    from airadar.core.transport import rotate_transport_key

    kid = rotate_transport_key()
    print(f"传输公钥已轮换，新 kid: {kid}。旧挑战仅在短期过渡期内有效。")
    return 0


def cmd_prune_transport_keys(args: argparse.Namespace) -> int:
    from airadar.core.transport import prune_transport_keys

    with session_scope() as db:
        removed = prune_transport_keys(db)
    print(f"已清理 {removed} 个过期传输私钥")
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
    p_tr.add_argument(
        "--include-community",
        action="store_true",
        help="同时接受社区源中命中 AI 关键词的条目（默认只接受 AI 垂直信源）",
    )
    p_tr.set_defaults(func=cmd_sync_trendradar)

    p_prune = sub.add_parser("prune-non-ai", help="清理非 AI 资讯条目")
    p_prune.add_argument(
        "--dry-run",
        action="store_true",
        help="只统计不删除",
    )
    p_prune.add_argument(
        "--keep-community",
        action="store_true",
        help="保留社区源中命中 AI 关键词的条目（默认只保留 AI 垂直信源）",
    )
    p_prune.set_defaults(func=cmd_prune_non_ai)

    p_prune_exp = sub.add_parser(
        "prune-expired", help="清理超出保留期的资讯条目（默认近半年）"
    )
    p_prune_exp.add_argument(
        "--dry-run",
        action="store_true",
        help="只统计不删除",
    )
    p_prune_exp.set_defaults(func=cmd_prune_expired)

    p_tr_items = sub.add_parser("translate-items", help="翻译英文条目标题")
    p_tr_items.add_argument("--limit", type=int, default=0, help="最多翻译多少条（0=不限）")
    p_tr_items.set_defaults(func=cmd_translate_items)

    p_reclass = sub.add_parser("reclassify-items", help="重新计算条目分类")
    p_reclass.set_defaults(func=cmd_reclassify_items)

    p_rotate = sub.add_parser("rotate-transport-key", help="轮换 SealedBox X25519 密钥对")
    p_rotate.set_defaults(func=cmd_rotate_transport_key)

    p_export_env = sub.add_parser("export-model-env", help="把默认模型配置导出为环境变量文件")
    p_export_env.add_argument("--output", required=True, help="目标文件路径")
    p_export_env.set_defaults(func=cmd_export_model_env)

    p_prune_keys = sub.add_parser("prune-transport-keys", help="清理已过期挑战对应的旧私钥")
    p_prune_keys.set_defaults(func=cmd_prune_transport_keys)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
