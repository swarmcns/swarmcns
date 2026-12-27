<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: f0197988d4a335bf241c06219f27a822a63c9e181df1af3d3fb3dabb922885ae -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — AI コーディングエージェントの中枢神経系](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Fair Source・Git ネイティブの AI エージェント中枢神経系

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

どの AI エージェントでも *「card this in your CNS」* と話しかけるだけ — **SwarmCNS™ (`CNS`)**（`pip install swarmcns`、CLI: `cns` / `swarmcns`）は、既に利用中の AI エージェントやコーディングツールをチャット、IDE、デバイス、チームをまたいでプレーンな Git ファイルでつなぎます。ソフトウェア開発、科学研究、ビジネス運用、CRM、ナレッジ管理に対応します。モデルと IDE が**頭脳**なら、SwarmCNS はそれらを結ぶ**中枢神経系** — クラウドサーバーなし、データベースなし、必須 API キーなしで、共有**メモリ**、リアルタイム**協調**、`$0` **安全ガードレール**、オプトインの **Autopilot オーケストレーション**をもたらします。

[クイックスタート](QUICKSTART.ja.md) · [インストールとプラグイン](../../docs/INSTALLATION.md) · [CLI リファレンス](../../docs/CLI_REFERENCE.md) · [ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [プラットフォーム構成図](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [比較マトリクス](../../docs/COMPARISON_MATRIX.md) · [ハンドブック（52 ガイド）](../../docs/handbooks/README.md) · [FAQ（116 問答）](../../docs/FAQ.md) · [セキュリティ](../../SECURITY.md) · [検証記録](../../docs/VERIFICATION.md)

**X でフォロー:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star・登録・最新情報:** **[GitHub で Star](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)**（[お知らせ Atom](https://updates.swarmcns.ai/feed.atom) · [リリース Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions)）

*言語: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 **日本語** · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *（ダッシュボード UI はアラビア語・ヘブライ語 RTL を含む **15 言語**に対応）*

*AI コーディングエージェント向け: [`llms.txt`](../../llms.txt) を読むと全体マップを一括把握できます。*

---

## ライブダッシュボード & ビジュアルツアー

ゼロ CDN のローカルダッシュボードを起動します（`cns ui`、同梱の**デモプロジェクト**を試す場合は `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`）：

![SwarmCNS ライブダッシュボード概要](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="カンバン & カード操作">
      <br><b>カンバン &amp; カード操作</b> — ドラッグで優先順位変更、ファイルスコープロック、リアルタイムのカード操作。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="クロス IDE メタスウォームボード & プレゼンス">
      <br><b>クロス IDE メタスウォームボード &amp; プレゼンス</b> — マルチ IDE セッション、予約ロック、スレッド形式の引き継ぎ。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-autopilot.png" alt="オプトイン Autopilot & キルスイッチ">
      <br><b>オプトイン Autopilot &amp; キルスイッチ</b> — 境界付きの自律ウェーブ、予算帯管理、<code>&lt;= 5s</code> グローバル停止。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="ナレッジグラフ & GraphRAG リコール">
      <br><b>ナレッジグラフ &amp; GraphRAG リコール</b> — 意思決定・ドキュメント・コードを結びつけるインタラクティブグラフ。
    </td>
  </tr>
</table>

20 枚以上のスクリーンショットとマルチウィンドウの操作手順は **[ダッシュボードツアー（`docs/DASHBOARD_TOUR.md`）](../../docs/DASHBOARD_TOUR.md)** をご覧ください。

---

## SwarmCNS が必要な理由

Claude Code、Codex、Antigravity、Cursor に内蔵されたエージェントスウォームは一時的で、単一のチャットに閉じ込められています。生物の**中枢神経系**のように、SwarmCNS は 4 つの層であらゆるエージェントとツールをつなぎます — **共有メモリ**（Git でバージョン管理される作業・意思決定・ローカル GraphRAG リコール）、**ライブ神経**（クロス IDE 協調・ファイルロック・外部ボット受信）、**`$0` 安全反射**（人間が所有するルール・ストールブレーカー・`<= 5s` キルスイッチ）、そして**オプトインのオーケストレーション**（必要なときだけ使えるチーム・パネル・Autopilot）。

これらにより、マルチエージェント作業に特有の 7 つの課題を解決します：

- **コンテキスト劣化とセッション健忘:** チャットがリセットされると意思決定や経緯が失われます — SwarmCNS は決定事項・作業履歴・ローカル GraphRAG リコールを Git に保持し、新しいセッションで説明をやり直さずに続行できます。
- **エージェント同士の衝突とブランチドリフト:** 並列セッションが互いのファイルを密かに上書きしてしまいます — アトミックなカード確保、ファイル所有ロック、隔離 Git ワークツリーがマージ競合を未然に防ぎます。
- **「偽の完了」宣言:** テストを実行せずに完了を宣言してしまいます — SwarmCNS は完了タスクを改ざん検知可能なテストレシート、ブラインドホールドアウト検証、任意のクロスモデルレビューに結びつけます。
- **コスト暴走と静かな無限ループ:** 無人エージェントが壊れた修正を繰り返してトークンを浪費します — リトライブレーカー、支出上限、ストール監視が無駄を自動で止めます。
- **クラウドとベンダーロックイン:** ホスト型ファクトリは状態を SaaS 契約の裏に閉じ込めます — SwarmCNS はクラウドサーバーなし・DB なし・必須 API キーなしでプレーンな Git ファイル上にローカル動作します。
- **文脈を持たない外部ボット:** メール、SNS、CRM、サポートボットが共有コンテキストなしに動きます — SwarmCNS は外部受信を隔離されたトリアージストリームへ集約し、きれいに引き継ぎます。
- **人間側のガードレール不足:** 自律ツールには強制停止が必要です — SwarmCNS は人間所有の AI 憲法、厳格なローカルプライバシー境界、`<= 5s` グローバルキルスイッチを強制します。

ホスト型ファクトリや他フレームワークとの横並び比較は **[比較マトリクス（`docs/COMPARISON_MATRIX.md`）](../../docs/COMPARISON_MATRIX.md)** をご覧ください。

---

## 画期的な機能

- **Repo-as-Carrier（Thin Repo）、自動 `refs/cns/*` 同期＆ゼロ差分 `cns join`:** `<80` 行の Apache-2.0 宣言的ファイルとゼロ・ベンダー Python で任意の Git リポジトリを接続できます（エアギャップ環境向け `--vendor` も選択可）。自動クロス・マシン `refs/cns/*` 同期がファイル所有ロックとライブボードを協調し、書き込み不可フォークでは安全に読み取り専用へフォールバック。同意優先の `cns join` で 2 台目のノート PC も追跡ファイル差分ゼロでスウォームに参加できます（[Thin-Repo ＆ スウォーム参加ハンドブック](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)）。
- **デバイス・チームをまたぐクロス IDE メタスウォーム（プレーン Git で実現）:** Claude Code、Codex、Antigravity、Cursor、Gemini CLI、OpenClaw を、1 台のノート PC でも複数マシンでも分散チームでも、クラウドサーバーや DB なしで同時に動かせます。アンビエントなピア検出、`<200ms` の事前整合チェック、ファイル所有ロック、リンクされた Git ワークツリー、署名付き Git ref により、マージ競合なく並列エージェントを協調させます（[ローカルメタスウォームハンドブック](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [マルチユーザー管理ハンドブック](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)）。
- **暗号学的 PR 検証（`Verified by SwarmCNS`）とクロスモデルレビュー:** 「偽の完了」や形だけの AI プルリクエストレビューを終わらせます。完了した各タスクには、変更ファイルに厳密に紐づいた改ざん検知可能な SHA-256 テストレシート、自分のコードを自分で採点させない任意の `Writer != Auditor` クロスモデルレビュー、ブラインドホールドアウト検証が付き、5 行の GitHub Action が未検証やスコープ逸脱の PR をマージ前にブロックします（[PR 証明と信頼ハンドブック](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [クロスモデル検証ハンドブック](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)）。
- **タイムトラベル巻き戻し・ネガティブメモリ・因果的意思決定ロールバック:** エージェントが行き詰まったときや設計判断が誤りだったときに安全に復旧できます。`cns rewind` は失敗した試行を巻き戻しつつ構造化された「ネガティブメモリ」を保存し、次のエージェントが同じ過ちを繰り返さないようにします。また因果的意思決定ロールバックにより、人間のコミットを上書きせずに依存作業を安全にほどけます（[ワークツリー & `cns rewind` ハンドブック](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [自律プロジェクトライフサイクルハンドブック](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)）。
- **ゼロコスト Git メモリ・Hebbian GraphRAG リコール・鮮度チェック:** チャットがリセットされてもアーキテクチャの文脈を失いません。SwarmCNS は意思決定・仕様・チーム知見を Git で直接バージョン管理し、どの修正や設計が実際に役立ったかを学習して自己強化する Hebbian GraphRAG リコール（`cns recall`）でローカル索引を作成します。さらに `cns resolve` でエクスポート済み文書が最新の決定に裏付けられているか検証でき、ベクター DB 料金は一切不要です（ダッシュボードの **Graphs → ヘッブ記憶グラフ** でエッジ強度ヒートマップとしてライブ可視化可能）（[ナレッジファクトリハンドブック](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md)）。
- **取りこぼしゼロのフォローオン台帳とマルチストリーム・バックグラウンドチェーン:** フォローアップ作業や未解決の判断がチャットのスクロールに埋もれるのを防ぎます。SwarmCNS はチャット・ダッシュボード・MCP・Autopilot からフォローオンを自動収集・追跡し（`cns followon`）、1 つのオーケストレーターがマルチストリームのバックグラウンドチェーン（`cns chain`）を手動プロンプト監視なしで順次実行できます（[自律プロジェクトライフサイクルハンドブック](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [プログラムオーケストレーターハンドブック](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)）。
- **憲法型 Autopilot・合成可能ワークフロー・チーム・弁証法パネル（オプトイン）:** ソロ開発では手間ゼロの軽量 Git カードから始め、必要なときだけ自律オーケストレーションを有効化できます。境界付きマルチウェーブ Autopilot（自己修復リトライ、支出上限、`$0` 自己メンテナンス、人間所有の AI 憲法）へ段階的に拡張でき、純 YAML の再利用ワークフロー、人間の席を持つ専門チーム、難解な設計・デバッグの膠着を破る複数ラウンドの弁証法レビューパネルを組み合わせられます（[ワークフロー・チーム・パネルハンドブック](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [ブレークスルー発見ハンドブック](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)）。
- **プラガブルなストレージバックエンドとマルチサイロ隔離:** 最初は設定不要のプレーン Git Markdown で始め、厳格なデータ境界が必要なチームは外部コンパニオンリポジトリ、ローカル SQLite DB、またはカスタムストレージプラグインを接続できます。公開ロードマップ、創業者限定の非公開メモ、部門別サイロを 1 つのワークスペース内で安全に共存させ、CLI・ダッシュボード・検索・MCP の全体で可視性隔離を自動適用します（[ストレージ基盤ガイド](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)）。
- **数学的に検証されたガードレールと `$0` ストレステスト Sim-Lab:** 多くのエージェントツールがプロンプトに安全を委ねるなか、SwarmCNS は機械的に安全を強制します。重要なロック・プライバシー境界・予算停止は機械検査済みの Lean 4 証明、TLA+ 並行性モデル、内蔵の `$0` デジタルツイン Sim-Lab によって裏付けられており、20〜50 エージェント同時実行の負荷テストで確保漏れゼロ・状態破損ゼロ・`<= 5s` グローバルキルスイッチを達成しています（[検証と証明](../../docs/VERIFICATION.md) · [形式検証ハンドブック](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)）。
- **実証的 FinOps・ロールスタック比較実験・ゼロノイズ上流ドリフトレーダー:** 推測ではなく実データで本当に価値のあるモデルを見極められます。検証済みカード 1 枚あたりの実コストでモデルを比較し（プロンプトキャッシュ命中率や手戻り追跡つき）、ロールスタック同士の直接対決（`cns bakeoff`）を実行し、12 の LLM プロバイダーに USD 上限付きでタスクをルーティングできます。さらにオプトインで CLI・プロトコル・SDK の破壊的変更を低ノイズ監視できます（`cns upstream`）（[コントロールルーム & FinOps ハンドブック](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [上流ドリフトレーダーハンドブック](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)）。
- **コーディング以外の活用 — 企業運用・ナレッジベース・ボット艦隊・科学スウォーム:** SwarmCNS はコード以外のリポジトリにも対応します。隔離ストリームで CRM パイプライン、メール・サポートトリアージ、SNS/コミュニティ監視、個人・社内ナレッジベース、デフォルトドライランの OpenAPI ツールを運用できるほか、オプトインモジュールで Lean 4 定理証明スウォーム、AutoResearch 実験ラチェット、構造化理論トラッキングも有効にできます（[外部ボットハンドブック](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM & ビジネス運用ハンドブック](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [実験 & AutoResearch ハンドブック](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)）。
- **14 言語オフラインダッシュボード・ターミナル制御室・ネイティブ MCP/ACP:** 高速・ゼロ CDN のローカルダッシュボード（アラビア語・ヘブライ語 RTL を含む 14 言語、カンバン、サブウェイマップ、ナレッジグラフ、ライブピア競合リゾルバー）またはターミナル制御室（`cns top`）で全体を一括監視し、最小権限の MCP と ACP で任意の IDE やエージェントフレームワークを接続できます（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [参謀長 MCP ハンドブック](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)）。
- **ローカルファーストのプライバシー・ゼロトラストサンドボックス・Fair Source の自由:** 初日から本番・商用リポジトリでの利用を前提に設計されています。4 つのプライバシー姿勢が非公開戦略・個人情報・機密キーを公開 Git から守り、信頼されていないコントリビューターは強化された OCI サンドボックス内で実行されます。Fair Source（`FSL-1.1-Apache-2.0` コア + `Apache-2.0` エッジ）により、個人からエンタープライズまで社内利用は **100% 無料**です（[SECURITY.md](../../SECURITY.md) · [分かりやすいライセンスガイド](../../docs/LICENSING.md)）。

---

## クイックスタート（60 秒）

macOS または Linux 上の **Git** と **Python 3.10+**（`PyYAML`）が必要です。

```sh
# 1. PyPI から SwarmCNS CLI と MCP サーバーをインストール
pip install swarmcns

# 2. Thin-Repo 初期化（<80 行、ベンダー Python ゼロ；エアギャップ環境では --vendor を追加）
cns init --repo .

# 3. エピックを作成し、作業カードを作成・確保・実テスト検証してリリース
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. 2 台目のノート PC: 同意優先・ゼロ差分で参加（自動 refs/cns/* 同期＋フォーク読み取り専用フォールバック）
cns join
cns board tail

# 5. ライブのローカルダッシュボードを起動（ループバック 127.0.0.1 のみ）
cns ui
```

あるいは **[スタートガイドプロンプト](../../instructions/GET_STARTED_PROMPT.md)** を任意のコーディングエージェントに貼り付けてください（まず隔離コピーで試すなら **[ドライランプロンプト](../../instructions/DRY_RUN_PROMPT.md)**）。詳細なセットアップ、IDE プラグイン、安全なアップグレード手順は **[QUICKSTART.ja.md](QUICKSTART.ja.md)** と **[docs/INSTALLATION.md](../../docs/INSTALLATION.md)** をご覧ください。

**対応ツール:** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · その他すべての MCP / ACP クライアント。

---

## SwarmCNS の活用スタイル

**デフォルトは軽量コア** — まずはシンプルな Git カードから始め、プロジェクトに必要なときだけクロスモデルレビュー、専門チーム、ワークフロー、Autopilot を有効にできます：

- **ソロビルダー:** 意思決定・作業履歴・リンク済みワークツリー・`cns rewind` のネガティブメモリを Git に残し、チャットリセットをまたいでも文脈を失いません（[ユーザーガイド](../../docs/USER_GUIDE.md) · [ワークツリー & `cns rewind` ハンドブック](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)）。
- **マルチ IDE メタスウォーム:** アトミックなファイルロック、ライブ引き継ぎボード、ゼロトラストサンドボックスにより、複数のコーディング IDE と並列チャットを 1 つのリポジトリで同時に動かせます（[ローカルメタスウォームハンドブック](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [セキュリティモデル](../../SECURITY.md)）。
- **チーム・ワークフロー・レビューパネル（オプトイン）:** 既製のエージェントチーム、読み取り専用の専門ペルソナ、複数ラウンドの弁証法レビューパネル、純 YAML の再利用ワークフローを追加できます（[ワークフロー・チーム・ペルソナ・パネルハンドブック](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)）。
- **外部ボットハブ（コーディング以外）:** メールブリッジ、SNS ウォッチャー、CRM パイプライン、サポートアラートを隔離されたトリアージキューへ集約し、リポジトリへの直接書き込み権限なしで安全に連携できます（[外部ボットハンドブック](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [受信トレイ & メールブリッジハンドブック](../../docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)）。
- **オプトイン Autopilot と `$0` 自己メンテナンス:** 人間所有の AI 憲法・予算上限・`<= 5s` キルスイッチのもとで自律レベル 0〜5 を安全にステップアップできます — **[アドバンストテストラボ](../../examples/advanced-test-lab/README.md)** なら `$0` オフラインで全機能を試せます（[自律プロジェクトライフサイクルハンドブック](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)）。

### 自律レベルの選び方（レベル 0〜5）

| レベル | モード | 開始コマンド | 主なガードレール |
| :--- | :--- | :--- | :--- |
| **0–1** | **ソロ Git メモリ & ガイド付きキュー** | `cns new` → `claim` → `verify` → `release` | 手間ゼロ、アトミックなファイルロック、SHA-256 テストレシート |
| **2** | **協調スウォーム・チーム・パネル** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | 非重複のファイル所有ロック、読み取り専用レビュアーペルソナ、人間チェックポイント |
| **3–4** | **Autopilot カナリア & 境界付きマルチウェーブ** | `/cns-autopilot dry-run` → `start --once` | 隔離ワークツリー、支出上限、クロスモデル検証、`<= 5s` キルスイッチ |
| **5** | **反射駆動の継続 Autopilot** | `cns reflex eval` + `cns service install` | 人間所有の AI 憲法、意思決定ロールバック、強制的な人間承認境界 |

---

## プラットフォーム機能一覧

| 機能 | SwarmCNS が提供するもの | 詳細 |
| :--- | :--- | :--- |
| **形式検証とストレステスト** | **95 個の Lean 4 証明モジュール**（`795` 公開 / `975` 全定理、`0 sorry`、`0 axiom`）、**15 個の TLA+ 並行性モデル**（`30` 構成）、`<1s` 静的安全性ラチェット、内蔵 `$0` デジタルツイン Sim-Lab（`cns sim-lab`）、確保漏れ・状態破損ゼロの 20〜50 エージェント規模テスト。 | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [形式検証ハンドブック](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **ネイティブ MCP & ACP サーバー** | **`7` つの最小権限プロファイルで `90` ツール**（軽量な `20` ツールがデフォルト、専用の `14` ツール・クラウドワーカープロファイルを追加）を公開するゼロ依存 `stdio`・ローカル HTTP MCP サーバー、`16` の IDE/クライアントプリセット、フレームワーク別レシピ、ネイティブ `cns acp serve`。 | [参謀長 MCP ハンドブック](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [MCP プロファイル](../../docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **公式 IDE プラグインと安全アップグレード** | **10 の IDE エコシステム**に競合なしで導入でき、ネイティブ `/cns*` スラッシュコマンド、オンデマンドスキル（常時コンテキスト肥大 `0`）、`<5s` の非破壊 `--upgrade` を備えます。 | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE プラグインハンドブック](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **ローカル GraphRAG リコールと高速検索** | 公開・非公開ワークスペース間の厳格なプライバシー分割を備えた、ローカル `0o600` SQLite FTS5 + 2 ホップグラフリコール（`cns recall`）と即時カード検索（`cns find`）。 | [ナレッジファクトリハンドブック](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [リコールハンドブック](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **合成可能モジュール・ブループリント・ストレージ** | ゼロ依存コア（`PyYAML` + Python 標準ライブラリ）、プラガブルな Git/SQLite/プラグインストレージ、`8` つのオプトインドメインモジュール（Autopilot、Theory、Lean 4、Experiments、Releases、CRM/Ops、GitHub、Trackers）、再利用 YAML ブループリント、**52 冊の運用ハンドブック**。 | [プラットフォーム構成図](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [52 ハンドブック](../../docs/handbooks/README.md) |

---

## `v2.10.1` の新機能

- **ゼロロスの優先度ボードロールオーバー、Epic チャンネルルーティング、およびスケーリング強化（`v2.10.1`）:** 未確認のクリティカル・指示・エスカレーション・オーナー・`needs_human` メッセージを雑談ロールオーバーやリモート同期でのドロップから保護し、`--to-epic` のマルチエージェント／オフライン投稿を `@all` ではなく `epic:<EPIC_ID>` にルーティングします。また、`O(M+S)` の指示カーソルスキャンと stat ゲート付きボードウォッチャーの追加、設定可能な 24 時間アーカイブ TTL による解決済み環境競合の整理、プライバシーフィルタ適用時の `/api/board/archive` の逆順ストリーミングページネーション化、オプトインの `--allocate-ports` による `6,143` ワークツリーポート上限の解除（レースポートは維持）、巨大なプライベート ID 正規表現の `O(tokens)` `frozenset` マッチャーへの置換を実装しました——小規模なプレーン Git リポジトリではオーバーヘッドゼロです（[`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)）。

- **SwarmCNS™ Hub プロトコル、`cns hub` CLI、OIDC 証明、および 6 つの新形式証明（`v2.10.0`）:** オプトインの `cns/hub.yaml`、SSRF 固定の `cns hub` CLI、Apache-2.0 二段階 OIDC + Sigstore ビルド証明レポーター（`actions/cns-hub-report/`）、6 つの新しい Lean 4 ゲート証明（`#90`–`#95` → `95` モジュール / `795` 公開 / `975` 全定理）、`CnsHubCredLedger.tla`（`#15`）、強化された Lean 4 メタプログラミング監査（`modules/lean/lean_audit.py`）、厳密タグインストール（`scripts/install.py --ref` / `--released`）、14 言語ダッシュボードの **Hub ↗**・**About ↗**・**♥ Support ↗** リンク、およびハンドブック `#51` により、任意の公開リポジトリを **[hub.swarmcns.ai](https://hub.swarmcns.ai)** に接続できます（[SwarmCNS Hub ハンドブック](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)）。

- **`DOC-12` バックログ照合の誤検知解消と有効な `--moved-to` ヒント（`v2.9.1`）:** 汎用タグ・定型 QA/移行語句・明示的に保留された部分引用による `DOC-12` の誤検知を排除し、すべての修正ヒントが有効な `--moved-to <EPIC_ID>/<CARD_ID>` 形式で出力されるようになりました（[`CHANGELOG.md#291--2026-12-26`](../../CHANGELOG.md#291--2026-12-26)）。

- **ワークツリーレースモード、マージ監査、Herdr エコシステムパック（`v2.9.0`）:** 不変のフォークコミットから重複しないローカルホストポート範囲・読取専用検証チェックアウト・`refs/cns-backups/*` 自動スナップショット付きの並列候補ワークツリーを起動し、検証レシート順の比較とアトミック CAS マージを実行できます。オフライン `cns merge-audit`、軽量 `Apache-2.0` Herdr プラグイン、プライバシー対応 `herdr-dagr` JSON エクスポートも追加されました（[ワークツリーレース＆Herdr ハンドブック](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)）。
- **500ms 未満プログレッシブダッシュボード、レース一覧 UI、ヘッブ記憶キャンバス改善:** ライブ `cns ui` が軽量 App Shell と不変アセットキャッシュ、軽量な概要ブートストラップ、タブ別ローディング表示付きバックグラウンド読込、高速化された FinOps 帰属、14 言語対応 **ワークツリーレースとポート** 表示、システム/ダーク/ライトでの `light-dark()` 色解決、マクロ操作、開閉式 **凡例** ポップオーバーに対応しました（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)）。

- **高速 HiDPI Canvas ヘッブ記憶グラフ＆`DOC-05` 静穏化（`v2.8.1`）:** **グラフ → ヘッブ記憶グラフ**が高速 HiDPI 2D Canvas に刷新され、明確な 3 レンズ・エッジ上限・5 関係フィルタ・エピックマクロ表示・3 つのインサイトパネル・過去完了エピックの静かな `INFO` 通知に対応しました（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](../../CHANGELOG.md#281--2026-12-25)）。

- **Thin-Repo デフォルト・自動 `refs/cns/*` 同期・ゼロ差分 `cns join`（`v2.8.0`）:** `cns init` は 4 つの宣言的ファイル（`<80` 行、ベンダー Python ゼロ、`--vendor` は任意）のみを生成し、フォークの読み取り専用フォールバック付き同期および同意優先の `cns join`・`cns board tail` を提供します（[Thin-Repo ＆ スウォーム参加ハンドブック](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)）。

### 最近のリリース

- **自動ワンタイム履歴ヘッブバックフィル＆ `cns recall --backfill-hebbian`（`v2.7.6`）:** 既存リポジトリで過去に完了したエピックの構造引用トレイルを実完了タイムスタンプと厳格な `PRIV-06` / マルチスコープ分離で自動シード。クイックスタートのエピック作成手順と `cns new` のステージ自動推定も改善（[リコールハンドブック](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](../../CHANGELOG.md#276--2026-12-25)）。

- **`cns release --status done` 時の直接ヘッブ引用強化＆オプトイン `cns claim --recall`（`v2.7.5`）:** カード完了時に検証済みの構造引用を直接強化（事前の 15 分以内 `cns recall` 不要、`owns_paths` 除外、`PRIV-06` 隔離・エコーチェンバー防止上限維持）、さらに `cns claim --recall`（`recall.on_claim: true` / MCP `cns_claim(recall=True)`）で関連メモリ表示に対応（[リコールハンドブック](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](../../CHANGELOG.md#275--2026-12-25)）。

- **ダッシュボードにインタラクティブなヘッブ記憶グラフを追加（`v2.7.4`）:** **Graphs → ヘッブ記憶グラフ**でローカル GraphRAG 記憶ネットワークを可視化。ライブのヘッブ強化熱量（90日半減期、`1.0× コールド` → `2.0× 髄鞘化`）、実効重み線幅、**意味リンク + ホット** / **ホット経路のみ** / **全体 + コード重複**レンズ、非破壊リコールクエリ強調、来歴リング、14言語 RTL に完全対応しています（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](../../CHANGELOG.md#274--2026-12-25)）。

- **グローバル IDE 設定向け `DOC-24` スコープ限定・サプライチェーン注意・CI 安定化（`v2.7.3`）:** `cns doctor` のユーザーホーム IDE MCP 検査（`DOC-24`）を SwarmCNS エントリと `cns_mcp_*` トークンに限定し、第三者スキルランキングへの注意喚起と CI テスト安定化を行いました（[`CHANGELOG.md#273--2026-12-22`](../../CHANGELOG.md#273--2026-12-22)）。

- **完了済み自動センチネル整理・メモリ検索・Kanban ガード＆Next Batch（`v2.7.2`）:** 自動センチネル整理、`<10ms` 応答、**メモリ**改称と全画面「カード／仕様／決定を開く」、展開可能な 5 区分 **Next Batch**、Kanban 優先度保護、14 言語 FinOps 料金ヘルプを追加しました（[`CHANGELOG.md#272--2026-12-21`](../../CHANGELOG.md#272--2026-12-21)）。

- **安全なレガシー移行・デュアルリード・機能等価性検証（`v2.7.1`）:** 共有 `_cns/`/`_eos/` リゾルバ、履歴証跡フォルダ保護、旧スキーマ事前検査（`DOC-20`）、移行前後の機能等価性検証を導入しました（[`CHANGELOG.md#271--2026-12-21`](../../CHANGELOG.md#271--2026-12-21)）。

- **7 プラットフォーム対応のユニバーサル・クラウド＆リモートエージェント（`v2.7.0`）:** Antigravity Remote、Claude Code Cloud、Codex Cloud、Cursor Cloud、GitHub Copilot Coding Agent、Devin、OpenHands 向けワンコマンド導入（`cns cloud init`）、最小権限 `cloud_worker` MCP プロファイル（`14` ツール・計 `88`）、`DOC-24` シークレット監査、競合ゼロのクラウド PR、`$0` クラウドシミュレーションを搭載しました（[クラウドワーカー＆サンドボックス・ハンドブック](../../docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)）。

- **FinOps サブスクリプション課金モードと検証改善（`v2.6.3`）:** `api`／`subscription`（`API-equiv est.` 表記）課金表示の切り替え、自己参照検証レシート除外、親リポジトリ設定の即時反映を追加しました（[`CHANGELOG.md#263--2026-12-20`](../../CHANGELOG.md#263--2026-12-20)）。

- **高速ウォームスタートキャッシュ・高精度 FinOps・MCP ガイド更新（`v2.6.2`）:** シングルパスインデックス、プライベート `0o600` ディスクキャッシュ、二次ビューの `ETag`/`304` キャッシュ、プロンプトキャッシュ分母の自己修復、兄弟リポジトリ隔離、`--since-days` フィルタ、未帰属コスト内訳、および [`docs/AGENT_PERMISSIONS.md`](../../docs/AGENT_PERMISSIONS.md) のツール数更新を追加しました（[`CHANGELOG.md#262--2026-12-20`](../../CHANGELOG.md#262--2026-12-20)）。
- **Doctor 安全チェックと設定キャッシュ（`v2.6.1`）:** プッシュやリリース前に未マージのローカル Git ブランチを警告する `DOC-22` と、IDE MCP 設定内の未展開 `~/` パスを検出する `DOC-23`、閲覧者隔離の状態ベース設定キャッシュ、更新済み Sim-Lab テンプレート、公開フロントドア衛生チェックを追加しました（[`CHANGELOG.md#261--2026-12-20`](../../CHANGELOG.md#261--2026-12-20)）。

- **プラガブルなストレージバックエンド・マルチサイロ隔離・ソース鮮度（`v2.6.0`）:** デフォルトは設定不要のプレーン Git のまま、あらゆるワークフローにコンパニオン Git リポジトリ、ローカル SQLite DB、カスタムプラグインをマウント可能に。隔離された可視性、シャード検索、`cns resolve` 鮮度検証、内蔵 `$0` 4 サイロ Sim-Lab、自動 MCP ワークスペース検出、3.5×〜8× のホットパス高速化を含みます（[ストレージ基盤ガイド](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](../../CHANGELOG.md#260--2026-12-19)）。

- **プライバシー・信頼・監査の強化（`v2.5.2`）:** 全カードリンクに対するフェイルクローズのプライバシー検査、実 blob レベルの Git フック、`age` 秘密鍵のマスキング、信頼済み `ssh-keygen` 解決（[`CHANGELOG.md#252--2026-12-18`](../../CHANGELOG.md#252--2026-12-18)）。
- **OpenCode フック・プロンプトキャッシュ分析・バックグラウンドダッシュボードサービス（`v2.5.1`）:** ネイティブ OpenCode ライフサイクルプラグイン、FinOps プロンプトキャッシュ命中率、オプトイン IDE コスト自動取り込み、常駐可能なローカルダッシュボードサービス（[`CHANGELOG.md#251--2026-12-17`](../../CHANGELOG.md#251--2026-12-17)）。
- **オプトイン上流ドリフトレーダー（`v2.5.0`）:** CLI・プロトコル・SDK の破壊的変更を低ノイズで監視し、段階的 Draft PR メンテナンスと週次ライブ SDK カナリアチェックを提供（[`CHANGELOG.md#250--2026-12-16`](../../CHANGELOG.md#250--2026-12-16) · [上流ドリフトレーダーハンドブック](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)）。
- **事前整合ゲート・軽量オンボーディング・フレームワークレシピ（`v2.4.0`–`v2.4.1`）:** 高速なクロスプロジェクト事前チェック（`cns preflight`）、軽量デフォルト構成、重複警告、ソース鮮度スタンプ、ローカル Devcontainer QA、LangGraph / CrewAI / Google ADK / OpenAI Agents SDK レシピ（[`CHANGELOG.md#240--2026-12-16`](../../CHANGELOG.md#240--2026-12-16)）。
- **スウォームチェーン・永続フォローオン・自己強化 GraphRAG（`v2.3.0`–`v2.3.3`）:** マルチストリームのバックグラウンドチェーン（`cns chain`）、取りこぼしゼロのフォローオン追跡（`cns followon`）、統合トリアージバッチ（`cns next`）、下書きとレビュー済みノートの分離、有用性で強化される GraphRAG リコール（[`CHANGELOG.md#230--2026-12-14`](../../CHANGELOG.md#230--2026-12-14)）。
- **アンビエント・マルチチャット検出・OpenAPI ブリッジ・`$0` 自己メンテナンス（`v2.2.0`–`v2.2.4`）:** チャット間の自動重複調整（`cns ambient`）、デフォルトドライランの OpenAPI ツールルーティング（`cns openapi`）、安全な自動整理（`cns housekeep`）、リモート Git リース（[`CHANGELOG.md#223--2026-12-14`](../../CHANGELOG.md#223--2026-12-14)）。
- **最新情報の購読:** **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)** でリリース案内と Atom フィードを購読するか、**[CHANGELOG.md](../../CHANGELOG.md)** で技術履歴の詳細をご覧ください。

---

## 基本 CLI（毎日の 6 コマンド）

| コマンド | 目的 |
| :--- | :--- |
| `cns join` / `cns board tail` | 新規クローンへゼロ差分で参加し、最新のリモートボードメッセージを取得 |
| `cns ready --epic specs/EPIC_001_APP` | 依存関係がすべて満たされた作業カードを一覧表示 |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | カードをアトミックにロックし、担当ファイルパスを宣言 |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | 改ざん検知可能な SHA-256 検証レシートを記録 |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | ロックを解放し、作業を完了としてマーク |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | ローカル GraphRAG メモリを検索、または戦略ブリーフを出力 |
| `cns chain status` / `cns followon list` / `cns doctor` | バックグラウンドチェーン、フォローオン台帳、リポジトリ健全性を確認 |

```sh
# クローンしたリポジトリへゼロ差分で参加し、最新ボードを取得して日常ループを実行
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# マルチストリームチェーン、永続フォローオン、ローカル戦略ブリーフ、任意の上流レーダー
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

全サブコマンド、メタスウォームボード操作、サンドボックス検査、MCP サーバーフラグは **[CLI リファレンス（`docs/CLI_REFERENCE.md`）](../../docs/CLI_REFERENCE.md)** をご覧ください。

---

## Fair Source ライセンス・開発の経緯・コミュニティ

### Fair Source ライセンス（`FSL-1.1-Apache-2.0` コア + `Apache-2.0` エッジ）

- **個人・学術・研究・企業内利用は 100% 無料:** 個人、スタートアップ、エンタープライズを問わず、個人・商用リポジトリで SwarmCNS（`FSL-1.1-Apache-2.0`、`Copyright (c) 2026 Nova Spivack`）を自由に利用でき、2 年後に自動で **`Apache-2.0`** へ移行します（[LICENSE](../../LICENSE) · [分かりやすいライセンスガイド（`docs/LICENSING.md`）](../../docs/LICENSING.md)）。
- **`Apache-2.0` エッジコンポーネント:** リポジトリに触れる CI Actions（`actions/cns-proof-check/`）、IDE プラグイン（`plugins/`）、スキル、CI テンプレート（`examples/ci/`）は **`Apache-2.0`** でライセンスされています。*（過去リリース `<= v1.10.x` は `AGPL-3.0-only` のままです。商用 OEM・ホスティングライセンスは **[support@swarmcns.ai](mailto:support@swarmcns.ai)** までお問い合わせください。）*
- **運用境界:** SwarmCNS はローカルの Git ネイティブ制御プレーンです — 個別のファイル書き込みはクラッシュアトミックであり、複数ファイルにまたがるチェックポイントは協調型の単一ライター更新です。ローカルダッシュボードはループバック（`127.0.0.1` / `localhost` / `::1`）のみにバインドし、`--writable` を指定しない限り読み取り専用で動作します（[アーキテクチャ](../../docs/ARCHITECTURE.md) · [セキュリティモデル](../../SECURITY.md)）。

### 開発の経緯とマルチエージェント来歴

SwarmCNS は Cursor、Claude Code、Codex、Antigravity をまたいで約 **1,500 万行のエージェントコード**を書いてきた実践から生まれ、やがて SwarmCNS 自身を使って自らのコードベース上のマルチ IDE メタスウォームを協調させるまでに育ちました。**Nova Spivack** が作成・保守し、以下のツール群が協働して構築しました：

1. **Antigravity** — SwarmCNS `v0.1` から `v2.10.1` にかけての主要ビルダーおよびマルチエージェント・メタスウォームオーケストレーター。Git ネイティブコア CLI、MCP サーバー、ローカルダッシュボード、オプションモジュール、形式検証スイートを牽引。
2. **Claude Code** — クロス IDE 共同開発、任意の Theory & Reasoning モジュール貢献、マルチセッション検証。
3. **Codex** — クロス IDE 協調テスト、CLI の洗練、コードレビュー。
4. **Grok Build（旧 Cursor）** — クロス IDE 協調テスト、ワークスペース統合、UI 反復改善。

### コントリビューション・セキュリティ・コミュニティ

- **コントリビューションとセキュリティ報告:** Pull Request は **[CONTRIBUTING.md](../../CONTRIBUTING.md)** と **[CLA.md](../../CLA.md)** のもとで歓迎します。セキュリティ脆弱性や非公開サポートは **[support@swarmcns.ai](mailto:support@swarmcns.ai)** までご連絡ください（[SECURITY.md](../../SECURITY.md)）。
- **SwarmCNS™ を支援:** SwarmCNS および SwarmCNS Hub は無料のオープンインフラです。**[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** または **USDT (Ethereum / ERC-20)** アドレス `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` への寄付で開発とホスティングを支援できます（[QR と詳細](https://hub.swarmcns.ai/about#support)）。
- **Star・登録・ディスカッション:** **[リポジトリに Star を付ける](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai で登録](https://updates.swarmcns.ai)** · **[GitHub Discussions に参加](https://github.com/swarmcns/swarmcns/discussions)**。
