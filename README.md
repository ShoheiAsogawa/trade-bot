# apex-bot — XAUUSD / USDJPY レジーム適応型トレードボット

ADX ベースのレジーム判定で「トレンド追随」と「レンジ平均回帰」を切り替える、
イベント駆動バックテスター+ウォークフォワード検証+MT5 ライブ実行を備えたボットです。

## アーキテクチャ

```
apex_bot/
  config.py       銘柄スペック(スプレッド/スワップ/契約サイズ)・戦略/リスク/リベート設定
  rebate.py       Exness パートナーキャッシュバック(往復コスト vs リベート)の計算
  indicators.py   EMA, ATR, ADX, RSI, Donchian, Bollinger(pandas のみ、TA-Lib 不要)
  strategy.py     レジーム判定 → シグナル生成(確定足のみ使用、ルックアヘッドなし)
  data.py         CSV / MT5 / 合成データ(スモークテスト用)
  backtest.py     イベント駆動バックテスター(コスト・リスクゲート・リベート会計込み)
  walkforward.py  ローリング・ウォークフォワード最適化
  live_mt5.py     MetaTrader5 実行系(デフォルト dry-run、リアル口座は明示フラグ必須)
  __main__.py     CLI
```

## プロファイル

- `--profile scalp`(既定): M5、保有は数分〜1時間(タイムストップ)、固定TP/SL
- `--profile swing`: H1/H4、下記のウォークフォワード検証済みモジュール構成
- `--profile rebate_harvest`: scalp と同じシグナルだが、**モデル上のリベートが往復コスト+スリッページバッファをカバーするときだけ**エントリーするペーパー検証。下記のとおり、既定レートでは 1 本も通らない。

### スキャルプ検証の現状(正直な結論)

Yahoo の実 M5 データ(直近60日)での検証結果:

| 検証 | 結果 |
|---|---|
| M5 順張りブレイク(momo) | 両銘柄で大敗(PF 0.33〜0.56)。5分足のブレイクは戻される |
| XAUUSD M5 フェード+過伸長フィルタ | フルサンプル PF 1.10 / Sharpe 1.5 だが、**ウォークフォワードは不合格**(OOS -13.9%、パラメータ不安定) |
| USDJPY スキャル全 variant(M5/M15、momo/fade/sweep) | **rawスプレッド想定でも全て損失** → シグナル自体にエッジなし。scalp プロファイルでは無効化済み |

結論: 60日分のデータでは検証標本が足りず、**信頼できるスキャルプ設定はまだ確立できていない**。
XAUUSD の fade 設定はデフォルトとして残してあるが未証明。MT5 を導入して数年分の
M1/M5 実データで再検証するのが次の必須ステップ(`--source mt5`)。
なお XAUUSD はコスト比が良好(往復コスト ≈ ATR の8%)でスキャルの土俵には乗る。
USDJPY はコスト比45%で M5 スキャルは構造的に不利。
キャッシュバックを足してもこの結論は変わらない(次節)。

## Exness キャッシュバック(TariTali / パートナーリベート)

CEO 仮説「XAUUSD を Exness でスキャルしてキャッシュバックを刈る」を、**新しいトレードスタックは作らず**既存のコストモデルに載せて検証した。レートは IB ページのスクレイプではなく `config.py` の設定値。自分のパートナーダッシュボードの実額に合わせて更新すること。

口座タイプ:

| `--account-type` | コスト | リベートモデル | 既定値(要検証) |
|---|---|---|---|
| `standard`(既定) | スプレッドのみ。XAUUSD 0.24(既存のユーザー報告値) | スプレッドの割合 | **40%** |
| `pro` | より狭いスプレッド(プレースホルダ 0.13)+手数料ゼロ | スプレッドの割合 | 40% |
| `zero` | 狭いスプレッド(0.03)+往復手数料(プレースホルダ $20/lot) | 1ロットあたり USD | **$8/lot**(手数料より小さくしてある) |

リスク用エクイティはリベートなし(キャッシュバックは後払いが普通)。トレードごとに `pnl`(リベートなし)と `pnl_with_rebate` を併記する。

### ロットあたりの構造(価格が動かなくても)

XAUUSD、契約サイズ 100oz。スリッページは両サイド。

| 口座 | 往復コスト | 内訳 | リベート | ネットコスト | harvest |
|---|---|---|---|---|---|
| Standard | **$34.00** | スプレッド $24 + スリッページ $10 + 手数料 $0 | $9.60 (スプレッドの40%) | **$24.40** | FAIL |
| Pro | $19.00 | スプレッド $13 + スリッページ $6 | $5.20 (40%) | $13.80 | FAIL |
| Zero/Raw | $27.00 | スプレッド $3 + スリッページ $4 + 手数料 $20 | $8.00 /lot | $19.00 | FAIL |

Standard でリベートがスプレッドの40%なら、**スプレッドの約60%($14.40)にスリッページ全額($10)を足した $24.40 が残コスト**。ゼロ和の往復でも必ず負ける。Zero はリベート $8 が手数料 $20 を下回る(プレースホルダ。実額を入れても「リベート ≥ スプレッド+手数料+スリッページ」にならない限り harvest は通らない)。

### `rebate_harvest` は 1 本も通らない

ペーパーモードは「モデル上のリベート ≥ 往復コスト + スリッページバッファ」のときだけエントリーする。既定レートでは Standard / Pro / Zero のいずれでもこの不等式は成立しない。

Yahoo M5 XAUUSD (13628 本、2026-06-22 .. 2026-08-31): **0 trades**。シグナルは 328 本出たが全てスキップ。リベート刈り取り専用ボットは、このコストモデルでは起動しない。

### リベート込み再計測(同じ Yahoo データ、戦略は儲かると主張しない)

フルサンプルとウォークフォワードの両方で、リベートなし / ありを出す。スキャルの「WF 不合格・データ不足」という既存結論は維持する。リベートは損失をやや小さくするだけで符号は変わらない。

XAUUSD scalp M5 フェード(Standard、13628 本):

| | リベートなし | リベート込み |
|---|---|---|
| フルサンプル リターン | **-11.24%** | **-9.14%** |
| トレード数 / PF | 234 / 0.83 | 同左(リベートは損益に加算) |
| リベート合計 | — | $2,104 ($9.60/lot) |
| WF OOS (4 フォールド、train 6000 / test 1800) | +1.78% (Sharpe 0.62、フォールドは -0.5 / -1.5 / +3.3 / +0.5%) | +1.99% |

フルサンプルはリベート込みでも損失。WF の微プラスはこの短い窓のパラメータ選択であり、以前の 60 日サンプルでは OOS **-12.2%** で不合格。標本が足りず、**スキャルが検証済みとは言えない**。リベートは「負けを少し小さくする」以上の効果はない。

XAUUSD swing H4 トレンド(Standard、H1 を H4 にリサンプル、3723 本、2024-04-09 .. 2026-08-31):

| | リベートなし | リベート込み |
|---|---|---|
| フルサンプル リターン | +6.67% | +6.70% |
| リベート合計 | — | $34(ロットが小さくほぼ誤差) |
| WF OOS (6 フォールド、train 1000 / test 400) | +1.13% Sharpe 0.24、3 フォールドは見送り | ほぼ同じ |

スイングは往復が少なく、キャッシュバックは損益にほぼ効かない。エッジ未確立は従来どおり。

Zero 口座で同じ scalp フルサンプルを回すと -11.8%(リベート込み -10.0%)。手数料 $20 に対しリベート $8 なので、Standard より良くはならない。

## 戦略ロジック(swing プロファイル・3モジュール)

| モジュール | エントリー | イグジット |
|---|---|---|
| トレンド | ADX>閾値 かつ EMA20/60 方向の Donchian ブレイク | シャンデリア型 ATR トレール+EMA 逆転 |
| レンジ逆張り | ADX≤閾値 かつ BB±2σ 逸脱+RSI(2) 極値 | ミドルバンド回帰 / RSI 正常化 / タイムストップ |
| 東京レンジ・ブレイクアウト | 東京時間(0–7 UTC)レンジをロンドン時間に終値ブレイク | ストップ=レンジ中央、21 UTC 強制フラット |

実データ(Yahoo H1、約2〜3年)でのモジュール別検証に基づく現在の構成:

- **XAUUSD → H4 トレンドのみ**(H1 はコスト負け、逆張りは金では機能せず)
- **USDJPY → 東京レンジ・ブレイクアウトのみ**(トレンド・BB逆張りは H1/H4 とも一貫して損失)

### ウォークフォワード Out-of-sample 成績(実データ、Exness Standard コスト込み)

| 銘柄・profile | 期間 | リターン | Sharpe | 最大DD | 備考 |
|---|---|---|---|---|---|
| USDJPY swing (東京レンジBO) | 約2年 (8フォールド) | **+26.3%** (CAGR 12.7%) | 1.22 | -7.2% | 8フォールド中7つプラス。主力 |
| XAUUSD swing (H4トレンド) | 約1年 (5フォールド) | +0.6% | 0.18 | -2.5% | ほぼ横ばい。エッジ未確立 |
| XAUUSD scalp (M5フェード) | 60日 (4フォールド) | -12.2% | — | — | フルサンプルPF 1.2だがWF不合格。データ不足 |

コスト前提: Exness Standard(手数料ゼロ)、XAUUSD スプレッド 0.24、USDJPY 1.0 pip。
スワップは `config.py` の推定値のまま — 自分の口座の実値に合わせて更新すること。

リスク管理: 1トレード 0.5% 固定リスク(ATR ストップ距離からロット逆算)、
日次 -2% で新規停止、ピーク比 -20% で全停止(サーキットブレーカー)。

コストモデル: スプレッド半分+スリッページを両サイドに適用、ラウンドターン手数料、
オーバーナイトスワップ。ストップは足内タッチで約定(ギャップ時は寄付き)という保守的判定。

## 使い方

```powershell
# バックテスト(合成データでのスモークテスト)
uv run python -m apex_bot backtest

# 実データ: MT5 端末を起動した状態で
uv add MetaTrader5
uv run python -m apex_bot backtest --source mt5 --bars 30000

# または CSV(列: time,open,high,low,close)
uv run python -m apex_bot backtest --csv path\to\XAUUSD_H1.csv --symbols XAUUSD

# ウォークフォワード検証(過学習チェック)
uv run python -m apex_bot walkforward --source mt5

# ライブ(デフォルトは dry-run=シグナルをログするだけ。デモ口座のみ)
uv run python -m apex_bot live
uv run python -m apex_bot live --execute          # デモ口座で実注文
# リアル口座は --allow-real が無いと拒否される。既定のまま実弾は出ない。
```

## リベート込みバックテストの回し方

```powershell
# 構造だけ(市場データ不要)。Standard / Pro / Zero の往復コスト vs リベート
uv run python -m apex_bot rebate --symbols XAUUSD

# XAUUSD scalp: リベートなし/ありの PnL とロットあたりコストを表示
uv run python -m apex_bot backtest --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile scalp --account-type standard

# 同じデータを walk-forward(OOS もリベートなし/あり)
uv run python -m apex_bot walkforward --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile scalp --train-bars 6000 --test-bars 1800

# XAUUSD swing (H1 CSV は H4 にリサンプルされる)
uv run python -m apex_bot backtest    --csv data\XAUUSD_H1.csv --symbols XAUUSD --profile swing
uv run python -m apex_bot walkforward --csv data\XAUUSD_H1.csv --symbols XAUUSD --profile swing --train-bars 1000 --test-bars 400

# ペーパー harvest: 既定レートでは 0 trades と明示される
uv run python -m apex_bot backtest --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile rebate_harvest
uv run python -m apex_bot backtest --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile rebate_harvest --account-type zero

# 自分の IB レートに合わせる(例: Standard 35%、Zero $12/lot)
uv run python -m apex_bot rebate --symbols XAUUSD --account-type standard --rebate-pct 0.35
uv run python -m apex_bot backtest --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile scalp --account-type zero --rebate-usd-per-lot 12

# リベート計算のユニットテスト
uv run python -m unittest discover -s tests
```

## データ取得と研究スクリプト

```powershell
uv run python scripts\fetch_yahoo.py            # H1 実データ更新 (730日)
uv run python scripts\fetch_yahoo.py M5         # M5 実データ更新 (60日が上限)
uv run python scripts\diagnose_usdjpy.py        # モジュール別損益の切り分け
uv run python scripts\test_h4.py                # 時間足比較
uv run python scripts\test_asian_breakout.py    # 東京レンジBOの単体検証
uv run python scripts\check_m5_quality.py       # M5データ品質とコスト/ATR比
uv run python scripts\test_scalp.py             # スキャル variant 掃引 (第1ラウンド)
uv run python scripts\test_scalp3.py            # フェード+過伸長フィルタ (第3ラウンド)
uv run python scripts\test_jpy_rawspread.py     # USDJPY: コストか、シグナルか
```

スキャルプの回し方(例):

```powershell
uv run python -m apex_bot backtest    --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile scalp
uv run python -m apex_bot walkforward --csv data\XAUUSD_M5.csv --symbols XAUUSD --profile scalp --train-bars 6000 --test-bars 1800
uv run python -m apex_bot live --profile scalp        # dry-run、ポーリング30秒
```

## 重要な注意

- **合成データの成績は参考になりません。** 合成データはトレンド持続性が高く
  トレンドフォローに有利すぎます。評価は必ず実データで。
- Yahoo データは XAUUSD の代替として GC=F(金先物)を使用。スプレッドは
  ブローカー実測値に `config.py` で合わせ直すこと。
- ウォークフォワードの Out-of-sample 成績だけを信じること。単一期間の最適化結果は
  ほぼ確実に過学習です。
- ライブ運用はまずデモ口座で数週間。リアル口座は `--allow-real` を付けない限り拒否します。
  `rebate_harvest` も同じ安全装置で、既定は dry-run。実弾取引は有効化していない。
- パートナーリベートのレートは `config.py` の設定であり、IB サイトのスクレイプではない。
  Standard 40%・Zero $8/lot は検証用の既定値。自分の契約で上書きすること。
- 過去の成績は将来の利益を保証しません。投資判断は自己責任で。
  このリポジトリはスキャルもリベート刈りも「検証済みで儲かる」とは言わない。
