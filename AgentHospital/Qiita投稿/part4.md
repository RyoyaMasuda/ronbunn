# Part 4 — 実装詳細

> 本ファイルは **Part 4** です。Part 3 の続きから読んでください。ここでは `impl/` のファイル構成と主要コードを詳しく見ていきます。

---

## 14. リポジトリ構成

```
impl/
├── pyproject.toml            # パッケージ定義、CLIエントリポイント
├── .env                       # AOAI認証情報（gitignore対象）
├── docs/
│   ├── データ設計.md
│   └── 検証結果.md
├── scripts/
│   └── seed_patients.py       # 症例20件の生成スクリプト
├── skills/                    # Agent Skills（SKILL.md + scripts/）
│   ├── global-lessons/
│   │   ├── SKILL.md
│   │   └── scripts/
│   │       ├── read_global_lessons.py
│   │       └── update_global_lessons.py
│   └── patient-record/
│       ├── SKILL.md
│       └── scripts/write_patient_record.py
├── src/agent_hospital/
│   ├── main.py                 # CLIエントリポイント
│   ├── graph.py                 # GraphBuilder定義・分岐条件
│   ├── llm.py                   # Azure OpenAI 設定
│   ├── config.py                 # パス定数
│   ├── state.py                   # InvocationState 型定義
│   ├── nodes/
│   │   ├── function_node.py        # Python関数をグラフノード化する薄いラッパー
│   │   ├── pre_consult.py           # Pre-Consult
│   │   ├── interview.py              # Interview（医師 LLM）
│   │   ├── patient_env.py             # Patient/Env（患者 LLM）
│   │   ├── reflection.py               # Reflection
│   │   └── text_utils.py                # テキスト抽出・正規化・tool_calls抽出
│   ├── memory/
│   │   ├── patients.py            # 症例マスタ読み込み
│   │   ├── sessions.py             # セッションログ読み書き
│   │   └── lessons.py               # 教訓読み書き
│   └── schemas/
│       └── patient.py               # 症例マスタの型定義
└── storage/                    # 実行時データ
    ├── patients/                 # 症例マスタ（patient_001.json 〜 patient_020.json + manifest.json）
    ├── doctor/global_lessons.json  # 教訓
    └── sessions/{patient_id}/{session_id}.json  # セッションログ（gitignore対象）
```

---

## 15. グラフとノード

### 15-1. GraphBuilder の定義

ワークフローは `graph.py` の `build_graph()` で組み立てます。

```python
def build_graph(use_lessons: bool = True):
    builder = GraphBuilder()

    builder.add_node(FunctionNode(run_pre_consult, name="pre_consult"), "pre_consult")
    builder.add_node(PatientEnvNode(), "patient_env")
    builder.add_node(FunctionNode(run_reflection, name="reflection"), "reflection")
    builder.add_node(InterviewNode(use_lessons=use_lessons), "interview")

    builder.add_edge("pre_consult", "interview")
    builder.add_edge("interview", "patient_env", condition=needs_patient_response)
    builder.add_edge("interview", "reflection", condition=ready_for_reflection)
    builder.add_edge("patient_env", "interview")

    builder.set_entry_point("pre_consult")
    builder.set_max_node_executions(40)
    builder.reset_on_revisit(True)
    return builder.build()
```

分岐は Interview の応答テキストに `[DIAGNOSIS: 病名]` が含まれるかどうかで判定します（`_extract_diagnosis` が正規表現で抽出）。

### 15-2. 各ノードの実装ファイル対応

| ノード | ファイル | 種類 | 備考 |
|---|---|---|---|
| Pre-Consult | `nodes/pre_consult.py` | `FunctionNode` | 患者ID通知のみ |
| Interview | `nodes/interview.py` | `MultiAgentBase`（`InterviewNode`） | Agentインスタンスをノード内で保持し、ターンをまたいで会話履歴を維持 |
| Patient/Env | `nodes/patient_env.py` | `MultiAgentBase`（`PatientEnvNode`） | 毎ターン新規 Agent を生成（履歴保持なし） |
| Reflection | `nodes/reflection.py` | `FunctionNode` | 正誤判定 + train症例のみ教訓追記 |

### 15-3. FunctionNode — Python関数をノード化する

Pre-Consult・Reflection のような、LLMを使わない同期 Python 関数もグラフのノードとして扱う必要があります。`nodes/function_node.py` がその橋渡し役です。

```python
class FunctionNode(MultiAgentBase):
    def __init__(self, func: NodeFunc, name: str | None = None) -> None:
        self.func = func
        self.name = name or func.__name__

    async def invoke_async(self, task, invocation_state=None, **kwargs) -> MultiAgentResult:
        state = invocation_state or {}
        text = self.func(task, state)
        agent_result = AgentResult(
            stop_reason="end_turn",
            message=Message(role="assistant", content=[ContentBlock(text=text)]),
            metrics=EventLoopMetrics(),
            state={},
        )
        return MultiAgentResult(
            status=Status.COMPLETED,
            results={self.name: NodeResult(result=agent_result, status=Status.COMPLETED)},
            execution_count=1,
        )
```

`func` は `(task, invocation_state) -> str` という単純な関数シグネチャで、戻り値の文字列を `AgentResult` に詰め替えて Strands のグラフに乗せています。これにより Pre-Consult / Reflection を「LLM を呼ばないただの Python 関数」として書きつつ、Interview や Patient/Env と同じグラフの上で扱えます。

### 15-4. Interview — 会話履歴を保持するノード

`InterviewNode` は Agent インスタンスを `__init__` でノードに保持し、`invoke_async` のたびに使い回します。これにより Interview ⇄ Patient/Env の往復で医師側の会話履歴が失われません。

```python
class InterviewNode(MultiAgentBase):
    def __init__(self, use_lessons: bool = True) -> None:
        self._agent = create_interview_agent(use_lessons=use_lessons)

    async def invoke_async(self, task, invocation_state=None, **kwargs) -> MultiAgentResult:
        state = invocation_state or {}
        turn = state.get("doctor_turn", 0)

        messages_before = len(self._agent.messages)
        agent_result = await self._agent.invoke_async(task, invocation_state=invocation_state)
        reply = agent_result_text(agent_result)
        tool_calls = extract_tool_calls(self._agent.messages[messages_before:])

        if state.get("session_id"):
            append_session_log(
                state["patient_id"], state["session_id"],
                {"role": "doctor", "turn": turn, "text": reply, "tool_calls": tool_calls},
            )
        state["doctor_turn"] = turn + 1
        ...
```

`messages_before` との差分から `extract_tool_calls()` で `toolUse` ブロックを抜き出し、そのターンで実際に呼ばれた Skill・ツールをセッションログに記録します。「教訓が本当に参照されたか」はこのログで検証しています。

`use_lessons=False` のときは、`global-lessons` Skill 自体を `AgentSkills` にロードしません（プロンプトで「使うな」と指示するのではなく、そもそも呼べない状態にする）。

```python
def create_interview_agent(use_lessons: bool = True) -> Agent:
    skill_dirs = [str(SKILLS_ROOT / "patient-record")]
    if use_lessons:
        skill_dirs.insert(0, str(SKILLS_ROOT / "global-lessons"))
    skills_plugin = AgentSkills(skills=skill_dirs)
    ...
```

---

## 16. 記憶（memory/）

### 16-1. 症例マスタ — `memory/patients.py`

```python
def load_patient(patient_id: str) -> dict[str, Any]:
    path = PATIENTS_DIR / f"{patient_id}.json"
    with path.open(encoding="utf-8") as f:
        return json.load(f)

def list_patient_ids(*, split: str | None = None) -> list[str]:
    manifest = json.load((PATIENTS_DIR / "manifest.json").open(encoding="utf-8"))
    cases = manifest["cases"]
    if split:
        cases = [c for c in cases if c.get("split") == split]
    return [c["patient_id"] for c in cases]
```

症例マスタ（`storage/patients/patient_001.json`）の形式：

```json
{
  "patient_id": "patient_001",
  "split": "train",
  "chief_complaint": "左胸に帯状の水ぶくれと痛み",
  "history": "...",
  "exam_results": { "skin_findings": "..." },
  "ground_truth": "帯状疱疹"
}
```

`ground_truth` は Reflection だけが参照し、Interview・Patient/Env のプロンプトには渡していません。

### 16-2. セッションログ — `memory/sessions.py`

1回の診察実行につき `storage/sessions/{patient_id}/{session_id}.json` を1つ作成し、`dialogue` 配列にターンごとの発言を追記していきます。

```json
{
  "session_id": "20260703T105311_187a1f",
  "patient_id": "patient_007",
  "use_lessons": true,
  "dialogue": [
    { "role": "doctor", "turn": 0, "text": "...", "tool_calls": [] },
    { "role": "patient", "turn": 0, "text": "..." },
    { "role": "doctor", "turn": 2, "text": "...[DIAGNOSIS: 自然気胸]",
      "tool_calls": [{"name": "skills", "input": {"skill_name": "global-lessons"}}] },
    { "role": "reflection", "diagnosis": "自然気胸", "ground_truth": "自然気胸", "correct": true }
  ],
  "diagnosis": "自然気胸",
  "ground_truth": "自然気胸",
  "correct": true
}
```

### 16-3. 教訓 — `memory/lessons.py`

Append-only で追記し、無効化は `is_active: false` の論理削除で行います。

```python
def append_lesson(rule: str, *, source_patient: str | None = None) -> dict[str, Any]:
    lessons = _load_all()
    entry = {
        "id": f"lesson_{uuid.uuid4().hex[:8]}",
        "rule": rule,
        "source_patient": source_patient,
        "is_active": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    lessons.append(entry)
    _save_all(lessons)
    return entry
```

`reflection.py` からはこの `append_lesson()` を **train 症例のときだけ** 呼び出します（test 症例のホールドアウトを汚染しないため）。

---

## 17. Agent Skills

Strands の Agent Skills 形式は、ディレクトリ + `SKILL.md`（YAML frontmatter + 本文）+ 任意の `scripts/` です。`global-lessons/SKILL.md`：

```markdown
---
name: global-lessons
description: 過去の診察教訓（global_lessons.json）を読み書きする。Interview で参照、Reflection 後の追記に使う。
allowed-tools: file_read shell
---

# 共通教訓ノート

データ: `storage/doctor/global_lessons.json`

## 読み込み

\`\`\`bash
python scripts/read_global_lessons.py
\`\`\`

`is_active: true` のエントリだけ JSON で返す。

## 追記

\`\`\`bash
python scripts/update_global_lessons.py --rule "ルール文" [--deactivate lesson_xxx]
\`\`\`
```

Interview の Agent は起動時に `name` / `description` だけをシステムプロンプトに見せられ、必要になったら `skills` ツールで `global-lessons` を有効化して本文（読み込み方・追記方）を読みます。実体のデータ読み書きは `scripts/*.py` を `shell` ツールで実行するか、`file_read` で直接ファイルを読む形です。

---

## 18. LLM設定とCLI

### 18-1. Azure OpenAI — `llm.py`

```python
def create_llm_model() -> OpenAIModel:
    endpoint = os.environ["AZURE_OPENAI_ENDPOINT"].rstrip("/")
    api_key = os.environ["AZURE_OPENAI_API_KEY"]
    deployment = os.environ["AZURE_OPENAI_DEPLOYMENT"]
    client_args = {"api_key": api_key, "base_url": f"{endpoint}/openai/v1/"}
    return OpenAIModel(client_args=client_args, model_id=deployment)
```

Interview・Patient/Env は同じ `create_llm_model()` を使い、Azure OpenAI の v1 エンドポイント形式で接続します。

### 18-2. CLIオプション — `main.py`

| オプション | 内容 |
|---|---|
| `--patient patient_001` | 指定した1症例を実行（既定） |
| `--list` | 症例一覧を表示 |
| `--all` | manifest の症例をすべて順に実行 |
| `--split train\|test` | `--list` / `--all` の対象を絞り込む |
| `--lessons on\|off` | `global-lessons` Skill を使うか(既定 `on`) |

```bash
agent-hospital --patient patient_007 --lessons off
agent-hospital --all --split test --lessons on
```

---

## 本 Part の参考

- Part 1 — 論文解説
- Part 2 — ミニ版構築
- Part 3 — RAGチャットアプリへの適応
