# builder の使い方

青空文庫の公式CSVと上流テキスト（aozorahack/aozorabunko_text）から、
索引・作家ページ・作品トップ・Markdown本文・LaTeX本文を生成します。
Python 3.10+、標準ライブラリのみで動きます。

## 構成

```
builder/
  aozora.py    青空文庫形式テキスト → 中間表現 → Markdown / LaTeX
  catalog.py   公式CSVの読み込みと索引・ページ生成
  sync.py      取得・差分検出・異常ガード・CLI
style/aozora.sty   LaTeX共通スタイル（ltjtbook + pxrubrica 前提）
workflows/         GitHub Actions テンプレート（.github/workflows へ手で配置）
tests/             fixture による自動テスト
```

生成物:

```
README.md                    ポータル（builder が再生成）
index/                       作家・作品五十音索引、NDC索引、新着一覧
authors/<人物ID>/README.md   作家ページ
works/<作品ID>/README.md     作品トップ（書誌・目次）
works/<作品ID>/01.md ...     Markdown本文（章分割、約400KB以下）
works/<作品ID>/main.tex      LaTeX作品トップ
works/<作品ID>/chapters/     LaTeX章ファイル
data/works.json              全作品メタデータ
data/manifest.json           差分検出用ハッシュと件数
```

## 権利フィルタ

公式CSVの「作品著作権フラグ」が「なし」の作品だけ本文を生成します。
「あり」の作品は書誌ページと図書カードへのリンクのみです。
上流に本文ファイルがあっても読みません。

## コマンド

```bash
# 単一ファイルの変換確認（Shift_JIS / UTF-8 どちらでも可）
python -m builder.sync convert path/to/text.txt

# 索引のみ再生成
python -m builder.sync index --root .

# 初回全件構築（公式CSVと上流を取得する）
python -m builder.sync bootstrap --root . --cache .cache

# まず100作だけ試す
python -m builder.sync bootstrap --root . --cache .cache --limit 100

# 差分更新（manifest と比較し、変わった作品だけ再生成）
python -m builder.sync update --root . --cache .cache

# ローカルのCSV・上流を使う場合
python -m builder.sync update --root . --csv list_person_all_extended_utf8.csv \
    --upstream /path/to/aozorabunko_text
```

オプション:

- `--no-anchors`: Markdown段落アンカー `<a name="p0001"></a>` を付けない（デフォルトは付ける）
- `--para-labels`: LaTeXに段落ラベル `\label{para:0001}` を付ける（デフォルトは章ラベルのみ）
- `--dry-run`: 変更件数だけ数えて書かない

## 異常ガード

前回の manifest と比べて作品数・本文収録数が 2% 超かつ 50件超減っていたら、
何も書かずに終了コード2で失敗します。上流やCSVの異常で本文が大量に消える事故を防ぐためです。
意図的に減らす場合は `data/manifest.json` を削除してから実行してください。

## GitHub Actions

`workflows/` の3ファイルを `.github/workflows/` に配置してください
（builder の push 権限の都合で、ここにはテンプレートとして置いてあります）。

- `bootstrap.yml`: 手動実行。全件構築してコミット。まず `limit=100` で試すのがおすすめ
- `update.yml`: 週1回（月曜06:23 JST）差分更新＋手動実行
- `pdf.yml`: 作品IDを入力して LuaLaTeX でPDF生成し、artifact で受け取る。
  TeX Live（ltjtbook、pxrubrica、luatexja、haranoaji フォント等）を apt で入れます

## PDFを手元で作る場合

```bash
cd works/000789
lualatex main.tex
lualatex main.tex   # 目次のために2回
```

前提: LuaLaTeX + ltjtbook + pxrubrica（TeX Live の texlive-lang-japanese 等）。
横書きにしたい場合は `main.tex` の `tate` を外して `paper=a5` などに変えてください。

## テスト

```bash
python -m unittest discover -s tests -v
```

fixture（合成テキスト＋CSV断片）で、ルビ・傍点・見出し・字下げ・割注・外字・図版・
未知注記の保持、LaTeXエスケープ、章分割、権利フィルタ、差分更新、異常ガードを検証します。

## 既知の制限

- 図版は画像自体を収録せず、キャプション表示のみ（上流テキストにも画像はない）
- 割注は厳密な二行組みではなく、小さな括弧書きで表現
- 外字は注記内に `U+XXXX` がある場合のみ実文字化。それ以外は説明を表示
- 傍記は LaTeX では `\marginpar` のため、縦書きでの位置は要確認
- 注記の種類は青空文庫形式の代表的なものに対応。未知の注記は
  Markdownでは注記として表示、LaTeXではコメントとして残し、本文は欠落させない
- 全作品の LaTeX コンパイル検証は未実施（pdf ワークフローで作品ごとに確認する想定）
