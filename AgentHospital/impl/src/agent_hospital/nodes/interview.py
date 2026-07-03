"""Interview（問診）ノード。

LLM ベースの医師エージェント。Agent インスタンスをノード内で保持し、
Interview ⇄ Patient の往復で会話履歴を維持する。
"""

from typing import Any, cast

from strands import Agent, AgentSkills
from strands.multiagent.base import MultiAgentBase, MultiAgentResult, NodeResult, Status
from strands_tools import file_read, shell

from agent_hospital.config import SKILLS_ROOT
from agent_hospital.llm import create_llm_model
from agent_hospital.memory.sessions import append_session_log
from agent_hospital.nodes.text_utils import agent_result_text, extract_tool_calls
from agent_hospital.state import InvocationState


def create_interview_agent(use_lessons: bool = True) -> Agent:
    """問診用 Strands Agent を生成する。

    Args:
        use_lessons: False の場合、global-lessons Skill 自体をロードしない。
            教訓ありモードと教訓なしモードの比較検証のためのフラグ。

    Returns:
        AgentSkills プラグインと file_read/shell ツールを持つ医師 Agent。
        診断確定時は応答末尾に [DIAGNOSIS: 病名] を付けるよう system_prompt で指示。
    """
    skill_dirs = [str(SKILLS_ROOT / "patient-record")]
    lesson_instruction = ""
    if use_lessons:
        skill_dirs.insert(0, str(SKILLS_ROOT / "global-lessons"))
        lesson_instruction = (
            "診断を確定する（[DIAGNOSIS: 病名] を書く）前に、必ず global-lessons の Skill を"
            "有効化し、過去の誤診から得た教訓を確認してから最終判断してください。"
        )
    skills_plugin = AgentSkills(skills=skill_dirs)
    return Agent(
        name="interview",
        model=create_llm_model(),
        system_prompt=(
            "あなたは医師エージェントです。患者への問診を行い、最終的に診断を下してください。"
            "患者の返答は入力メッセージに含まれます。これまでの会話履歴も参照してください。"
            f"{lesson_instruction}"
            "必要なら patient-record の Skill も有効化してカルテを参照してください。"
            "同じ内容の質問を繰り返さないでください。"
            "3〜5往復で十分な情報が得られたら、追加質問を控えて診断を確定し、"
            "応答の末尾に [DIAGNOSIS: 病名] と書いてください。"
        ),
        plugins=[skills_plugin],
        tools=[file_read, shell],
    )


class InterviewNode(MultiAgentBase):
    """医師 Agent をグラフノードとして実行する。

    同一実行内で Agent インスタンスを再利用し、問診の文脈を保持する。
    """

    name = "interview"

    def __init__(self, use_lessons: bool = True) -> None:
        self._agent = create_interview_agent(use_lessons=use_lessons)

    async def invoke_async(
        self,
        task: Any,
        invocation_state: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> MultiAgentResult:
        """医師 Agent を起動し、問診または診断確定を行う。

        Args:
            task: グラフから構築された入力（患者の返答などを含む）。
            invocation_state: 共有状態。patient_id, session_id, doctor_turn を参照・更新。
            **kwargs: Strands から渡される追加引数（未使用）。

        Returns:
            医師の応答を載せた MultiAgentResult。
        """
        state: InvocationState = cast(InvocationState, invocation_state or {})
        turn = state.get("doctor_turn", 0)

        messages_before = len(self._agent.messages)
        agent_result = await self._agent.invoke_async(task, invocation_state=invocation_state)
        reply = agent_result_text(agent_result)
        tool_calls = extract_tool_calls(self._agent.messages[messages_before:])

        if state.get("session_id"):
            append_session_log(
                state["patient_id"],
                state["session_id"],
                {"role": "doctor", "turn": turn, "text": reply, "tool_calls": tool_calls},
            )
        state["doctor_turn"] = turn + 1

        node_result = NodeResult(result=agent_result, status=Status.COMPLETED)
        return MultiAgentResult(
            status=Status.COMPLETED,
            results={self.name: node_result},
            execution_count=1,
        )
