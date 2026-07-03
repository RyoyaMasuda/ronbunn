"""Pre-Consult（診察前準備）ノード。

診察開始を医師 Agent に通知するのみ。教訓（global-lessons）は
Interview 側が必要と判断したときに Skill 経由で取得する。
"""

from typing import Any

from agent_hospital.state import InvocationState


def run_pre_consult(task: Any, invocation_state: InvocationState) -> str:
    """診察開始を通知する。

    Args:
        task: グラフから渡されるタスク（本ノードでは未使用）。
        invocation_state: 共有状態。patient_id を読む。

    Returns:
        Pre-Consult の実行結果テキスト。患者 ID を含む。
    """
    patient_id = invocation_state.get("patient_id", "patient_001")
    return f"[Pre-Consult] patient={patient_id} の診察を開始します。"
