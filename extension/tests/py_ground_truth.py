"""批 7 对账基准：用 Python 规则引擎（SDK 门面，规则模式）生成 5 组样本的真实报告。

用途：extension/tests/reconcile.test.mjs 调用本脚本，拿 Python 真实输出与
JS 引擎（extension/engine.js）逐句对账。这里不是 Mock——是 Python 引擎的真实
执行结果；全程 enable_model=False（规则模式），0 次网络请求，不读写历史库。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from ai_answer_verifier import verify  # noqa: E402
from samples.loader import load_cases  # noqa: E402


def main() -> int:
    cases = load_cases()  # 三组固定示例
    real = json.loads(
        (PROJECT_ROOT / "samples" / "real_world_cases.json").read_text(encoding="utf-8")
    )  # 两组真实场景样本
    out = []
    for case in cases + real:
        report = verify(case["answer"], case["sources"], enable_model=False)
        assert report.mode == "rule" and report.model_calls == 0 and not report.ledger, (
            "对账基准必须是规则模式且 0 次模型调用"
        )
        out.append({"id": case["id"], "report": report.to_dict()})
    json.dump(out, io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8"), ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
