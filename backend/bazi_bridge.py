"""Extension bridge for plugging into manh-phai-bazi/skills/manh-phai-luan-menh/scripts/bazi_chart.py.

When you later add a solar/lunar date -> Four Pillars (Can-Chi) converter, call
`run_bazi_chart_from_pillars()` from a background job after an order becomes PAID.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from backend.settings import Settings


def resolve_topics_for_order(order: dict[str, Any], settings: Settings) -> str:
    product = settings.get_product(order["product_id"]) or {}
    if product.get("plugin_topic_mode") == "full":
        return "full"
    topics: list[str] = []
    if order.get("topic_id"):
        t = settings.get_topic(order["topic_id"])
        topics.append(t["plugin_topic"] if t else order["topic_id"])
    if order.get("second_topic_id"):
        t2 = settings.get_topic(order["second_topic_id"])
        topics.append(t2["plugin_topic"] if t2 else order["second_topic_id"])
    return ",".join(dict.fromkeys(topics)) or "full"


def is_bazi_script_available(settings: Settings) -> bool:
    return Path(settings.bazi_script_path).is_file()


def run_bazi_chart_from_pillars(
    *,
    settings: Settings,
    gender: str,
    nam: str,
    thang: str,
    ngay: str,
    gio: str,
    topic: str = "full",
    as_json: bool = False,
) -> dict[str, Any]:
    """Run bazi_chart.py directly with Can-Chi pillars and return stdout/JSON."""
    script = Path(settings.bazi_script_path)
    if not script.is_file():
        raise FileNotFoundError(f"Không tìm thấy bazi_chart.py tại {script}")

    cmd = [
        "python3",
        str(script),
        "--gender",
        gender,
        "--nam",
        nam,
        "--thang",
        thang,
        "--ngay",
        ngay,
        "--gio",
        gio,
        "--with-rules",
        "--topic",
        topic,
    ]
    if as_json:
        cmd.append("--json")

    proc = subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30)
    output = proc.stdout
    return json.loads(output) if as_json else {"markdown": output}
