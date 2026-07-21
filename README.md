# AI-Loop-Trade002

AutoTrade000 のマルチエージェント・パイプラインを土台に、Loop001 の **Maker → Checker → Validator**（Anthropic）で戦略パラメータを更新するシステムです。

## MVP ゴール

AutoTrade000 パイプライン上で、Maker→Checker→Validator が **AppConfig 戦略パラメータ** を更新できること。

| 項目 | 決定 |
|------|------|
| 骨格 | AutoTrade000（データ・執行・リスク・`dry_run`） |
| ループ | Loop001 機構（Dual-OLS スキーマは不採用） |
| 時間足 | **M30** |
| 銘柄 | **最大 12**（`config/settings.yaml` の `symbols`） |
| 安全 | MVP は `dry_run: true` / paper |
| 保存予定 | 銘柄別 adopted（`state/`）。`settings.yaml` は既定値 |

## Requirements

- Python 3.11+
- MetaTrader 5（FxPro demo 推奨）
- Windows（MT5 Python API）

```bash
pip install -r requirements.txt
```

## Quick Start

```bash
# 1. config/settings.yaml を確認（dry_run: true, primary_timeframe: M30）

# 2. MT5 からデータ同期
python main.py sync

# 3. マルチエージェント・パイプライン（paper）
python main.py run

# 4. ステータス / プレライブチェック
python main.py status
```

## Intelligence Loop (Maker -> Checker -> Validator)

```bash
# 1銘柄最適化（APIキー無しなら grid fallback）
python main.py optimize --symbol "#US30"

# 強制レビュー（劣化時のみ optimize）
python main.py review --symbol "#US30"

# 常駐ループ（M30ポーリング + 週末レビュー） Ctrl+C で停止
python main.py loop

# 単一銘柄 run 時は state/<KEY>/STATE.md の採用パラメータを適用
python main.py run --symbol "#US30"
```

常駐ループの動き:
1. `poll_seconds` ごとに MT5 同期
2. 新しく閉じた M30 バーごとに paper パイプライン実行
3. 土曜 UTC `review_hour_utc` 以降にレビュー（Sharpe 劣化 → Maker/Checker/Validator）
4. 二重起動防止（プロセスロック）

- Maker / Checker: Anthropic（`ANTHROPIC_API_KEY`）
- Validator: Trade002 の `BacktestAgent` + Tier A/B（`evaluate_trial`）
- 採用値は `state/<銘柄>/STATE.md`（`settings.yaml` は既定のまま）
- `trading.profile` は M30 固定のためループ探索対象外

## Project Structure

```
main.py                     # Entry point
config/settings.yaml        # 全パラメータ（12銘柄・M30）
state/                      # 銘柄別 adopted パラメータ（STATE.md / SKILL.md）
src/
  agents/                   # MetaAgent + specialized agents
  intelligence/             # Maker / Checker / Validator / StateStore
  core/                     # config, data_manager
  system/                   # Integration, lifecycle
  execution/                # Cost models, simulator
  trading_log/              # order/fill/metrics
  ops/                      # Production monitoring
scripts/                    # Reports and validation
tests/
```

## Agent Pipeline

```
Data -> Research/Regime -> Signals -> Portfolio -> Evolution
  -> Decision -> CostEstimator -> Risk -> Execution -> Ops
```

## Configuration

- `trading.primary_timeframe: M30`
- `project.max_symbols: 12`（超過すると起動時にエラー）
- `trading.dry_run: true`（ライブ前は変更しない）
- 秘匿情報は `config/settings.local.yaml`（コミットしない）

## Tests

```bash
python -m pytest tests/ -q
```

## Safety

- 既定は **dry_run**（実注文なし）
- RiskAgent の拒否権とサーキットブレーカ
- CostEstimator が net alpha ≤ 0 をブロック

`dry_run: false` にする前に `python main.py status` のチェックリストを通すこと。
