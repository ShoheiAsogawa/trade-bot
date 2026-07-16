# apex-bot — XAUUSD / USDJPY レジーム適応型トレードボット

ADX ベースのレジーム判定で「トレンド追随」と「レンジ平均回帰」を切り替える、
イベント駆動バックテスター+ウォークフォワード検証+MT5 ライブ実行を備えたボットです。

## アーキテクチャ

```
apex_bot/
  config.py       銘柄スペック(スプレッド/スワップ/契約サイズ)・戦略/リスク設定
  indicators.py   EMA, ATR, ADX, RSI, Donchian, Bollinger(pandas のみ、TA-Lib 不要)
  strategy.py     レジーム判定 → シグナル生成(確定足のみ使用、ルックアヘッドなし)
  data.py         CSV / MT5 / 合成データ(スモークテスト用)
  backtest.py     イベント駆動バックテスター(コスト・リスクゲート込み)
  walkforward.py  ローリング・ウォークフォワード最適化
  live_mt5.py     MetaTrader5 実行系(デフォルト dry-run、リアル口座は明示フラグ必須)
  __main__.py     CLI
```

## プロファイル

- `--profile scalp`(既定): M5、保有は数分〜1時間(タイムストップ)、固定TP/SL
- `--profile swing`: H1/H4、下記のウォークフォワード検証済みモジュール構成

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
- 過去の成績は将来の利益を保証しません。投資判断は自己責任で。
