"""固定样本加载器：samples/sample_cases.json 是页面示例与测试的唯一数据源。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

SAMPLES_PATH = Path(__file__).resolve().parent / "sample_cases.json"


def load_cases() -> List[Dict[str, Any]]:
    with SAMPLES_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError("samples/sample_cases.json 顶层必须是数组")
    return data
