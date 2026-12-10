#!/usr/bin/env python3
"""模型调用白名单检查。

约束：只有「学习卡」与「深度研究」两条路径允许消耗大模型额度，
其余任何位置都不得直接发起模型调用。

检查方式：静态扫描后端源码，找出所有可能发起模型请求的位置，
并比对白名单。白名单之外的命中一律让 CI 失败。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = BACKEND_ROOT / "airadar"

# 允许发起模型请求的文件（相对 backend/ 的路径）。
# - providers/llm.py：唯一的模型客户端出口
# - providers/research.py：深度研究适配器（调用 GPT Researcher，不直接调模型）
# - learning/service.py：学习卡生成（用户点击触发）
# - api/model_config_routes.py：管理员手动连通性测试
ALLOWED_FILES = {
    "airadar/providers/llm.py",
    "airadar/providers/research.py",
    "airadar/learning/service.py",
    "airadar/api/model_config_routes.py",
}

# 可能发起模型请求的调用形态。
# 只匹配真正的调用语法，避免命中关键词表里出现的框架名。
CALL_PATTERNS = (
    re.compile(r"['\"]/v1/chat/completions['\"]"),
    re.compile(r"['\"]/chat/completions['\"]"),
    re.compile(r"\.generate_structured\s*\("),
    re.compile(r"\.check_connection\s*\("),
    re.compile(r"['\"]https?://api\.openai\.com"),
    re.compile(r"['\"]https?://api\.deepseek\.com"),
    re.compile(r"^\s*import\s+litellm\b"),
    re.compile(r"^\s*from\s+langchain"),
)


def iter_python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def main() -> int:
    violations: list[str] = []
    scanned = 0

    for path in iter_python_files(PACKAGE_ROOT):
        relative = path.relative_to(BACKEND_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")

        # 跳过纯定义处：定义本身不是调用点
        for line_no, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#") or stripped.startswith('"'):
                continue
            for pattern in CALL_PATTERNS:
                if pattern.search(line):
                    if relative in ALLOWED_FILES:
                        break
                    violations.append(f"{relative}:{line_no}: {stripped[:100]}")
                    break
        scanned += 1

    # 同时检查 CLI 与脚本目录（这些也是后端代码的一部分）。
    # 跳过本脚本自身，避免匹配到用于检测的正则字面量。
    for extra_root in (BACKEND_ROOT / "scripts",):
        if not extra_root.exists():
            continue
        for path in iter_python_files(extra_root):
            if path.resolve() == Path(__file__).resolve():
                continue
            relative = path.relative_to(BACKEND_ROOT).as_posix()
            source = path.read_text(encoding="utf-8")
            for line_no, line in enumerate(source.splitlines(), start=1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                for pattern in CALL_PATTERNS:
                    if pattern.search(line):
                        violations.append(f"{relative}:{line_no}: {stripped[:100]}")
                        break
            scanned += 1

    if violations:
        print("模型调用白名单检查失败：以下位置不在允许列表内")
        print("允许的文件：")
        for allowed in sorted(ALLOWED_FILES):
            print(f"  - {allowed}")
        print("\n违规位置：")
        for violation in violations:
            print(f"  {violation}")
        print(
            "\n如确需新增模型调用，请确认该路径由用户显式触发，"
            "并同时更新 ALLOWED_FILES 与 purpose 白名单。"
        )
        return 1

    print(f"模型调用白名单检查通过（扫描 {scanned} 个文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
