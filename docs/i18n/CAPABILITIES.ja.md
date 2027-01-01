<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# SwarmCNS™ 機能ディレクトリ

> **🌐 フロントドア言語（8 言語）：** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 [简体中文](./CAPABILITIES.zh-CN.md) · 🇯🇵 **日本語** · 🇰🇷 [한국어](./CAPABILITIES.ko.md) · 🇪🇸 [Español](./CAPABILITIES.es.md) · 🇧🇷 [Português](./CAPABILITIES.pt-BR.md) · 🇩🇪 [Deutsch](./CAPABILITIES.de.md) · 🇫🇷 [Français](./CAPABILITIES.fr.md)
>
> *これら 8 ページは多言語の機能ディレクトリです。対話型 **SwarmCNS ダッシュボード UI** は**設定 → 言語**から **14 言語**（アラビア語・ヘブライ語 RTL を含む）に対応しています。*

SwarmCNS™ のデフォルト構成は極めて軽量です。プレーンな Git ファイルとアトミックなタスクロックのみで動作し、クラウドサーバーやデーモンは一切不要です。以下に示す高度なワークフロー、スケール階層、専門ドメインモジュールはすべてオプトイン方式のため、チームは必要な深さだけを有効にできます。

まずは [README](../../README.md) や[クイックスタート](../../QUICKSTART.md)から始め、用語は[用語集](../VOCABULARY.md)で、よくある質問は [FAQ（129 問答）](../FAQ.md)で確認してください。

## 目次

1. [運用モード クイックルーター](#運用モード-クイックルーター)
2. [ドメイン 1 — 導入と日々のコンテキスト](#ドメイン-1--導入と日々のコンテキスト)
3. [ドメイン 2 — マルチエージェント・スウォーム・Worktree・チーム同期](#ドメイン-2--マルチエージェントスウォームworktreeチーム同期)
4. [ドメイン 3 — 共有メモリ・ナレッジ・課題発見](#ドメイン-3--共有メモリナレッジ課題発見)
5. [ドメイン 4 — オーケストレーション・自律運用・ガバナンス](#ドメイン-4--オーケストレーション自律運用ガバナンス)
6. [ドメイン 5 — 検証・信頼・セキュリティ・プライバシー](#ドメイン-5--検証信頼セキュリティプライバシー)
7. [ドメイン 6 — 可視化・FinOps・人間の監督](#ドメイン-6--可視化finops人間の監督)
8. [ドメイン 7 — スケール・ストレージ・デプロイ・拡張性](#ドメイン-7--スケールストレージデプロイ拡張性)
9. [ドメイン 8 — 連携・エコシステム・運用](#ドメイン-8--連携エコシステム運用)
10. [ドメイン 9 — 科学研究・AutoResearch・Lean 4 証明スウォーム](#ドメイン-9--科学研究autoresearchlean-4-証明スウォーム)
11. [コアリファレンスとガバナンス](#コアリファレンスとガバナンス)

---

## 運用モード クイックルーター

| 運用モード | 代表的な構成 | 対象ユーザー | ここから開始 |
| :--- | :--- | :--- | :--- |
| **1. ソロ・ローカル** | 1 台の PC で 1 つの IDE | 個人開発者 | [ドメイン 1](#ドメイン-1--導入と日々のコンテキスト) · [ドメイン 3](#ドメイン-3--共有メモリナレッジ課題発見) · [ドメイン 6](#ドメイン-6--可視化finops人間の監督) |
| **2. 単一端末でのマルチ IDE** | 1 リポジトリで並列チャット & IDE | パワーユーザー・テックリード | [ドメイン 2](#ドメイン-2--マルチエージェントスウォームworktreeチーム同期) · [ドメイン 4](#ドメイン-4--オーケストレーション自律運用ガバナンス) · [ドメイン 5](#ドメイン-5--検証信頼セキュリティプライバシー) |
| **3. マルチデバイス・分散チーム** | Git 経由の複数メンバー・端末 | 開発チーム・OSS チーム | [ドメイン 2](#ドメイン-2--マルチエージェントスウォームworktreeチーム同期) · [ドメイン 5](#ドメイン-5--検証信頼セキュリティプライバシー) · [ドメイン 8](#ドメイン-8--連携エコシステム運用) |
| **4. リモート 24/7・エンタープライズクラウド** | CI・Kubernetes・カスタムターゲット | 規制対象組織・基盤チーム | [ドメイン 7](#ドメイン-7--スケールストレージデプロイ拡張性) · [ドメイン 8](#ドメイン-8--連携エコシステム運用) · [ドメイン 9](#ドメイン-9--科学研究autoresearchlean-4-証明スウォーム) |

> **エンタープライズ & 調達スナップショット**
>
> - **デフォルトでローカルファースト:** 外部への通信、クラウドサーバー、必須データベース、必須 API キーはすべてゼロです。
> - **Fair Source & 社内利用無料:** コアは `FSL-1.1-Apache-2.0`（2 年後に `Apache-2.0` へ自動変換）。IDE プラグイン・CI Actions・テンプレートは `Apache-2.0` です（[ライセンス](../LICENSING.md)）。
> - **対応プラットフォーム:** macOS・Linux をネイティブサポート。Windows は CLI およびタスクスケジューラのバックグラウンド運用に対応します。
> - **商用ライセンス・セキュリティ窓口:** OEM/ホスティング契約や非公開の脆弱性報告は [support@swarmcns.ai](mailto:support@swarmcns.ai) までご連絡ください（[セキュリティ](../../SECURITY.md)）。

[↑ 目次へ戻る](#目次)

---

## ドメイン 1 — 導入と日々のコンテキスト

- **最小構成のセットアップとリスクゼロ試用:** 4 つの小さな宣言ファイルのみ（同梱 Python ゼロ）で任意の Git リポジトリに接続できます。実プロジェクトに影響を与えない使い捨てフォルダでの試用も可能です。 → [インストールガイド](../INSTALLATION.md) · [Thin-Repo & スウォーム参加ハンドブック](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [60 秒使い捨て試用プロンプト](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [導入プロンプト](../../instructions/GET_STARTED_PROMPT.md) · [ドライラン・プロンプト](../../instructions/DRY_RUN_PROMPT.md)
- **既存リポジトリへの導入と日々の習慣:** 既存のドキュメントやロードマップを改名せずに稼働中のコードベースへ導入でき、スコープ設定・プライバシー・レビューのチェックリストも備えています。 → [既存リポジトリ導入ハンドブック](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [ベストプラクティス・ハンドブック](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [ユーザーガイド](../USER_GUIDE.md)
- **即座に把握できる Human Recap とリスク明示ブリーフ:** 5 セクションの簡潔なブリーフで 15 秒以内にプロジェクトの文脈を再構築し、重要なオーナー判断の影響範囲を明示します。ローカルのクロスセッション検索にも対応しています。 → [Human Recap & Anti-YOLO ブリーフ・ハンドブック](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **エンドツーエンドの導入レシピ:** 高速セットアップ、並列 Worktree、失敗ロールバック、PR 証跡チェック、ビルドリプレイを組み合わせた実践ワークフローを提供します。 → [パワーワークフロー・ハンドブック](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 2 — マルチエージェント・スウォーム・Worktree・チーム同期

- **1 台のマシン上でのマルチ IDE チーム:** アトミックなファイル所有ロック、ライブ引き継ぎボード、停滞検知を使って、Claude Code、Codex、Antigravity、Cursor、Gemini CLI を並列協調させます。 → [ローカル Metaswarm ハンドブック](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **リンク付き Git Worktree と失敗ロールバック記録:** 並列ブランチをリンク付き Worktree にクリーンに分離し、履歴を失わずに失敗試行を巻き戻し、後続エージェントが同じ行き止まりを避けられる構造化メモを残します。 → [Worktree & リワインド・ハンドブック](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Best-of-N Worktree レースとマージ安全性:** 1 つのスナップショットから複数の候補実装を分離ポート付きで競争実行し、マージ結果の潜在的なリグレッションを監査します。Herdr との連携にも対応しています。 → [Worktree レース & Herdr ハンドブック](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **マルチデバイス同期と分散チーム管理:** 中央サーバーなしで隠し Git ref を介してボードとロックを同期し、期限付き招待リンクでメンバーを招待し、PII ゼロの進捗ポータルを公開できます。 → [マルチユーザー Metaswarm 管理ハンドブック](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [コミュニティスウォーム・ポータル・ハンドブック](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **プログラム・マルチリポジトリ監督:** 並列・連鎖するスウォームを統括し、チーム全体で単調な安全上限を強制し、ランタイム衝突なしで複数リポジトリ群を協調させます。 → [プログラム・オーケストレーター・ハンドブック](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [マスター・オーケストレーター・ハンドブック](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [自己組織化・フック・アテンション・ハンドブック](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 3 — 共有メモリ・ナレッジ・課題発見

- **Git ネイティブのナレッジファクトリ:** チームのスキル、ドメインノート、意思決定を、対象コードとひも付けたバージョン管理下の Markdown に保存し、非破壊的な鮮度リマインダーを提供します。 → [ナレッジファクトリ・ハンドブック](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [ナレッジベース & 非コード運用ハンドブック](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **ハイブリッド・ローカルリコールとリアクティブトリガー:** プライバシー分割されたグラフリコールで過去の判断・完了カード・セッションをローカル検索し、ゼロコストの起動トリガーを評価し、ベイクオフ・スコアカードで役割構成を比較できます。 → [リコール・トリガー・ベイクオフ・ハンドブック](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **ブレイクスルー発見と構造化デザインレビュー:** 発散的なアイデア生成、反例探索、複数批評家によるデザインレビューで停滞を打開し、UI・API・システム再設計に適した指針を提供します。 → [ブレイクスルー発見ハンドブック](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [厳密な設計手法ハンドブック](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 4 — オーケストレーション・自律運用・ガバナンス

- **合成可能なワークフロー・チーム・ペルソナ・レビューパネル:** 軽量コアの上に、読み取り専用スペシャリスト、人間の席を含む名前付きエージェントチーム、複数ラウンドの弁証法パネル、純粋 YAML ワークフローを重ねられます。 → [ワークフロー・チーム・ペルソナ・パネル・ハンドブック](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [テンプレート・ブループリント・デッキ・ハンドブック](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot・安全カーネル・人間主権の AI 憲法:** 人間が管理する憲法、予算ペーシング、リアクティブ反射、因果的な判断ロールバック、5 秒キルスイッチに守られながら、ソロ手動モードから境界付きマルチウェーブ自動化へ安全に段階移行できます。 → [自律プロジェクト・ライフサイクル・ハンドブック](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot・反射・ACP ハンドブック](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **適応型オーケストレーションと軽量エージェントバースト:** 作業量と手順の重さを自動調整し、非信頼隔離タグ付きの小モデルバーストをドライラン優先で実行します。YAML トポロジで騒がしいボードを整理し、ローカル KV キャッシュを温存します。 → [適応型オーケストレーション & メタ認知ハンドブック](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [マイクロスウォーム・トポロジ・キャッシュ親和性ハンドブック](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **較正済み意思決定とルール衛生チェック:** 決定論的なハードゲートにオプションのゼロ出力トークン意味チェック（シャドーモード）を組み合わせ、エージェント衝突前にリポジトリと個人のルール競合を静的検査します。 → [較正済み意思決定 SPI ハンドブック](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [ルール & 競合リンター・ハンドブック](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 5 — 検証・信頼・セキュリティ・プライバシー

- **暗号学的 PR 証跡とクロスモデル検証:** 完了作業を所有ファイルに紐づく SHA-256 テストレシートと結びつけ、未検証の PR を CI で遮断します。独立したモデルファミリーを要求し、モデルが自身の編集を採点することを防ぎます。 → [PR 証跡パケット & 信頼ハンドブック](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [クロスモデル検証 & スケプティック・ハンドブック](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **ブラインドレビュー・操作承認・認証情報分離:** レビュー時のアンカリング文脈を除去し、機密操作をデフォルト拒否の単回承認ゲートで保護し、API 認証情報をループバックプロキシ内に隔離します。 → [ブラインドレビュー & 操作ポリシー・ハンドブック](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **品質ゲート・リモートリース・Fork 安全性:** オプトインの計画/QA ゲート、隔離された読み取り専用レビュアーサンドボックス、マシン横断の Git リース、外部コントリビューター向けの安全フローを追加できます。 → [品質ゲート・リモートリース・Fork モード・ハンドブック](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **形式保証とセキュリティモデル:** コアのロック・プライバシー・予算・ルーティング不変条件を、実コードから生成した 132 個の Lean 4 証明モジュール、30 個の TLA+ 並行モデル、静的 CI ラチェット、明確な権限境界で裏付けます。 → [形式検証ハンドブック](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [検証と証明](../VERIFICATION.md) · [セキュリティモデル](../../SECURITY.md) · [エージェント権限](../AGENT_PERMISSIONS.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 6 — 可視化・FinOps・人間の監督

- **ゼロ CDN・14 言語ダッシュボードとミッションレンズ:** ローカルのブラウザで進捗マップ、依存グラフ、ナレッジグラフを監督し、アラビア語・ヘブライ語 RTL や証明/実験専用のミッションレンズを活用できます。 → [ダッシュボードツアー](../DASHBOARD_TOUR.md) · [ミッションレンズ & ビュープラグイン・ハンドブック](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **ターミナル制御室と実証的 FinOps:** ターミナルでアクティブなフリートを監視し、検証済みカードあたりの実コストをプロバイダ別に追跡し、キャッシュヒット率を比較し、厳格な USD 上限付きで 12 プロバイダへルーティングします。 → [ターミナル制御室 & FinOps ハンドブック](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [モデルルーティング & API キー・ハンドブック](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **デモショーケース・衝突ラボ・ゼロコストテストラボ:** リアルな 16 エピックの合成プロジェクトを体験し、マルチプロセスのロック衝突ストレステストを実行し、35 個の決定論的オフラインシナリオをトークンコストゼロで検証できます。 → [デモ & 衝突ラボ・ハンドブック](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [高度テストラボ](../../examples/advanced-test-lab/README.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 7 — スケール・ストレージ・デプロイ・拡張性

- **段階的スケーリング（1 → 10,000+ エージェント）:** デーモン不要のプレーンな Git Markdown から始め、インデックス付きローカルプール、共有メモリ・ブラックボード、投機的マージトレイン、連合型マルチ Pod ミラーへと段階的に拡張できます。 → [ハイパースケール・スウォーム・ハンドブック](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **プラガブルストレージとマルチサイロ隔離:** コンパニオン Git リポジトリのマウント、ローカル SQLite、カスタムストレージバックエンドを利用しつつ、CLI・UI・検索・MCP 全体で公開/非公開スコープを厳格に分離します。 → [ストレージ基盤 SPI ハンドブック](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **クラウドワーカー・サンドボックス・OS バックグラウンドサービス:** 強化された OCI コンテナ内でリモートコーディングエージェントや弾力的な Docker/GPU ワーカーを実行し、macOS・Linux・Windows 向けのオプトイン常駐サービスを有効にできます。 → [クラウドワーカー & サンドボックス・ハンドブック](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [バックグラウンドサービス & 自動起動ハンドブック](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **ポータブル Kubernetes とプラガブルなデプロイ先:** 読み取り専用シークレットマウントを用いた単一ネームスペースで任意の標準 Kubernetes クラスターへデプロイでき、Docker、Railway、Fly.io、Modal、E2B、Cloudflare 用の軽量アダプタも記述できます。 → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Kubernetes ポータブルデプロイ・ハンドブック](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **カスタムモジュールとアウトオブツリー・プラグイン:** オプションのドメインモジュールやインストール可能な Python エントリーポイントプラグイン（Plugin SPI 1.5）で SwarmCNS を拡張し、コアを変更せずに CLI コマンド、スコープ制限付き MCP ツール、ダッシュボードタブを追加できます。 → [Plugin SPI & 外部拡張ハンドブック](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [カスタムモジュール開発ハンドブック](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [オプションモジュール概要](../../modules/README.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 8 — 連携・エコシステム・運用

- **MCP・A2A・ACP と公式 IDE プラグイン:** 8 つの最小権限プロファイルにまたがる 97 個の MCP ツール、ループバック A2A、ACP、19 のオンデマンドスキルを同梱する非競合 IDE プラグインで、16 以上のコーディングクライアントと 9 つのエージェントフレームワークに接続できます。 → [チーフオブスタッフ MCP ハンドブック](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A & 汎用エージェント相互運用ハンドブック](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [IDE プラグイン & GitHub ブリッジ・ハンドブック](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [エージェントフレームワーク・アダプタ](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub と公開スウォーム・デュエル:** 公開の協調スウォームを公開・参加し、検証済みの Swarm Duels でボットをベンチマークし、Fork 安全な OIDC と Sigstore アテステーションのみでランキングを報告できます。 → [SwarmCNS Hub & デュエル・ハンドブック](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **トラッカー・Webhook・隔離インテーク・ドリフト監視:** Jira、Linear、Trello、Notion や可観測性エクスポートからフィルタ済みチケットを取り込み、署名付きアウトバウンド通知を送信し、メールや SNS 投稿を隔離し、上流 CLI/SDK の変更をノイズゼロで監視します。 → [トラッカー & CRM ブリッジ・ハンドブック](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Webhook & 自動化ブリッジ・ハンドブック](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [受信トレイ仕分け & メールブリッジ・ハンドブック](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [上流ドリフトレーダー・ハンドブック](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **リリース・SRE インシデント・プロファイリング・サポート運用:** リリースプレイブックと非難のないポストモーテムを標準化し、読み取り専用の SRE スイープを実行し、コード書き換え前にホットパスをプロファイリングし、公開/非公開の 2 階層サポートキューを運用できます。 → [リリース & ポストモーテム・ハンドブック](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [リリースプレイブック](../RELEASE_PLAYBOOK.md) · [SRE & インシデント運用ハンドブック](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [インシデント & 復旧ランブック](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [ホットパス・プロファイリング & 高速化ハンドブック](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [コミュニティサポート制御プレーン・ハンドブック](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **ビジネス運用・ボットフリート・非コードチーム:** 厳格な PII・境界制御を備えたプライベート Git リポジトリで、CRM パイプライン、パートナー開拓、自律ボットフリートを協調させます。 → [CRM・アウトリーチ・運用ハンドブック](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [自律ボットフリート & 企業運用ハンドブック](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [外部ボット & 自動ストリーム・ハンドブック](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ 目次へ戻る](#目次)

---

## ドメイン 9 — 科学研究・AutoResearch・Lean 4 証明スウォーム

- **科学研究と理論プログラム:** 仮説、型付き推論リンク、陳腐化した前提のアラート、arXiv・Zenodo と連携した文献パイプラインを追跡できます。 → [研究 & 理論ハンドブック](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [OpenResearch & 科学スウォーム・ハンドブック](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **自律最適化と AutoResearch ラチェット:** 機械的オラクルによる最適化ループを ML・数学・記号ベンチマーク上で実行し、グリーディ/ビーム探索と自動リグレッションロールバックを備えます。 → [実験 & AutoResearch ハンドブック](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **大規模 Lean 4 証明スウォーム:** 凍結された命題インターフェースに対し、5〜100 以上の並列エージェントで互いに素なリーフ DAG・不要枝刈り・公理健全性監査を伴う Lean 4 定理証明を協調実行できます。 → [Lean 4 証明スウォーム・ハンドブック](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ 目次へ戻る](#目次)

---

## コアリファレンスとガバナンス

- **コマンドとアーキテクチャ:** [CLI リファレンス](../CLI_REFERENCE.md) · [プラットフォーム構成マップ](../PLATFORM_ARCHITECTURE_MAP.md) · [アーキテクチャ](../ARCHITECTURE.md) · [比較マトリクス](../COMPARISON_MATRIX.md) · [ドキュメントスタイルガイド](../DOCS_STYLE_GUIDE.md)
- **カタログとエージェント向けコンテキスト:** [全 62 運用ハンドブック](../handbooks/README.md) · [FAQ（129 問答）](../FAQ.md) · [用語集](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **ライセンス・履歴・コントリビュート:** [ライセンスガイド](../LICENSING.md) · [変更履歴](../../CHANGELOG.md) · [コントリビュート](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [来歴情報](../../PROVENANCE.md) · [セキュリティ](../../SECURITY.md)

[↑ 目次へ戻る](#目次)
