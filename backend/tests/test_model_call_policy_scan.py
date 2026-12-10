"""模型调用白名单脚本的自检：确保它真能挡住违规调用。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = BACKEND_ROOT / "scripts" / "check_model_call_policy.py"


def _run() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        capture_output=True,
        text=True,
        cwd=str(BACKEND_ROOT),
    )


def test_current_codebase_passes_policy_check():
    """当前代码库必须通过白名单检查。"""
    result = _run()
    assert result.returncode == 0, result.stdout + result.stderr


def test_violation_is_detected(tmp_path):
    """新增一个直接调用模型的路径必须被检查脚本拦下。"""
    offender = BACKEND_ROOT / "airadar" / "_policy_probe_tmp.py"
    offender.write_text(
        'def probe(client, payload):\n    return client.post("/v1/chat/completions", json=payload)\n',
        encoding="utf-8",
    )
    try:
        result = _run()
        assert result.returncode == 1, "违规调用未被检测到"
        assert "_policy_probe_tmp.py" in result.stdout
    finally:
        offender.unlink(missing_ok=True)


def test_violation_detection_clears_after_removal():
    """移除违规文件后检查应恢复通过，避免脚本自身留下误报。"""
    result = _run()
    assert result.returncode == 0, result.stdout + result.stderr
