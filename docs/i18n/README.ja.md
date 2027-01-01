<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — AI コーディングエージェントのための中枢神経系](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): AI コーディングエージェント向け Git ネイティブ制御プレーン

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**SwarmCNS™ は、AI コーディングエージェントがチャットのリセットで文脈を失ったり、お互いの作業を上書きしたりする問題を防ぎます。ノート PC 1 台の個人開発者から、企業内で常時稼働する数千のエージェントまで対応。** コーディングは AI ツールが行い、SwarmCNS は共有メモリ・ファイルロック・検証済みテスト証跡・人間管理のガードレールを純粋な Git ファイルで調整します。クラウドサーバー不要、データベース不要、個人利用も商用利用も無料です。

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[クイックスタート](../../QUICKSTART.md) · [**機能ディレクトリ**](../../docs/CAPABILITIES.md) · [ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [比較表](../../docs/COMPARISON_MATRIX.md) · [セキュリティ](../../SECURITY.md) · [全 62 ガイド](../../docs/handbooks/README.md)

*言語: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](./README.zh-CN.md) · 🇯🇵 **日本語** · 🇰🇷 [한국어](./README.ko.md) · 🇪🇸 [Español](./README.es.md) · 🇧🇷 [Português](./README.pt-BR.md) · 🇩🇪 [Deutsch](./README.de.md) · 🇫🇷 [Français](./README.fr.md)* *(ダッシュボード UI はアラビア語・ヘブライ語 RTL を含む **14 言語**に対応 · AI エージェントは [`llms.txt`](../../llms.txt) を参照)*

---

![SwarmCNS ローカルリアルタイムダッシュボード概要](../../docs/images/dashboard-overview.png)
*進行中の作業、即座のコンテキスト要約、依存関係マップ、オーナー承認を追跡するゼロ CDN のローカルダッシュボード（`cns ui`）— 詳細は[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md)へ。*

---

## チームや企業が SwarmCNS を採用する理由

AI ベンダーを乗り換えたり、SaaS データベースを構築したり、エンジニアリング組織を単一のプラットフォームに縛り付けたりする必要はありません。1 人の開発者が 60 秒で始められ、同じ純粋な Git ファイルのまま全社規模の制御プレーンへと拡張できます。

| 運用モード | セットアップ | 対象 | 仕組み |
| :--- | :--- | :--- | :--- |
| **1. ソロローカル** | ノート PC 1 台・IDE 1 つ | 個人開発者 | 決定事項・進行中タスク・即座の要約を Git に保存し、チャットをリセットしても文脈が消えません（[クイックスタート](../../QUICKSTART.md)）。 |
| **2. 単一デバイスの複数 IDE** | 1 リポジトリで複数 IDE とチャットを並列稼働 | パワーユーザー・テックリード | Claude Code、Codex、Cursor、Antigravity 間でメモリとアトミックなファイルロックを共有し、並列セッションの衝突を防ぎます（[ローカル Metaswarm](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)）。 |
| **3. 複数デバイス・分散チーム** | Git 経由でチームメンバーと連携 | 開発チーム・OSS チーム | 中央サーバーなしで非表示 Git ref を通じて共有状態を同期。Fork 安全な読み取り専用フォールバックと検証済み PR チェックを備えます（[マルチユーザー管理](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)）。 |
| **4. リモート 24/7・企業クラウド** | CI・Kubernetes・カスタムターゲット | 規制要件のある組織・プラットフォームチーム | プラガブルな DeployTarget SPI を通じて、単一名前空間の Kubernetes や任意の社内クラウド上で常時稼働エージェントを実行します（[DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Kubernetes ガイド](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)）。 |

- **複雑さの増加なしで 1〜10,000+ エージェントへ拡張：** デフォルトは純粋な Git Markdown。大規模化した場合のみ、インデックス付きプール、マージトレイン、フェデレーション型マルチポッドミラーをオプトインできます。
- **ベンダーロックインゼロ：** 8 つの最小権限プロファイルに分かれた 97 個の MCP ツール、ネイティブ ACP、ループバック A2A に対応し、19 個のオンデマンド IDE スキルと Plugin SPI 1.5 を備えます。
- **プロンプト頼みではなく、形式検証された安全性：** コアのロック・プライバシー・フェイルオーバー規則は **132 個の Lean 4 証明モジュール**（公開 `1,131` / 合計 `1,335` 定理、`0 sorry`）、**30 個の TLA+ モデル**（`65` 設定）、そして **`<= 5s` のグローバル緊急停止スイッチ**で裏付けられています（[検証レポート](../../docs/VERIFICATION.md)）。
- **完全な人間主導と社内商用利用の無償提供：** Fair Source（`FSL-1.1-Apache-2.0`、2 年後に自動で `Apache-2.0` に移行。エッジプラグインと CI Actions は `Apache-2.0`）。デフォルトで外部クラウドへの送信は一切なく、承認ゲートは常に人間が保持します（[ライセンス](../../docs/LICENSING.md)）。

*対応ツール: Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · その他すべての MCP / ACP / A2A クライアント。*

---

## クイックスタート（60 秒）

必要なのは **Git** と **Python 3.10+**（`PyYAML`）だけです。一度インストールし、軽量の Thin Repo（宣言的ファイル 4 つのみ、同梱 Python なし）を初期化して、ローカルループバックのダッシュボードを開きます：

```sh
pip install swarmcns
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns ui
```

接続後は、どの AI エージェントにも *"card this in your CNS"* と伝えるか、`/recap` を実行して 15 秒以内にコンテキストを再読み込みできます。[開始プロンプト](../../instructions/GET_STARTED_PROMPT.md)をそのまま貼り付けるか、[ドライランプロンプト](../../instructions/DRY_RUN_PROMPT.md)でコピー上のお試しも可能です。エアギャップ向けの同梱インストール、IDE プラグイン、安全なアップグレード手順は[インストールガイド](../../docs/INSTALLATION.md)をご覧ください。

<details>
<summary><b>60 秒の使い捨てトライアル（リスクゼロ・痕跡を残さず削除可能）</b></summary>

一時フォルダ内で記録、即座の `/recap`、リスクフラグ付きの意思決定ブリーフを試せます（[エージェント用フルプロンプト](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)）。また `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` を実行すると、同梱の合成 **Demo Project** を閲覧できます。

```sh
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md && git add README.md && git commit -m "init"
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"
cns followon add --kind decision --title "Rotate prod .env signing keys" --severity P0
cns recap --epic specs/EPIC_001_APP
cns attention
cns find-session "RS256"
cd ~ && rm -rf /tmp/cns-60s-trial
```

</details>

---

## ライブダッシュボードとビジュアルツアー

ゼロ CDN・14 言語対応のローカルダッシュボードはループバック（`127.0.0.1`）に厳格にバインドされ、`--writable` を指定しない限り読み取り専用で動作します。Kanban、Board & Swarms、オーナー対応事項、FinOps、オーケストレーション、ライトモードは[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md)をご覧ください。

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="即座のヒューマン要約ドロワー">
      <br><b>即座のヒューマン要約ドロワー</b> — 目的・主要決定・未解決事項・次の一手を含む全体文脈を 15 秒以内に再読み込みします。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="依存関係マップとクリティカルパス">
      <br><b>依存関係マップとクリティカルパス</b> — ズーム可能な作業グラフ。アクティブエピックへのフォーカス、クリティカルパス強調表示、リアルタイムミニマップを備えます。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="マルチスケールナレッジグラフ">
      <br><b>ナレッジグラフ（マクロ / メソ / ミクロ）</b> — 仕様・決定・カード・検証証跡をマルチスケールでつなぎます。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="メモリグラフとローカルリコール">
      <br><b>メモリグラフとローカルリコール</b> — 関連付けられたプロジェクト知識、関係フィルタ、運用インサイトをリアルタイムに表示します。
    </td>
  </tr>
</table>

<details>
<summary><b>その他のビュー：ミッションレンズ、セットアップウィザード、スケーリングプランナー、A2A ブリッジ</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="ミッションレンズと証明フロンティア">
      <br><b>ミッションレンズと証明フロンティア</b> — Lean 4 の証明木、実験の進捗、検証マークを追跡します。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="リポジトリ用途セットアップウィザード">
      <br><b>リポジトリ用途セットアップウィザード</b> — コーディング、Lean 4、研究、運用モジュールをワンクリックで最適化します。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="スケーリングとハイパースケールポッドプランナー">
      <br><b>スケーリング・ポッドプランナー</b> — Tier 0/1/2 トポロジの設計と、安全なドレイン・集約操作でエピックを分割します。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A ブリッジとマルチラボモデル">
      <br><b>A2A ブリッジとマルチラボモデル</b> — スコープガードレール付きのループバックエージェントブリッジと、複数ラボ間のモデルプリセットを提供します。
    </td>
  </tr>
</table>

</details>

---

## 解決される問題

- **チャットリセットで進捗が消えない：** 決定事項・進行中タスク・ローカルグラフ記憶が Git に残るため、新しいセッションでも最初からやり直すことなく数秒で全体文脈を復元できます。
- **並列編集が衝突しない：** アトミックなカードロック、明示的なファイル所有権宣言、リンクされた Git worktree により、同時実行中の IDE やエージェントによる上書きを防ぎます。
- **「完了したつもり」がレビューを通過しない：** 完了作業には所有ファイルに紐づく SHA-256 テスト証跡が付与され、オプションでブラインド監査やクロスモデル検証も行えます（[PR 証明ハンドブック](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)）。
- **暴走ループで予算を燃やさない：** ストール監視、リトライブレーカー、厳格な USD 上限、`<= 5s` のグローバル緊急停止スイッチで無駄な消費を未然に止めます。
- **ベンダーロックインが消滅：** 純粋な Git ファイル、オープン SPI、オプトインの[ワークフロー・チーム・ペルソナ・レビューパネル](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)は、あらゆる AI プロバイダーと IDE 間でそのまま持ち運べます。

---

## スケール、形式検証された安全性、SwarmCNS Hub

SwarmCNS はデフォルトで純粋な Git Markdown を維持するため、小規模リポジトリに余計な負荷はかかりません。フリートが拡大したときだけインデックス付きストレージやマルチポッドフェデレーションを有効化できます（[ハイパースケールスウォームハンドブック](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)）。

| ティア | モード | フリート規模 | アーキテクチャ |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(デフォルト)* | `1–20` エージェント | 純粋な Markdown、SQLite インポートなし、デーモンなし、アトミックロック、優先度保持ボード。 |
| **Tier 1** | `git_indexed` *(オプトイン)* | `20–1,000` エージェント | シャーディングされたカード、プール済み WAL DB、高速トライ木リース、共有ブラックボードリコール、投機的マージトレイン。 |
| **Tier 2** | `federated_refs` *(マルチポッド)* | `1,000–10,000+` エージェント | マルチポッドベア Git ミラー、プラガブルなリース・ボード・同期 SPI、階層型マージトレイン、フリートヒートマップ。 |

コアの安全性・ルーティング不変条件は、**132 個の Lean 4 証明モジュール**（公開 `1,131` / 合計 `1,335` 定理、`0 sorry`、Python からライブ出力）、**30 個の TLA+ 並行性モデル**（`65` 設定）、**35 個の `$0` Sim-Lab シナリオ**、**3,947 UI キー × 14 言語**、**62 冊の運用ハンドブック**、**129 件の FAQ** で検証されています（[検証と証明](../../docs/VERIFICATION.md)）。*注：自動 CI ではすべての変更に対して Python と Lean の整合性、静的安全性ラチェット、シミュレーションテストを検証しています。`lake` による完全な Lean コンパイルには Lean 4 ツールチェーンが必要です。*

**[SwarmCNS Hub](https://hub.swarmcns.ai)** で公開協調スウォームや OIDC/Sigstore 検証済み Swarm Duels に参加できます（[Hub ハンドブック](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)）。全モジュール・デプロイターゲット・全 62 ガイドは**[機能ディレクトリ](../../docs/CAPABILITIES.md)**で一覧できます。

---

## 基本 CLI（毎日使う 6 コマンド）

| コマンド | 目的 |
| :--- | :--- |
| `cns join` | クローン済みリポジトリへ同意ベース・差分ゼロで参加し、非表示 Git ref 同期を自動有効化 |
| `cns ready --epic specs/EPIC_001_APP` | 依存関係が解消された作業カード一覧を表示 |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | カードをアトミックにロックし、所有ファイルパスを宣言 |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | 実際のテスト実行から SHA-256 検証証跡を記録 |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | ロックを解放し、作業を完了として記録 |
| `cns recap` | 簡潔な 5 セクションの人間向けコンテキスト要約を 15 秒以内に表示 |

すべてのサブコマンド、Metaswarm ボード操作、サンドボックス検査、MCP サーバーフラグは [CLI リファレンス](../../docs/CLI_REFERENCE.md)をご覧ください。

---

## `v2.20.0` の新機能

- **ポータブル Kubernetes とプラガブル `DeployTarget` SPI（`v2.20.0`）：** フェイルクローズ型セキュリティゲートを備えた Helm/OCI で単一名前空間の `cns-mcp` と関連サービスをデプロイするか、依存ゼロの `DeployTarget` SPI で任意のクラウド・オンプレミス環境を接続できます（[DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)）。
- **人間向け `/recap`・防盲断の意思決定ブリーフ・ダッシュボード UX v2：** 5 セクション構成の `/recap` で 15 秒未満に全コンテキストを復元し、8 つの影響範囲リスクフラグ、`<50ms` のクロスセッション検索（`cns find-session`）、常設フォーカスバー、`<200ms` の SWR 概要、ポートフォリオ自動検出、12 枚の新規ダッシュボードスクリーンショットを追加しました（[ダッシュボードツアー](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)）。
- **較正済み Decisions SPI v1.5・マルチ IDE 安全性・550 万ファイル規模の高性能：** ドメイン中立のクローズド型 `DecisionsEngine`、強化されたマルチ IDE 自己信頼と自動診断、剪定済み SQLite/FTS5 ツリーインデックス（`<300ms` の `tools/list`）、そして新しい[機能ディレクトリ](../../docs/CAPABILITIES.md)を提供します（[`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)）。

全リリース履歴は [CHANGELOG.md](../../CHANGELOG.md) または [updates.swarmcns.ai](https://updates.swarmcns.ai) で確認できます。

---

## Fair Source ライセンス、開発の経緯、コミュニティ

### エンタープライズ & Fair Source ライセンス

- **個人・学術・研究・企業内利用は無料：** コアは **`FSL-1.1-Apache-2.0`**（`Copyright (c) 2026 Nova Spivack`）で提供され、2 年後に自動で **`Apache-2.0`** に移行します（[LICENSE](../../LICENSE) · [ライセンスガイド](../../docs/LICENSING.md)）。
- **`Apache-2.0` エッジコンポーネント：** CI Actions、IDE プラグイン、スキル、ワークフローテンプレートは寛容な **`Apache-2.0`** で提供されます。`<= v1.10.x` の過去リリースは引き続き `AGPL-3.0-only` です。
- **プラットフォーム対応と商用のお問い合わせ：** macOS と Linux にネイティブ対応（Windows は CLI とタスクスケジューラサービスに対応）。商用 OEM/ホスティングライセンスや非公開のセキュリティ報告は **[support@swarmcns.ai](mailto:support@swarmcns.ai)** までご連絡ください（[SECURITY.md](../../SECURITY.md)）。

### SwarmCNS の開発経緯とマルチエージェント来歴

**Nova Spivack** によって開発・保守されている SwarmCNS は、約 1,500 万行のエージェントコードを調整する経験から生まれました。現在は自身のコードベースも複数 IDE による Metaswarm で運用しています：

1. **Antigravity** — `v0.1` から `v2.20.0` までの主要ビルダーおよびマルチエージェント Metaswarm オーケストレーター。
2. **Claude Code** — クロス IDE 共同開発、オプションの Theory モジュール貢献、複数セッション検証。
3. **Codex** — クロス IDE 連携テスト、CLI 洗練、コードレビュー。
4. **Grok Build (formerly Cursor)** — クロス IDE 連携テスト、ワークスペース統合、UI 反復改善。

### コミュニティとスポンサー

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **参加とフォロー：** [GitHub で Star](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [お知らせ Atom](https://updates.swarmcns.ai/feed.atom) · [リリース Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [コントリビュート](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **任意プロジェクト支援：** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · 任意の USDT (ERC-20) チップ：`0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90`（[詳細](https://hub.swarmcns.ai/about#support)）

*AI コーディングエージェント：プラットフォーム全体のワンショットマップは [`llms.txt`](../../llms.txt) をご覧ください。*
