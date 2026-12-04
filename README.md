# dejong

Claude Code のスキルで株を売買する仕組み。楽天証券の口座 (日本株・米国株) を**半自動**で運用する:
Claude が分析して注文案を出し、人が楽天証券のアプリで発注する。

## 流れ

```
週1回 (週末)          /weekly-research
  候補出し (日米60銘柄) → ニュース・決算を調査 → watchlist.yaml 更新 + 週次レポート

毎営業日 16:30 ごろ    /daily-trade
  prep    前回の注文案の確認 → 口座評価 (円換算) → 判断材料 snapshot.json
  Claude  ルールのシグナル (rules.yaml) を基準に、裁量の見送りを加えて orders.json を書く
  submit  リスクチェック (コード) を通った注文だけ「注文案」にする
  Claude  注文案の表と日次レポートを書いて commit / push

人                    楽天証券で発注 (米国株は当日夜、日本株は翌朝)
  → 約定照会や保有銘柄のスクショを送る → /sync-account で記録を更新

ルールの見直し        /improve-rules
  過去8年の日足で rules.yaml を仮想売買 → 損失トレードを分析 → 改善案を学習期間と検証期間で比較 → 人が了承したら反映
```

売買ルールは3層 (詳しくは `config/strategy.md`):

1. **絶対の上限** (`settings.yaml` の risk) — コードが強制
2. **機械ルール** (`rules.yaml`) — いつ買う・売る・何株。毎日のシグナルとバックテストが同じコード (`trader/rules.py`) を使う
3. **裁量** — Claude はシグナルの見送りと、仮説が崩れたときの売りだけできる

`rules.yaml` には `sleeves` (別枠) も書ける: 決まった銘柄だけに、本体と違う買い方・売り方を当てはめる枠
(例: AI 半導体の押し目買い `entry.mode: dip`)。同時保有の数は枠ごと、現金は本体と共通。
書き方は `rules/candidates/2026-11-10-d1-dip15-trend.yaml`、検証は `reports/rules/2026-11-10-dip.md` (今は採用していない)。

| 担当 | 内容 |
|---|---|
| Claude (スキル) | 銘柄調査、投資仮説、売買判断、レポート、スクショの読み取り |
| `trader/` (コード) | データ取得、指標計算、円換算、**リスク上限の強制**、記録 |
| 人 | 発注、ルール変更の了承 (`strategy.md`・`rules.yaml`・`settings.yaml`)、緊急停止 (`STOP`) |

`trader/risk.py` がコードとして強制する主なルール: 1銘柄25%まで / 買付後に現金5%以上 /
 ウォッチリスト外は買えない / 空売り不可 / 1日5件まで / 理由必須 / 二重発注防止。

## もうひとつの売買システム: surge

`surge/` は、上の仕組みとは別に一から作った集中モメンタム型のシステム (米国の大型株の上位5銘柄に集中、週1回入れ替え)。
「4か月で +20%」を狙うためのもので、リスクは大きい (過去21年の検証で、4か月で +20% 以上は 21%、マイナスは 31%、最大下落 37%)。
ルール・数字・リスクは `surge/README.md`、検証は `reports/surge/2026-11-13-validation.md`、運用は `/surge-trade` スキル。

```bash
python -m surge plan       # 注文案 (土日は週次の入れ替え、平日は高値から -25% の確認だけ)
python -m surge status     # 保有・順位・目標までの進み具合
python -m surge backtest   # 過去21年の仮想売買
```

口座の記録 (`state/`) は共有で、surge は読むだけ (約定の記録は今までどおり `python -m trader record`)。
**2026-11-14 から、実際の口座は surge で運用している (人の決定)。** 定期実行 (火〜金 8:13 JST、土曜 9:45 JST) は、surge-trade の手順を実行する
(daily-trade / weekly-research スキルの冒頭の注記でも surge-trade に切り替えてある)。
上の日次ルーチン (daily-trade) と週次リサーチの注文案は出さない。v3 と候補はフォワードテストで記録を続け、2027年1月下旬に見直す。

## 人がやること (早見表)

| いつ | やること |
|---|---|
| 通知が来たとき | 注文案の表どおりに楽天アプリで発注 (米国株はその夜、日本株は翌朝の寄付き)。平日は「やることがある日」だけ通知が来る |
| 約定したあと | **約定照会のスクショ**を「dejong 定期実行 (日次・週次)」のセッションに送る。総合サマリーのスクショも一緒だと、現金のずれ (為替の推定) もその場で直る |
| 発注しなかったとき | 「やってない」と送る |
| 入金・出金したとき | 「〇円出金した」と送る |
| 止めたいとき | 「止めて」と送る (`STOP` ファイルで全注文案が止まる) |

送る言葉はこれだけでよい。記録のコマンド (`trader fills` など) は Claude が実行する。

## ディレクトリ

```
config/
  settings.yaml   リスク上限・市場 (通貨・売買単位)・broker (manual / paper)
  strategy.md     売買ルールの全体像 (人間が書く)
  rules.yaml      機械ルール (バックテスト対象)
  rules_changelog.md  ルール変更の履歴
  forward.yaml    フォワードテストするルールと開始日
  watchlist.yaml  注目株 (週次で更新、新規買いはここの銘柄のみ)
  universe.yaml   スクリーニング母集団 (日本株30 + 米国株30)
state/
  portfolio.json  記録上の口座 (現金は円、米国株の取得単価はドル)
  trades.csv      注文案・約定・照合の履歴
  equity.csv      日次の総資産
  sync/           楽天の画面から作った照合データ
reports/daily/    日次の snapshot / orders / 結果 / レポート
reports/weekly/   週次の screen / レポート
reports/backtest/ バックテスト結果
reports/rules/    ルール検証のレポート
reports/forward/  フォワードテストの記録 (config/forward.yaml のルール)
rules/candidates/ ルールの改善案
trader/           Python パッケージ
surge/            もうひとつの売買システム (コード・母集団・設定)
reports/surge/    surge の注文案・検証
.claude/skills/   daily-trade, weekly-research, sync-account, improve-rules
```

## コマンド

```bash
pip install -r requirements.txt
python -m trader prep                                  # 日次の準備
python -m trader submit reports/daily/<日付>/orders.json
python -m trader record MSFT sell 1 530.5 --fx 151.2   # 約定を1件記録 (別枠の買いは --sleeve dip を付ける)
python -m trader sync state/sync/<日付>.yaml            # 保有一覧で上書き
python -m trader fills state/fills/<日付>.yaml          # 約定をまとめて記録 (cash_jpy があれば現金も合わせる)
python -m trader cashsync 41234                        # 現金を総合サマリーの預り金に合わせる
python -m trader outstanding                           # 直近の surge の注文案のうち未記録のもの
python -m trader status
python -m trader screen                                 # 週次スクリーニング
python -m trader backtest --years 8                     # 過去データで仮想売買 (学習/検証に分割)
python -m trader backtest --rules rules/candidates/x.yaml --name x
python -m trader yearly config/rules.yaml rules/candidates/x.yaml --name y   # 暦年ごとに比較 (指数50/50つき)
python -m trader phases config/rules.yaml rules/candidates/x.yaml --name z   # 採用の基準 (12通りの区切り・同じ持ち高の指数)
python -m trader phases config/rules.yaml rules/candidates/x.yaml --until 2018-10-31 --years 23 --name z   # 古い期間だけで確かめる
python -m trader forward                                # 決めた日以降の実データで記録 (フォワードテスト)
python -m pytest -q
```

`settings.yaml` の `broker: paper` にすると、人の発注なしに翌営業日の寄付きで約定させる仮想売買になる。

## 定期実行

Claude Code のルーチン (スケジュール実行) で、日次は火〜金 8:13 JST、週次は土曜 9:45 JST に実行する。
毎回、リポジトリ (dejong) の付いたクラウド環境「dejong」で新しいセッションを立てて実行する (リポジトリの付いていない環境だと push できない)。
米国株だけを扱うので、前の晩の米国の終値が出た後の朝に判定し、その日の夜に発注する。
状態 (`state/`) はリポジトリにしか残らないので、**毎回同じブランチ (main) に push される**ことが前提。

市場データは Yahoo Finance (yfinance) から取るので、実行環境から `query1.finance.yahoo.com` などに通信できる必要がある。
