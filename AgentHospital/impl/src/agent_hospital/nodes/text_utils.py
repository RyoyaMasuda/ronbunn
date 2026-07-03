"""AgentResult / Message からテキストを取り出すユーティリティ。"""

import re
from typing import Any


def normalize_diagnosis(text: str) -> str:
    """診断名を正規化する（括弧内の別名などを除去）。

    Args:
        text: 抽出した診断名。

    Returns:
        比較用に正規化した病名。
    """
    normalized = text.strip()
    normalized = re.sub(r"[（(].*?[）)]", "", normalized).strip()
    return normalized


def diagnoses_match(diagnosis: str, ground_truth: str) -> bool:
    """正規化後の診断名が正解と一致するか判定する。"""
    return normalize_diagnosis(diagnosis) == normalize_diagnosis(ground_truth)


def extract_tool_calls(messages: list[Any]) -> list[dict[str, Any]]:
    """メッセージ列から toolUse ブロック（ツール呼び出し）を抽出する。

    Agent.messages の一部（あるターンで追加された分）を渡すことで、
    そのターン中に実際に呼ばれたツール・Skill を確認できる。

    Args:
        messages: Message（dict）のリスト。

    Returns:
        {"name": ツール名, "input": 呼び出し引数} のリスト。
    """
    calls: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content", []) if isinstance(message, dict) else getattr(message, "content", [])
        for block in content:
            tool_use = block.get("toolUse") if isinstance(block, dict) else getattr(block, "toolUse", None)
            if tool_use:
                calls.append({"name": tool_use.get("name"), "input": tool_use.get("input")})
    return calls


def agent_result_text(result: Any) -> str:
    """Agent または NodeResult のテキスト出力を取得する。

    Args:
        result: AgentResult、NodeResult、または message 属性を持つオブジェクト。

    Returns:
        連結したテキスト。取得できなければ str(result)。
    """
    if hasattr(result, "result"):
        result = result.result
    if not hasattr(result, "message"):
        return str(result)
    message = result.message
    blocks = message.get("content", []) if isinstance(message, dict) else message.content
    return " ".join(
        block.get("text", "") if isinstance(block, dict) else getattr(block, "text", "")
        for block in blocks
    ).strip()
