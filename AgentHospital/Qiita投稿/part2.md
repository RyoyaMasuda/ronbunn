# Part 2 — ミニ版構築（8〜10章）

> 本ファイルは **Part 2** です。Part 1（論文解説）の続きから読んでください。Part 3 以降は別ファイルで執筆します。

---

## 8. ミニ版 Agent Hospital の設計

論文を丸ごと再現するのではなく、**診察 → 正誤判定 → 反省 → 経験蓄積** のコアだけを切り出します。MedQA の数値再現ではなく、ワークフローと記憶更新を体感するのが目的です。

### 8-1. 再現する部分 / 省略する部分

| 論文の要素 | ミニ版 |
|---|---|
| 問診・診断・反省・経験蓄積 | **再現** |
| 患者の症状・検査結果・正誤判定 | **簡略再現**（症例 JSON + ルール） |
| トリアージ・看護師・32 診療科・患者自動生成 | **省略** |
| embedding 検索（Naive RAG） | **省略** → Skills でファイル読み書き |

研究・学習用であり、診断支援・実臨床用途は想定していません。

### 8-2. スコープとワークフロー

| 項目 | 値 |
|---|---|
| 疾患 | 20 症例で多様な疾患をカバー（帯状疱疹・自然気胸・急性心筋梗塞など） |
| 症例数 | 20 件(訓練 15 / テスト 5) |
| LLM | Azure OpenAI(AOAI) |

1 回の診察が完結するフローに絞ります。実装では次の **4 ノード**（処理の塊）に分けます。英語名はコード上の識別子です。

| ノード名 | 意味 | 種類 |
|---|---|---|
| **Pre-Consult** | **診察前準備** — 診察開始を通知する | Python |
| **Interview** | **問診・診断** — 医師エージェントが質問・検査指示・診断 | LLM |
| **Patient/Env** | **患者・環境** — 症状や検査結果を返す | Python or LLM |
| **Reflection** | **反省** — 正解と比較し、教訓を追記 | Python + LLM |

```
診察前準備 → 問診・診断 ⇄ 患者・環境 → 反省
(Pre-Consult)  (Interview)  (Patient/Env)  (Reflection)
```

`Interview` と `Patient/Env` は問診が終わるまで往復し、診断が確定したら `Reflection` へ進みます。制御は **AWS Strands** の `GraphBuilder`（有向グラフ）に任せます。

### 8-3. 技術スタック

- **Strands + GraphBuilder** — ワークフローを明示（LangChain 等は使わない）
- **記憶** — `storage/` に JSON、`skills/` に Agent Skills 形式（`SKILL.md` + `scripts/`）
- **正誤判定** — 症例 JSON の `ground_truth` と照合（論文シミュレータの簡略版）

---

## 9. 実装

### 9-1. 各ノードの処理

1. **Pre-Consult（診察前準備）** — 患者 ID を通知するだけの薄いノード。教訓の読み込みはここでは行わない
2. **Interview（問診・診断）** — 医師 LLM エージェントが問診し、診断を確定する前に `global-lessons` Skill を自ら有効化して過去の教訓を確認する。教訓は Pre-Consult 側から強制的に渡すのではなく、Agent が必要と判断したときだけ能動的に取得する
3. **Patient/Env（患者・環境）** — 症例 JSON の症状・検査結果をもとに、LLM エージェントが患者としてロールプレイし返答する
4. **Reflection（反省）** — 診断と正解を比較し、誤診なら教訓を追記する。教訓文はテンプレートによる自動生成で、LLM による原因分析は行っていない。教訓の追記は**訓練症例のみ**（テスト症例の誤診は追記しない。ホールドアウト保護）

論文の症例ベース / 経験ベースの二系統は、ミニ版では **`global_lessons.json` に一本化**しています。

### 9-2. 記憶を Skills 形式で置く

**データ**（`storage/`）と**読み書きの手順**（`skills/`）を分けます。Strands の Agent Skills 形式では、各 Skill はディレクトリ + `SKILL.md`（YAML frontmatter + 本文）+ 任意の `scripts/` です。起動時は `name` / `description` だけプロンプトに載り、必要になったら Skill を有効化して本文・スクリプトを使います。

```
skills/
├── global-lessons/          # 共通教訓
│   ├── SKILL.md
│   └── scripts/
│       ├── read_global_lessons.py
│       └── update_global_lessons.py
└── patient-record/          # 個別カルテ
    ├── SKILL.md
    └── scripts/
        └── write_patient_record.py

storage/                     # データ本体（Skills の scripts から読み書き）
├── doctor/global_lessons.json
└── patients/patient_001.json
```

`global-lessons/SKILL.md` の例：

```markdown
---
name: global-lessons
description: 過去の診察教訓を読み書きする。診察前の読み込みと、反省後の追記で使う。
allowed-tools: read_global_lessons update_global_lessons
---

# 共通教訓ノート

- `scripts/read_global_lessons.py` — `is_active: true` のエントリだけ返す
- `scripts/update_global_lessons.py` — 追記。古いルールは `is_active: false` で論理削除
```

| Skill | いつ | 触るファイル |
|---|---|---|
| `global-lessons` | Interview が診断確定前に必要と判断したとき | `doctor/global_lessons.json` |
| `patient-record` | Interview 中/後、必要なとき | `patients/patient_xxx.json` |

Naive RAG（ベクトル DB に載せて一括検索）ではなく、**Skill を通じてファイルを能動的に読み書きする**形です。

---

## 10. 動かしてみた結果

**見る指標**：診断正答率、`global_lessons` の件数、`global-lessons` Skill の呼び出し有無。

### 10-1. 訓練症例（15件）を実行

正解 9 / 15（60%）。誤診6件のうち半数は「逆流性食道炎」対「胃食道逆流症」のような同義語・表記ゆれが原因で、臨床的にはほぼ正解でした。誤診のたびに `global_lessons.json` へ教訓が1件ずつ追記され、実行後は6件蓄積されていました。

### 10-2. 教訓あり/なしを切り替えて比較する

教訓が実際に診断へ効いているかを確かめるため、CLI に `--lessons on|off` を用意し、医師 Agent が `global-lessons` Skill を使えるかどうかを切り替えて同じ症例を実行しました。

**訓練症例で再実行した例（患者は同一・症状も同一）**

| モード | 診断 | 正誤 |
|---|---|---|
| 教訓あり | 自然気胸 | ○ |
| 教訓なし | 胸膜炎 | ✗ |

**未見のテスト症例（教訓のもとになった症例と同じ疾患だが、症状の書き方は変えたもの）**

| 患者 | 正解 | 教訓あり | 教訓なし |
|---|---|---|---|
| テスト症例A | 急性心筋梗塞 | ○ 急性心筋梗塞 | ✗ 急性冠症候群 |
| テスト症例B | 尿管結石 | ○ 尿管結石 | ✗ 尿路結石 |

教訓ありのときは正しい診断名にたどり着き、教訓なしでは臨床的には近いが異なる診断に落ち着く、という差がはっきり出ました。同じ疾患の初見の症例に対しても教訓が汎化して効き、診断精度を改善できることを確認できたのが今回の一番の収穫です。

---

## 次へ

続きは **Part 3**（ミニ版から RAG チャットへ — 何が活かせるか）です。

---

## 本 Part の参考

- Part 1 — 論文解説
- `実装検討.txt` — Strands / GraphBuilder / 記憶設計
