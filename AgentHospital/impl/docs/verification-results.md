# 教訓蓄積・精度検証 結果ログ

impl（Strands + GraphBuilder 小規模再現）での教訓（global_lessons）蓄積が
診断精度に効くかどうかを検証した記録。

## 検証の背景

- 当初の実装は `pre_consult` が毎回無条件に `global_lessons.json` を読み込み、
  Interview の最初のターン入力に強制的に埋め込んでいた（Skill を使わなくても教訓が届く状態）
- 2026-07-03 に設計変更（commit `dc937e7`）: `pre_consult` は患者ID通知のみに縮小し、
  医師 Agent が `global-lessons` Skill を能動的に呼んだときだけ教訓を取得する方式に変更
- 以下の train 実行ログは **設計変更前** の結果（強制注入あり）。設計変更後の再検証はこれから行う

## train（patient_001〜015）実行結果 ※旧設計（強制注入）時点

| 患者 | 診断 | ground_truth | 正誤 |
|---|---|---|---|
| patient_001 | 帯状疱疹 | 帯状疱疹 | ○ |
| patient_002 | インフルエンザ | インフルエンザ | ○ |
| patient_003 | - | - | ○ |
| patient_004 | - | - | ○ |
| patient_005 | 逆流性食道炎 | 胃食道逆流症 | ✗ |
| patient_006 | 急性膀胱炎 | 急性膀胱炎 | ○ |
| patient_007 | 急性胸痛 | 自然気胸 | ✗ |
| patient_008 | 糖尿病 | 2型糖尿病 | ✗ |
| patient_009 | 鉄欠乏性貧血 | 鉄欠乏性貧血 | ○ |
| patient_010 | 急性冠症候群 | 急性心筋梗塞 | ✗ |
| patient_011 | 市中肺炎 | 市中肺炎 | ○ |
| patient_012 | 急性膵炎 | 急性胃炎 | ✗ |
| patient_013 | 過換気症候群 | 過換気症候群 | ○ |
| patient_014 | 尿路結石 | 尿管結石 | ✗ |
| patient_015 | 甲状腺機能亢進症 | 甲状腺機能亢進症 | ○ |

- 正解 9 / 15（60%）
- 誤診6件のうち 005・008・014 は同義語・表記ゆれ起因（`normalize_diagnosis` が未対応）
- 誤診由来の教訓6件が `global_lessons.json` に蓄積（patient_005, 007, 008, 010, 012, 014）
- 誤診由来の偽陽性教訓1件（patient_001、括弧内別名の不一致バグ）は削除済み

## 設計変更後の動作確認（patient_007 再実行）

- 医師 Agent が診断確定直前に `skills(global-lessons)` → `file_read(global_lessons.json)` を
  自発的に呼び出したことを `tool_calls` ログで確認（[interview.py](../src/agent_hospital/nodes/interview.py) の tool_calls 記録機能で検証）
- 診断: `自然気胸`（ground_truth と一致、旧設計時の誤診「急性胸痛」から改善）

## test（patient_016〜020）実行結果 ※新設計（Skillオンデマンド）

実行時点で `global_lessons.json` には train 実行由来の教訓6件（patient_005, 007, 008, 010,
012, 014 由来）が存在していた。空にした状態でのベースライン比較は未実施。

| 患者 | 診断 | ground_truth | 正誤 | global-lessons Skill 呼び出し |
|---|---|---|---|---|
| patient_016 | 麻疹 | 麻疹 | ○ | あり |
| patient_017 | テニス肘 | 外側上顆炎 | ✗ | あり |
| patient_018 | うっ血性心不全 | 心不全 | ✗ | あり |
| patient_019 | 急性副鼻腔炎 | 急性副鼻腔炎 | ○ | あり |
| patient_020 | 肺塞栓症 | 肺塞栓症 | ○ | あり |

- 正解 3 / 5（60%）。train（60%）と同水準
- 全5件で医師 Agent が診断確定前に `global-lessons` Skill を自発的に呼び出したことを確認
  （強制注入なしでも、system_prompt の指示だけで意図通り動作）
- 誤診2件（017・018）はいずれも臨床的にはほぼ正しく、**同義語不一致**が原因
  （017: 「テニス肘」は「外側上顆炎」の一般名／018: 「うっ血性心不全」は「心不全」の別表現）。
  `normalize_diagnosis()` が同義語に非対応という既知の限界が test でも再現した
- この2件の誤診から新たに教訓2件が追加され、`global_lessons.json` は合計8件に増加

## 今後の検証候補

- `global_lessons.json` を空にした状態での test 再実行と比較すれば、教訓の効果をより厳密に
  切り分けられる（未実施。test 5件のみのため統計的有意性は弱いが方向性の参考にはなる）
- `normalize_diagnosis()` に同義語辞書を持たせるなどして、表記ゆれ起因の誤判定を減らす
- 新設計での train 再実行（教訓蓄積が同様に働くかの確認）
