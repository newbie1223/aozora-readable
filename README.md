# 青空文庫 Markdown＋LaTeX版

青空文庫の著作権の切れた作品を、作家名・作品名から辿れて章ごとに読める形に変換したリポジトリです。
本文は Markdown（GitHubでそのまま読める）と LaTeX（縦書き・文庫判で組版できる）の両方を収録しています。
著作権のある作品は書誌情報と図書カードへのリンクのみを載せています。

<!-- 収録数と索引リンクは bootstrap / update 実行時に builder がこのファイルを再生成します -->

## 探す

- 作家から: [あ行](index/authors-a.md) / [か行](index/authors-ka.md) / [さ行](index/authors-sa.md) / [た行](index/authors-ta.md) / [な行](index/authors-na.md) / [は行](index/authors-ha.md) / [ま行](index/authors-ma.md) / [や行](index/authors-ya.md) / [ら行](index/authors-ra.md) / [わ行](index/authors-wa.md) / [他](index/authors-other.md)
- 作品名から: [あ行](index/titles-a.md) / [か行](index/titles-ka.md) / [さ行](index/titles-sa.md) / [た行](index/titles-ta.md) / [な行](index/titles-na.md) / [は行](index/titles-ha.md) / [ま行](index/titles-ma.md) / [や行](index/titles-ya.md) / [ら行](index/titles-ra.md) / [わ行](index/titles-wa.md) / [他](index/titles-other.md)
- 分類から: [NDC分類索引](index/ndc.md)
- [最近公開・更新された作品](index/recent.md)

本文の語句は GitHub のコード検索でそのまま検索できます。
機械可読な全作品メタデータは [data/works.json](data/works.json) にあります。

## 読み方・使い方

- 各作品の `works/<作品ID>/README.md` が作品トップです。書誌情報と目次があります
- Markdown本文は章ごとに分割され、段落アンカー `#p0001` で特定段落へ直接リンクできます
- LaTeX版は `works/<作品ID>/main.tex` を `lualatex` でコンパイルすると縦書き文庫判PDFになります
  （GitHub Actions の pdf ワークフローでも作品ID指定で生成できます）

## 出典・権利

- 本文・書誌情報の出典: [青空文庫](https://www.aozora.gr.jp/)
  （書架情報CSVは CC BY 4.0、著作権の切れた作品のファイルは
  [収録ファイルの取り扱い規準](https://www.aozora.gr.jp/guide/kijyunn.html) に基づき再配布）
- 原文テキストの取得元: [aozorahack/aozorabunko_text](https://github.com/aozorahack/aozorabunko_text)
- 底本・入力者・校正者などの由来情報は各作品トップに保持しています
- 本リポジトリは青空文庫の公式サービスではありません

## 構築・更新について

生成は `builder/` のスクリプトが行います。詳細は [BUILDER.md](BUILDER.md) を参照してください。
