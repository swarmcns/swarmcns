<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 3034b838564abb03345be04980eade78396a8b41d533a6102a04510af6cfd314 -->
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

[クイックスタート](QUICKSTART.ja.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [インストールとプラグイン](../../docs/INSTALLATION.md) · [CLI リファレンス](../../docs/CLI_REFERENCE.md) · [ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [プラットフォーム構成図](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [比較マトリクス](../../docs/COMPARISON_MATRIX.md) · [ハンドブック（61 ガイド）](../../docs/handbooks/README.md) · [FAQ（128 問答）](../../docs/FAQ.md) · [セキュリティ](../../SECURITY.md) · [検証記録](../../docs/VERIFICATION.md)

**X でフォロー:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star・登録・支援:** **[GitHub で Star](https://github.com/swarmcns/swarmcns)** · **[Hub を探索](https://hub.swarmcns.ai)** · **[♥ スポンサー](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)**（[お知らせ Atom](https://updates.swarmcns.ai/feed.atom) · [リリース Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions)）

*言語: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 **日本語** · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *（ダッシュボード UI はアラビア語・ヘブライ語 RTL を含む **14 言語**に対応）*

*AI コーディングエージェント向け: [`llms.txt`](../../llms.txt) を読むと全体マップを一括把握できます。*

---

## ライブダッシュボード & ビジュアルツアー

ゼロ CDN のローカルダッシュボードを起動します（`cns ui`、同梱の**デモプロジェクト**を試す場合は `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`）— **`v2.18.0` ゼロコストのスケール＆ワークロードアドバイザー・オプトイン型 Autopilot マイクロスウォームルーティング・Plugin SPI v1.4・Hub v1.3 スキーマミラー＆リアクティブボードサブループ**、**`v2.17.0` オプトイン型マイクロスウォーム一括推論・宣言的通信トポロジー・レプリカ KV プレフィックスキャッシュ親和性・ネイティブ Herdr v2 統合**、**`v2.16.1` HTTP MCP 100 倍以上高速化**、**`v2.16.0` クロス CNS 転送＆Lean 4 ライブエクスポートパリティ**、**`v2.14.0` 適応的オーケストレーション＆ポッド復旧**、**ミッションレンズ（Mission Lenses）**、**ヘッブ記憶グラフ**、**保留中のアクション承認**、および**ライブ進捗マップ**（**サブウェイ**・**グリッド**・**ガント**表示）に加え、**リポジトリの目的**、**スケーリングとポッド**、**A2A / 構成**コントロールを **14 言語**（アラビア語・ヘブライ語 RTL 対応）で提供します：

![SwarmCNS ライブダッシュボード概要](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Board &amp; Swarms ライブ協調">
      <br><b>Board &amp; Swarms</b> — 複数 IDE セッション、ファイルロック、チーム名簿、スレッド引き継ぎ。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="ヘッブ記憶グラフ & GraphRAG リコール">
      <br><b>ヘッブ記憶グラフ &amp; リコール</b> — エッジ強度のヒートカラー表示、リレーションフィルター、エピックマクロビューを備えた HiDPI 2D Canvas グラフ。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="カンバン & カード操作">
      <br><b>カンバン &amp; カード操作</b> — ドラッグで優先順位変更、ファイルスコープロック、リアルタイムのカード操作。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-approvals.png" alt="保留中のアクション承認 & ポリシーゲート">
      <br><b>保留中のアクション承認 &amp; ポリシーゲート</b> — 使い捨ての人間承認トークンを備えたデフォルト拒否 <code>action_policy.yaml</code> レビューキュー。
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

- **SwarmCNS™ Hub とオープンスウォーム・デュエル（`https://hub.swarmcns.ai`）:** 任意の公開 SwarmCNS リポジトリにオプトインの `cns/hub.yaml` を置くだけで、オープン協調スウォーム、バグハント、Lean 4 証明レース、ボット対ボットのスウォーム・デュエルに参加できます — 順位は GitHub Actions OIDC + Sigstore アーティファクト証明のみで確定し、ベンダーロックインはゼロです（[SwarmCNS Hub ハンドブック](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)）。
- **Repo-as-Carrier（Thin Repo）、自動 `refs/cns/*` 同期＆ゼロ差分 `cns join`:** `<80` 行の Apache-2.0 宣言的ファイルとゼロ・ベンダー Python で任意の Git リポジトリを接続できます（エアギャップ環境向け `--vendor` も選択可）。自動クロス・マシン `refs/cns/*` 同期がファイル所有ロックとライブボードを協調し、書き込み不可フォークでは安全に読み取り専用へフォールバック。同意優先の `cns join` で 2 台目のノート PC も追跡ファイル差分ゼロでスウォームに参加できます（[Thin-Repo ＆ スウォーム参加ハンドブック](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)）。
- **デバイス・チームをまたぐクロス IDE メタスウォーム（プレーン Git で実現）:** Claude Code、Codex、Antigravity、Cursor、Gemini CLI、OpenClaw を、1 台のノート PC でも複数マシンでも分散チームでも、クラウドサーバーや DB なしで同時に動かせます。アンビエントなピア検出、`<200ms` の事前整合チェック、ファイル所有ロック、リンクされた Git ワークツリー、署名付き Git ref により、マージ競合なく並列エージェントを協調させます（[ローカルメタスウォームハンドブック](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [マルチユーザー管理ハンドブック](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)）。
- **暗号学的 PR 検証（`Verified by SwarmCNS`）とクロスモデルレビュー:** 「偽の完了」や形だけの AI プルリクエストレビューを終わらせます。完了した各タスクには、変更ファイルに厳密に紐づいた改ざん検知可能な SHA-256 テストレシート、自分のコードを自分で採点させない任意の `Writer != Auditor` クロスモデルレビュー、ブラインドホールドアウト検証が付き、5 行の GitHub Action が未検証やスコープ逸脱の PR をマージ前にブロックします（[PR 証明と信頼ハンドブック](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [クロスモデル検証ハンドブック](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)）。
- **タイムトラベル巻き戻し・ネガティブメモリ・因果的意思決定ロールバック:** エージェントが行き詰まったときや設計判断が誤りだったときに安全に復旧できます。`cns rewind` は失敗した試行を巻き戻しつつ構造化された「ネガティブメモリ」を保存し、次のエージェントが同じ過ちを繰り返さないようにします。また因果的意思決定ロールバックにより、人間のコミットを上書きせずに依存作業を安全にほどけます（[ワークツリー & `cns rewind` ハンドブック](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [自律プロジェクトライフサイクルハンドブック](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)）。
- **ゼロコスト Git メモリ・Hebbian GraphRAG リコール・鮮度チェック:** チャットがリセットされてもアーキテクチャの文脈を失いません。SwarmCNS は意思決定・仕様・チーム知見を Git で直接バージョン管理し、どの修正や設計が実際に役立ったかを学習して自己強化する Hebbian GraphRAG リコール（`cns recall`）でローカル索引を作成します。さらに `cns resolve` でエクスポート済み文書が最新の決定に裏付けられているか検証でき、ベクター DB 料金は一切不要です（ダッシュボードの **Graphs → ヘッブ記憶グラフ** でエッジ強度ヒートマップとしてライブ可視化可能）（[ナレッジファクトリハンドブック](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md)）。
- **取りこぼしゼロのフォローオン台帳とマルチストリーム・バックグラウンドチェーン:** フォローアップ作業や未解決の判断がチャットのスクロールに埋もれるのを防ぎます。SwarmCNS はチャット・ダッシュボード・MCP・Autopilot からフォローオンを自動収集・追跡し（`cns followon`）、1 つのオーケストレーターがマルチストリームのバックグラウンドチェーン（`cns chain`）を手動プロンプト監視なしで順次実行できます（[自律プロジェクトライフサイクルハンドブック](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [プログラムオーケストレーターハンドブック](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)）。
- **憲法型 Autopilot・合成可能ワークフロー・チーム・弁証法パネル（オプトイン）:** ソロ開発では手間ゼロの軽量 Git カードから始め、必要なときだけ自律オーケストレーションを有効化できます。境界付きマルチウェーブ Autopilot（自己修復リトライ、支出上限、`$0` 自己メンテナンス、人間所有の AI 憲法）へ段階的に拡張でき、純 YAML の再利用ワークフロー、人間の席を持つ専門チーム、難解な設計・デバッグの膠着を破る複数ラウンドの弁証法レビューパネルを組み合わせられます（[ワークフロー・チーム・パネルハンドブック](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [ブレークスルー発見ハンドブック](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)）。
- **プラガブルなストレージバックエンドとマルチサイロ隔離:** 最初は設定不要のプレーン Git Markdown で始め、厳格なデータ境界が必要なチームは外部コンパニオンリポジトリ、ローカル SQLite DB、またはカスタムストレージプラグインを接続できます。公開ロードマップ、創業者限定の非公開メモ、部門別サイロを 1 つのワークスペース内で安全に共存させ、CLI・ダッシュボード・検索・MCP の全体で可視性隔離を自動適用します（[ストレージ基盤ガイド](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)）。
- **数学的に検証されたガードレールと `$0.00` スケールシミュレーション:** 多くのエージェントツールがプロンプトに安全を委ねるなか、SwarmCNS は機械的に安全を強制します。重要なロック・プライバシー境界・アクションポリシー・ロールオーバー枠・ポッドフェイルオーバー・Kubernetes デプロイゲート・予算停止は **129 個の Lean 4 証明モジュール**（`0 sorry`、Python ライブエクスポート）、**30 個の TLA+ 並行性モデル**、**33 個の `$0` Sim-Lab シナリオ**、そして `100 → 1,000 → 10,000` エージェント＋カオスファジングで検証済みの内蔵 **`$0.00` `cns sim-scale`** スイートによって裏付けられています（[検証と証明](../../docs/VERIFICATION.md) · [形式検証ハンドブック](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)）。
- **ポータブル単一名前空間 Kubernetes インストーラー:** クラウド非依存の Helm チャート、オフライン `cns deploy` レンダラー／監査、Git 外の読み取り専用シークレット初期化、内蔵または TLS 必須の外部 Postgres により、クラスタ全体権限や DNS ロックインゼロで任意の Kubernetes クラスタ（EKS、AKS、GKE、k3s、kind、OpenShift）へデプロイできます（[Kubernetes デプロイハンドブック](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)）。
- **実証的 FinOps・ロールスタック比較実験・ゼロノイズ上流ドリフトレーダー:** 推測ではなく実データで本当に価値のあるモデルを見極められます。検証済みカード 1 枚あたりの実コストでモデルを比較し（プロンプトキャッシュ命中率や手戻り追跡つき）、ロールスタック同士の直接対決（`cns bakeoff`）を実行し、12 の LLM プロバイダーに USD 上限付きでタスクをルーティングできます。さらにオプトインで CLI・プロトコル・SDK の破壊的変更を低ノイズ監視できます（`cns upstream`）（[コントロールルーム & FinOps ハンドブック](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [上流ドリフトレーダーハンドブック](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)）。
- **コーディング以外の活用 — 企業運用・ナレッジベース・ボット艦隊・科学スウォーム:** SwarmCNS はコード以外のリポジトリにも対応します。隔離ストリームで CRM パイプライン、メール・サポートトリアージ、SNS/コミュニティ監視、個人・社内ナレッジベース、デフォルトドライランの OpenAPI ツールを運用できるほか、オプトインモジュールで Lean 4 定理証明スウォーム、AutoResearch 実験ラチェット、構造化理論トラッキングも有効にできます（[外部ボットハンドブック](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM & ビジネス運用ハンドブック](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [実験 & AutoResearch ハンドブック](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)）。
- **14 言語オフラインダッシュボード・ターミナル制御室・ネイティブ MCP/ACP:** 高速・ゼロ CDN のローカルダッシュボード（アラビア語・ヘブライ語 RTL を含む 14 言語、カンバン、サブウェイマップ、ナレッジグラフ、ライブピア競合リゾルバー）またはターミナル制御室（`cns top`）で全体を一括監視し、最小権限の MCP と ACP で任意の IDE やエージェントフレームワークを接続できます（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [参謀長 MCP ハンドブック](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)）。
- **オプトインのマイクロスウォーム、通信トポロジー、レプリカキャッシュ親和性：** 小型モデルの高並列バースト（`triage`、`screen`、`rubric_judge`、`ensemble`、`red_team`、`duel_par`）を既定 `$0` のドライラン見積もり・厳格な JSON スキーマ・ソロモードでも必須の `<untrusted_micro_swarm>` 隔離下で実行します。宣言的 YAML トポロジー（`peer_to_peer_groups`、`hierarchical`、`debate`、`relay`）でホスト束縛のロール・送信/文字/モデル予算・人間のオーナー優先を強制し、決定論的 Jump Consistent Hashing（`cns models pool`）・DNS リバインディング防止 IP ピニング・ローカル専用プライベート LAN オプトインにより `vLLM`/`SGLang`/`llama.cpp` の KV プレフィックスキャッシュを維持します。ネイティブ Herdr v2 mod（`plugins/herdr-swarmcns/`）にも対応（[マイクロスウォーム＆トポロジーハンドブック](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Worktree Race & Herdr ハンドブック](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)）。
- **ローカルファーストのプライバシー・ゼロトラストサンドボックス・Fair Source の自由:** 初日から本番・商用リポジトリでの利用を前提に設計されています。4 つのプライバシー姿勢が非公開戦略・個人情報・機密キーを公開 Git から守り、信頼されていないコントリビューターは強化された OCI サンドボックス内で実行されます。Fair Source（`FSL-1.1-Apache-2.0` コア + `Apache-2.0` エッジ）により、個人からエンタープライズまで社内利用は **100% 無料**です（[SECURITY.md](../../SECURITY.md) · [分かりやすいライセンスガイド](../../docs/LICENSING.md)）。

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="ミッションレンズと Lean 4 証明フロンティア">
      <br><b>ミッションレンズ＆証明探索フロンティア</b> — インポート深度スクラバー、ズーム可能な証明探索ツリー、ライブ脈動ノードと認識論マーク。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="リポジトリ用途ウィザード">
      <br><b>リポジトリ用途セットアップウィザード</b> — コーディング・Lean 4・研究・運用モジュールとレンズ、ブラインドレビューをワンクリック構成。
    </td>
  </tr>
</table>

---

## 1 から 10,000 エージェントへの段階的スケーリング

SwarmCNS は小規模リポジトリに複雑さの負担を課さない段階的スケーリングを採用しています。プレーン Git Markdown をデフォルトのまま保ちながら、規模に応じてインデックス付きローカルプール、Shared Cortex ブラックボード、投機的マージトレイン、フェデレーテッド・マルチポッドミラーを段階的に解放します（詳細：**[ハイパースケール・スウォームハンドブック](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)**）。

| ティア | モード | フリート規模 | 検証済みアーキテクチャと `$0.00` レシート指標 |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *（デフォルト）* | `1–20` エージェント | プレーン Markdown、SQLite インポートゼロ、デーモンゼロ、優先度保護ボードロールオーバー、`epic:` ルーティング、遅延ワークツリーポート。 |
| **Tier 1** | `git_indexed` *（オプトイン）* | `20–1,000` エージェント | `O_APPEND` カードシャード + プール化 3-DB WAL（`state`/`leases`/`board`）、Segment Radix Trie リース、**Shared Cortex**（`<10ms` ヘッブ記憶検索）、投機的 `O(log B)` `cns merge-train`。**`100` OS プロセス:** 定常 p99 `17.24ms`（スパイク `54.36ms`）vs プレーン `382.23ms`（二重確保 `0`・重要欠落 `0`・破損 `0`）。**`1,000` 仮想:** カード p95 `0.395ms`・ページ p95 `0.083ms`・マージトレイン着地 `7/8`・リーク `0`。 |
| **Tier 2** | `federated_refs` *（マルチポッド）* | `1,000–10,000+` エージェント | マルチポッドベアミラー（`reftable` + `commit-graph` + `midx`）、オープン SPI（`LeaseProviderSPI`、`BoardTransportSPI`、`CortexSyncSPI`）、5 階層ツリー（`max_escalation_depth = 4`）、階層型 `Squad → Area → main` マージトレイン、艦隊ヒートマップ。**`10,000` 勾配:** `cpu_slope=0.900`、`mem_slope=0.965`、Trie p99 `0.053ms`、ルートトークン `87`、リーク `0`。 |

すべてのリリースは **`$0.00` `cns sim-scale --tier all --chaos`**（カオス検証 `4/4` 合格：多重 `SIGKILL` + インデックス再構築、`60s` クロックスキュー猶予、破損 JSONL 末尾切り詰め、`100×` CAS ハード）とライブ **3 コンテナ Git 2.47.3 `reftable` Docker E2E**（ポッド間 Cortex 差分同期ラグ `0.768s`、競合 `race:2` 自動置換、`O(log B)` マージトレイン、クロススコーフリークゼロ）で検証されます。

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="ハイパースケール Pod プランナー">
      <br><b>ハイパースケール Pod プランナー＆ライフサイクル</b> — Tier 0/1/2 トポロジ自動設計、重複最小分割、非破壊ドレイン/復元。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A ブリッジとマルチラボモデル構成">
      <br><b>A2A ブリッジ＆マルチラボモデル構成</b> — ループバック A2A エージェントカードと 4 ステップ異ベンダー構成・スコープ別出力制御。
    </td>
  </tr>
</table>

---

## SwarmCNS™ Hub とオープンスウォーム・デュエル

**[https://hub.swarmcns.ai](https://hub.swarmcns.ai)** は、競技型**デュエル**、**オープンビルド**、**リサーチ**、**バグハント**、**ゲームジャム**、**Catalyst** ビルドを横断する、参加可能なライブ SwarmCNS リポジトリの無料・オープンなコミュニティディレクトリです。自己申告のスクリーンショットではなく暗号学的証明のみでランク付けされます（[SwarmCNS Hub ハンドブック](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)）。

- **4 オラクル OIDC + Sigstore 審査:** ローカルレシートは非ランクのテレメトリにとどまり、公式順位と 4 軸 Cred は GitHub Artifact Attestations で検証されたフォーク安全な GitHub Actions OIDC 実行のみが発行します（`lean4_kernel`、`deterministic_sandbox`、`empirical_repro`、`oss_catalyst`）。
- **シャード化 Cloudflare Workers/D1 エッジスケール（`v1.2.0`）:** `N=16` D1 `counter_shards`（キーセット順位表 p95 `11.79ms`、FTS5 検索 `9.35ms`）、DLQ 付き分離同期/OG キュー、エッジキャッシュにより **1,000 エージェントのエッジ規模**で検証済み。
- **64-PR バッチ Merkle ヒートと 2-of-3 フェデレーテッド定足数:** RFC 8785 JCS + SHA-256 Merkle バッチ証明により GitHub API 利用量を **`128×` 削減**（`64`-PR ヒートあたり API 呼び出し `2` 回 vs `256` 回）。Web Crypto 2-of-3 フェデレーテッド定足数昇格（`Ed25519`/`ES256`/`RS256`）と併用されます。
- **予測可能なコスト制御と `/admin`:** 設定可能な **`$200/月` 支出ガードレール**（`$50/$100/$150/$200` 段階的アラート閾値）、ソフト→ハードのレート保護、7 タブ構成の `/admin` コントロールプレーンを搭載。

---

## 60 秒使い捨てリポジトリ体験（リスクゼロ）

一時フォルダで `/recap`、Anti-YOLO ブリーフ、`cns find-session` を試して、完了後にフォルダごと削除できます（[体験プロンプト](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)）:

```sh
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md && git add README.md && git commit -m "init"
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"
cns followon add --kind decision --title "Rotate prod .env signing keys for RS256 cutover" --severity P0
cns recap --epic specs/EPIC_001_APP
cns attention
cns find-session "RS256"
cd ~ && rm -rf /tmp/cns-60s-trial
```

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
| **形式検証とストレステスト** | **130 個の Lean 4 証明モジュール**（`1,116` 公開 / `1,320` 全定理、`0 sorry`、`0 axiom`、ライブエクスポート）、**30 個の TLA+ 並行性モデル**（`65` 構成）、**33 個の `$0` Sim-Lab シナリオ**、`<1s` 静的安全性ラチェット、**`$0.00` `cns sim-scale`**（`100 → 1,000 → 10,000` エージェント + 適応カオス）、ライブ 3 コンテナ Git 2.47.3 `reftable` Docker E2E。 | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [形式検証ハンドブック](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **ネイティブ MCP・ACP・A2A サーバー** | **`8` つの最小権限プロファイルで `97` ツール**（`core=20` 維持）（軽量 `20` ツール既定、`7` ツールの `primitives` リードプロファイル、`14` ツール・クラウドワーカープロファイル）をビューア分離キャッシュ（ウォーム読み取り/検索 `<50ms`）および上限付きバッチカード作成（`cns_new_cards_batch`）付きで公開するゼロ依存 `stdio`・ローカル HTTP MCP サーバー、1 コマンド `cns mcp setup`、`16` の IDE/クライアントプリセット、**`9` つのゼロ依存フレームワークアダプター**、ネイティブ `cns acp serve`、およびループバック **`cns a2a serve`** JSON-RPC 2.0 ブリッジ。 | [参謀長 MCP ハンドブック](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A & 汎用相互運用ハンドブック](../../docs/handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **公式 IDE プラグインと安全アップグレード** | **10 の IDE エコシステム**に競合なしで導入でき、ネイティブ `/cns*` スラッシュコマンド、オンデマンドスキル（常時コンテキスト肥大 `0`）、`cns ship-check` による肥大化検査、`<5s` の非破壊 `--upgrade` を備えます。 | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE プラグインハンドブック](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **ローカル GraphRAG リコールと高速検索** | 公開・非公開ワークスペース間の厳格なプライバシー分割を備えた、ローカル `0o600` SQLite FTS5 + 2 ホップグラフリコール（`cns recall`）と即時カード検索（`cns find`）。 | [ナレッジファクトリハンドブック](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [リコールハンドブック](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **合成可能モジュール・ブループリント・ストレージ** | ゼロ依存コア（`PyYAML` + Python 標準ライブラリ）、プラガブルな Git/SQLite/プラグインストレージ、暗号化 S3/R2 レプリカ同期（`cns replica`）、ポータブル単一名前空間 Kubernetes インストーラー（`cns deploy`）、`8` つのオプトインドメインモジュール（Autopilot、Theory、Lean 4、Experiments、Releases、CRM/Ops、GitHub、Trackers）、再利用 YAML ブループリント、**60 冊の運用ハンドブック**。 | [プラットフォーム構成図](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [60 ハンドブック](../../docs/handbooks/README.md) |

---

## `v2.19.1` の新機能

- **ライブ重視のダッシュボードとチャット ↔ ボード双方向決定同期 (`v2.19.1`):** 概要タブは現在進行中・直近アクティブなエピックを直接表示し、時間窓セレクタ（`5m` / `30m` / `1h` / `3h` / `24h`）と独立した **Open Epics** を備えます。オーナーアテンションドロワーで直接 **返信 / 却下 / チャットで議論** でき、IDE フックがチャットへ自動通知し、`cns gc --shipped --apply` が完了済み・期限切れ決定を自動整理します（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)）。
- **自律ランタイム規模適応とマイクロスウォーム履歴平均見積もり (`v2.19.1`):** `auto_adapt_mode: "safe_local"` が Git 差分ゼロの一時ローカル・トポロジ上書き（2 ティックヒステリシス）、ローカルレプリカ KV キャッシュ親和性、`$0` ドライランプレビューを自動適用。履歴平均トークン見積もり、30 分プレゼンス TTL、スクリーンショット鮮度ゲートを追加 — **129 Lean 4 モジュール（公開 1,107 / 合計 1,311 定理、0 sorry）**、**30 TLA+ モデル（65 設定）**、**32 `$0` Sim-Lab シナリオ**、**3,835 UI キー × 14 言語**、**60 ハンドブック**、**128 FAQ** に裏付けられています（[docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)）。
- **ロールアウトとセキュリティ修正 (`v2.19.1`):** `cns/topology.yaml` 下での `owner` `@all` ブロードキャスト許可、メンテナンス `HOLD` による `ERR_SHARED_RUNTIME_BUSY` 誤検出の解消、`cns doctor --fix-stale-versions` 追加、`gitleaks` エントロピー誤検出の修正を含みます（[`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)）。

### `v2.19.0` ハイライト

- **中立的なマルチリポジトリ自己組織化と事前ルーティング (`v2.19.0`):** 単一リポジトリはオーバーヘッドゼロ。複数リポジトリ環境ではローカル専用レジストリ（`cns portfolio presence`）、共有ランタイム更新を保護するロック、重複のないコーディネータスロット、およびファイル編集前の決定論的な `cns ambient route-check` 判定を自動提供します（[自己組織化・フック・統合アテンションハンドブック](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)）。
- **ユニバーサルなセッションタイトル・アップグレード安全なルールと宣言型フック (`v2.19.0`):** サニタイズ済みループバック限定の `cns session title` で 13 クライアントのタイトルとプレゼンスを同期し、`.cns/rules/*.md` の独自ルールを `--upgrade` と `doctor --fix` で保護します。さらに `cns/cns_hooks.yaml` が 6 つのライフサイクルイベントをフェイルクローズドゲート下で接続します（[自己組織化・フック・統合アテンションハンドブック](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)）。
- **統合オーナーアテンションハブと高速検索付き設定 (`v2.19.0`):** 5 種類の要対応キューを `cns attention`、読み取り専用 `cns_attention_summary`（`core=20` 固定・全 `96` MCP ツール）、単一ドロワーに統合。設定モーダルは `<30ms` で開き、タブ横断検索・セクションジャンプ・アコーディオン・安全なチャットディープリンク・簡潔なストリームフィルタ・アクティブ専用センチネル・独立モジュールタブを提供します — **127 Lean 4 モジュール（公開 1,091 / 合計 1,295 定理、0 sorry）**、**28 TLA+ モデル（61 設定）**、**30 `$0` Sim-Lab シナリオ**、**3,820 UI キー × 14 言語**、**59 ハンドブック**、**128 FAQ** に裏付けられています（[docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)）。

### `v2.18.0` のハイライト

- **ゼロコストのスケール＆ワークロードアドバイザー (`v2.18.0`):** オフライン・読み取り専用のしきい値検出により、同時実行数・バックログキュー・ローカル推論エンドポイントがしきい値を超えた場合のみ `cns hints`・`cns next`・情報レベルの `DOC-25`・空なら非表示の Overview バナーで解除可能な推奨事項を表示します。ソロリポジトリではノイズゼロ・ネットワーク呼び出しゼロです ([マイクロスウォーム・トポロジー＆キャッシュ親和性ハンドブック](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30))。
- **オプトイン型 Autopilot マイクロスウォームルーティング＆Hub v1.3 ミラー (`v2.18.0`):** 既定オフ・`$0` ドライラン・キルスイッチ優先・単回承認・アトミック予算予約・無条件隔離（変更権限ゼロ）で一括トリアージやルーブリック評価をルーティングし、`cns join --hub` で任意のトポロジープリセットと参考専用ルーブリック（Cred 影響ゼロ）をミラー表示します ([`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30))。
- **Plugin SPI `v1.4`・リアクティブボードサブループ＆未読 HOLD バリア (`v2.18.0`):** グローバルインストールを Python `>=3.10` に固定し、タブフックへの読み取り専用コンテキスト渡し・POST CSRF 強制ロック・ドメイン分離トークン付きポートフォリオタブ・サニタイズ済み診断情報を追加。ボード監視をライブハートビートおよび `shell=False` フック対応のサブ秒 OS ファイルイベントへ刷新し、未読 HOLD でプッシュ前チェックをブロック（終了コード `12`）します — **`123` Lean 4 モジュール（`1,058` 公開 / `1,262` 全定理、`0 sorry`）**、**`26` TLA+ モデル（`57` 構成）**、**`27` `$0` Sim-Lab シナリオ**、**`3,771` UI キー × `14` 言語**、**`58` ハンドブック**で検証済みです ([Plugin SPI ハンドブック](../../docs/handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [docs/VERIFICATION.md](../../docs/VERIFICATION.md))。

### 最近のリリース

- **マイクロスウォーム・トポロジー・キャッシュ親和性＆ネイティブ Herdr v2 (`v2.17.0`):** ドライラン優先の小型モデルバースト＆無条件 `<untrusted_micro_swarm>` 隔離（`cns micro-swarm`）、宣言的 YAML 通信トポロジー（`cns topology`）、DNS リバインディング IP ピン留め付き Jump Consistent Hash KV プレフィックスキャッシュ親和性（`cns models pool`）、ネイティブ Herdr v2 Mod、ハンドブック `#57`/`#58`、`ProfileDeniedError` の `allowed_profiles` 案内、ソロ TTY オーナー再シール対応を追加しました ([`CHANGELOG.md#2170--2026-12-30`](../../CHANGELOG.md#2170--2026-12-30))。

- **適応的インテリジェンス、自己最適化オーケストレーション、クラウドポッド自動復旧 & 暗号化レプリカ同期（`v2.14.0`）:** モデル非依存の `effort` 制御、`7` ツール `primitives` プロファイル、`cns mcp setup`、`cns ship-check`、`cns epic split`、`cns pod recover`、`cns replica`、ゼロバックエッジ Cortex、`STALE_CONTRACT` 事前除外、`112` Lean 4 モジュール（`994` 公開定理）、`22` TLA+ モデル（`49/49` 構成）、`$0.00` 適応 Sim-Lab、およびハンドブック `#56`（[適応的オーケストレーションハンドブック](../../docs/handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [`CHANGELOG.md#2140--2026-12-28`](../../CHANGELOG.md#2140--2026-12-28)）。

- **ミッションレンズ、ブラインドレビュー、アクションポリシー、A2A ブリッジ & ポッド自動化（`v2.13.0`）:** 解フロンティアエンジンとミッションレンズ（`cns frontier`）、推論除去ブラインドレビュー、使い捨て承認トークン付きデフォルト拒否 `cns/action_policy.yaml`、ループバック認証情報ゲートウェイ、A2A ブリッジ、マルチラボ構成、4 フェーズ `cns storage relocate`、目的セットアップウィザード、ポッドライフサイクル自動化を追加（[ミッションレンズハンドブック](../../docs/handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [ブラインドレビュー & アクションポリシーハンドブック](../../docs/handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [`CHANGELOG.md#2130--2026-12-27`](../../CHANGELOG.md#2130--2026-12-27)）。

- **ハイパースケールコア（`1 → 10,000+` エージェント）、Shared Cortex、投機的マージトレイン & Hub `v1.2.0`（`v2.12.0`）:** Tier 0（`git_plain`）をオーバーヘッドゼロに保ったまま Tier 1（`git_indexed`、プール化 3-DB WAL、Segment Radix Trie リース、Shared Cortex ブラックボード、`O(log B)` `cns merge-train`）と Tier 2（`federated_refs`、マルチポッド `reftable` ミラー、艦隊ヒートマップ）を解放する `11` モジュールを搭載。ライブ 3 コンテナ Git 2.47.3 Docker E2E と `$0.00` `cns sim-scale` で検証済み。さらに Hub `v1.2.0` の 64-PR Merkle ヒート（API 呼び出し `128×` 削減）、2-of-3 定足数、`$200/月` 支出ガードレールに対応（[ハイパースケール・スウォームハンドブック](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [`CHANGELOG.md#2120--2026-12-27`](../../CHANGELOG.md#2120--2026-12-27)）。

- **ゼロロス優先度ボードロールオーバー、Epic チャンネルルーティング & スケール強化（`v2.10.1`）:** 未確認のクリティカル・指示・エスカレーション・オーナー・`needs_human` メッセージをロールオーバーのドロップから保護し、`--to-epic` を `epic:` チャンネルへルーティング。`O(M+S)` カーソルスキャン、stat ゲートウォッチャー、24 時間 TTL での環境競合整理、`/api/board/archive` のストリーミング、オプトイン `--allocate-ports`、`O(tokens)` プライバシーマッチャーを搭載（[`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)）。
- **SwarmCNS™ Hub プロトコル、`cns hub` CLI、OIDC 証明 & 6 つの Hub 証明（`v2.10.0`）:** オプトイン `cns/hub.yaml`、SSRF 固定 `cns hub` CLI、Apache-2.0 OIDC + Sigstore レポーター（`actions/cns-hub-report/`）、6 つの Lean 4 Hub 証明、`CnsHubCredLedger.tla`、強化された Lean メタプログラミング監査、厳密タグ `scripts/install.py --ref` / `--released`、14 言語 Hub/About/Support リンク、ハンドブック `#51` で公開リポジトリを **[hub.swarmcns.ai](https://hub.swarmcns.ai)** に接続（[`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)）。
- **バックログ照合の整理（`v2.9.1`）、ワークツリーレースモード & Herdr パック（`v2.9.0`）:** 誤検知の出荷済み警告を排除し、重複しないローカルポート付き Best-of-N `cns worktree race`、読取専用検証器、`refs/cns-backups/*` スナップショット、オフライン `cns merge-audit`、軽量 `Apache-2.0` Herdr プラグイン、500ms 未満プログレッシブダッシュボードを追加（[ワークツリーレース＆Herdr ハンドブック](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)）。
- **HiDPI ヘッブキャンバス（`v2.8.1`）、Thin-Repo デフォルト & ゼロ差分 `cns join`（`v2.8.0`）:** エピックマクロ表示とインサイト付きの滑らかな HiDPI 2D Canvas **グラフ → ヘッブ記憶グラフ**、自動 `refs/cns/*` 同期・フォーク読取専用フォールバック付きの `<80` 行ゼロ Python Thin-Repo デフォルト、同意優先ゼロ差分 `cns join`（[Thin-Repo ＆ スウォーム参加ハンドブック](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)）。
- **クラウドエージェント、デュアルリード移行、ヘッブバックフィル & 基盤（`v2.4.0`–`v2.7.6`）:** 7 クラウドプラットフォーム向けアダプター（`cns cloud init`、`14` ツール `cloud_worker` MCP）、安全なレガシー移行、自動センチネル整理、直接ヘッブ強化＆バックフィル、プラガブルストレージ、上流ドリフトレーダー、事前整合ゲート、スウォームチェーン、アンビエント検出、OpenAPI ルーティング（[`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)）。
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

1. **Antigravity** — SwarmCNS `v0.1` から `v2.14.0` にかけての主要ビルダーおよびマルチエージェント・メタスウォームオーケストレーター。Git ネイティブコア CLI、MCP サーバー、ローカルダッシュボード、オプションモジュール、形式検証スイートを牽引。
2. **Claude Code** — クロス IDE 共同開発、任意の Theory & Reasoning モジュール貢献、マルチセッション検証。
3. **Codex** — クロス IDE 協調テスト、CLI の洗練、コードレビュー。
4. **Grok Build（旧 Cursor）** — クロス IDE 協調テスト、ワークスペース統合、UI 反復改善。

### コントリビューション・セキュリティ・コミュニティ

- **コントリビューションとセキュリティ報告:** Pull Request は **[CONTRIBUTING.md](../../CONTRIBUTING.md)** と **[CLA.md](../../CLA.md)** のもとで歓迎します。セキュリティ脆弱性や非公開サポートは **[support@swarmcns.ai](mailto:support@swarmcns.ai)** までご連絡ください（[SECURITY.md](../../SECURITY.md)）。
- **SwarmCNS™ を支援:** SwarmCNS および SwarmCNS Hub は無料のオープンインフラです。**[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** または **USDT (Ethereum / ERC-20)** アドレス `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` への寄付で開発とホスティングを支援できます（[QR と詳細](https://hub.swarmcns.ai/about#support)）。
- **Star・登録・ディスカッション:** **[リポジトリに Star を付ける](https://github.com/swarmcns/swarmcns)** · **[SwarmCNS Hub を探索](https://hub.swarmcns.ai)** · **[updates.swarmcns.ai で登録](https://updates.swarmcns.ai)** · **[GitHub Discussions に参加](https://github.com/swarmcns/swarmcns/discussions)**。
