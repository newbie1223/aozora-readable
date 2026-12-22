"""builder の自動テスト。実行: python -m unittest discover -s tests -v"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from builder import aozora, catalog as catalog_mod, sync

FIXTURES = Path(__file__).parent / "fixtures"


def load_sample() -> aozora.Document:
    text = (FIXTURES / "sample.txt").read_text(encoding="utf-8")
    return aozora.parse_document(text)


def render_all_md(doc, anchors=True):
    chunks = aozora.split_chunks(doc, anchors=anchors)
    return "\n".join(aozora.render_chunk_md(c, doc.title, anchors=anchors,
                                            total=len(chunks))
                     for c in chunks)


def render_all_tex(doc, para_labels=False):
    chunks = aozora.split_chunks(doc)
    return "\n".join(aozora.render_chunk_tex(c, para_labels=para_labels)
                     for c in chunks)


class TestParse(unittest.TestCase):
    def setUp(self):
        self.doc = load_sample()

    def test_header_and_provenance(self):
        self.assertEqual(self.doc.title, "合成テスト作品")
        self.assertEqual(self.doc.author, "テスト太郎")
        prov = "\n".join(self.doc.provenance)
        self.assertIn("底本", prov)
        self.assertIn("入力：テスト入力者", prov)
        self.assertIn("校正：テスト校正者", prov)
        # 由来が本文に混ざっていない
        self.assertNotIn("底本", aozora.document_plain_text(self.doc))

    def test_headings(self):
        headings = [b for b in self.doc.blocks
                    if isinstance(b, aozora.Heading)]
        self.assertEqual([h.level for h in headings], [1, 2, 3])
        self.assertIn("第一章", aozora.inlines_plain_text(headings[0].inlines))
        self.assertIn("第二の見出し",
                      aozora.inlines_plain_text(headings[1].inlines))

    def test_heading_with_indent_prefix(self):
        # 『古事記物語』(001530) のように字下げ注記が見出し前に付く形式
        text = (
            "題名\n著者\n"
            "-------------------------------------------------------\n"
            "【テキスト中に現れる記号について】\n"
            "-------------------------------------------------------\n"
            "［＃１字下げ］［＃大見出し］天《あめ》の岩屋《いわや》"
            "［＃大見出し終わり］\n\n"
            "［＃７字下げ］［＃中見出し］一［＃中見出し終わり］\n\n"
            "本文である。\n"
        )
        doc = aozora.parse_document(text)
        headings = [b for b in doc.blocks
                    if isinstance(b, aozora.Heading)]
        self.assertEqual([h.level for h in headings], [1, 2])
        self.assertIn("天の岩屋",
                      aozora.inlines_plain_text(headings[0].inlines))

    def test_pagebreak_and_indent(self):
        self.assertTrue(any(isinstance(b, aozora.PageBreak)
                            for b in self.doc.blocks))
        indented = [b for b in self.doc.blocks
                    if isinstance(b, aozora.Paragraph) and b.indent]
        self.assertGreaterEqual(len(indented), 3)

    def test_unknown_note_kept(self):
        self.assertIn("なんらかの特殊な指示", self.doc.unknown_notes)


class TestRenderMd(unittest.TestCase):
    def setUp(self):
        self.doc = load_sample()
        self.md = render_all_md(self.doc)

    def test_ruby(self):
        self.assertIn("<ruby>書生<rt>しょせい</rt></ruby>", self.md)
        self.assertIn("<ruby>青空<rt>あおぞら</rt></ruby>", self.md)

    def test_kenten_bold_italic(self):
        self.assertIn("text-emphasis", self.md)
        self.assertIn("**太字**", self.md)
        self.assertIn("*斜体の範囲*", self.md)

    def test_warichu_boki_kunten(self):
        self.assertIn("<small>（これは割注の中身）</small>", self.md)
        self.assertIn("傍記：欄外のメモ", self.md)
        self.assertIn("<sup>レ</sup>", self.md)

    def test_gaiji(self):
        self.assertIn(chr(0x64C5), self.md)  # U+64C5 が実文字化される
        self.assertIn("外字：", self.md)  # 説明だけのものは残る

    def test_figure_and_unknown(self):
        self.assertIn("図版：", self.md)
        self.assertIn("注記：なんらかの特殊な指示", self.md)

    def test_html_escape_and_anchors(self):
        self.assertIn("&lt;tag&gt;", self.md)
        self.assertIn('<a name="p0001"></a>', self.md)

    def test_anchors_can_be_disabled(self):
        md = render_all_md(self.doc, anchors=False)
        self.assertNotIn('<a name="p', md)

    def test_quote_indent(self):
        self.assertIn("> ", self.md)


class TestRenderTex(unittest.TestCase):
    def setUp(self):
        self.doc = load_sample()
        self.tex = render_all_tex(self.doc)

    def test_ruby_kenten(self):
        self.assertIn(r"\ruby[g]{書生}{しょせい}", self.tex)
        self.assertIn(r"\ruby[g]{青空}{あおぞら}", self.tex)
        self.assertIn(r"\kenten{重要}", self.tex)

    def test_headings_and_pagebreak(self):
        self.assertIn(r"\chapter{", self.tex)
        self.assertIn(r"\section{第二の見出し}", self.tex)
        self.assertIn(r"\subsection{小さな見出し}", self.tex)
        self.assertIn(r"\clearpage", self.tex)

    def test_escapes(self):
        for escaped in (r"100\%", r"\&", r"\#1", r"\$", r"\_",
                        r"\{波括弧\}", r"\textasciitilde{}",
                        r"\textasciicircum{}", r"\textbackslash{}"):
            self.assertIn(escaped, self.tex)

    def test_warichu_boki_yoko_gaiji_figure(self):
        self.assertIn(r"\aozorawarichu{これは割注の中身}", self.tex)
        self.assertIn(r"\aozoraboki{欄外のメモ}", self.tex)
        self.assertIn(r"\aozorayoko{ABC123}", self.tex)
        self.assertIn(r"\aozoragaiji{", self.tex)
        self.assertIn(r"\aozorafigure{", self.tex)

    def test_ruby_base_gaiji_becomes_mark(self):
        # ルビ親文字中の外字注記は pxrubrica の Arithmetic overflow を
        # 避けるため ※ に置き換える（吾輩は猫である 02章の実例）
        inlines = aozora.parse_inlines(
            "｜御※［＃「飮のへん＋善」、第4水準2-92-71］《ごぜん》をいただく。")
        tex = aozora.render_inlines_tex(inlines)
        self.assertIn(r"\ruby[g]{御※}{ごぜん}", tex)
        self.assertNotIn("飮のへん", tex)

    def test_unknown_note_as_comment(self):
        self.assertIn("% 〔注記：なんらかの特殊な指示〕", self.tex)

    def test_para_labels_optional(self):
        self.assertNotIn(r"\label{para:", self.tex)
        tex = render_all_tex(self.doc, para_labels=True)
        self.assertIn(r"\label{para:0001}", tex)


class TestNoTextLoss(unittest.TestCase):
    """変換前後で本文が欠落しないこと。"""

    KEY_PHRASES = [
        "吾輩は猫である", "名前はまだ無い", "書生", "青空", "重要",
        "ここから太字の範囲", "斜体の範囲", "これは割注の中身",
        "欄外のメモ", "ABC123", "字下げされた段落である",
        "行頭字下げの段落", "中見出しの本文である", "小見出しの本文",
        "未知の注記の例", "も本文は残る",
    ]

    def test_plain_text_keeps_phrases(self):
        doc = load_sample()
        plain = aozora.document_plain_text(doc)
        for phrase in self.KEY_PHRASES:
            self.assertIn(phrase, plain)

    def test_md_and_tex_keep_phrases(self):
        doc = load_sample()
        md = render_all_md(doc)
        tex = render_all_tex(doc)
        for phrase in self.KEY_PHRASES:
            self.assertIn(phrase, md)
            self.assertIn(phrase, tex)

    def test_char_count_not_shrinking(self):
        doc = load_sample()
        plain_len = len(aozora.document_plain_text(doc).replace("\n", ""))
        # ルビ読み・注記を除いた本文文字数が、元テキストの本文行合計と
        # 大きく乖離しないこと（記号類の分だけ減るのは許容）
        self.assertGreater(plain_len, 300)


class TestChunkSplit(unittest.TestCase):
    def test_split_by_heading_and_size(self):
        lines = ["題名", "著者", "", "-" * 20, "説明", "-" * 20, ""]
        for chapter in range(3):
            lines.append(f"［＃大見出し］第{chapter + 1}章［＃大見出し終わり］")
            for para in range(50):
                lines.append(f"第{chapter + 1}章の段落{para}。" + "あ" * 200)
            lines.append("")
        doc = aozora.parse_document("\n".join(lines))
        chunks = aozora.split_chunks(doc, max_bytes=10_000)
        self.assertGreater(len(chunks), 3)
        for chunk in chunks:
            md = aozora.render_chunk_md(chunk, doc.title,
                                        total=len(chunks))
            # ヘッダ分を除き、おおむね上限内（1段落分のはみ出しは許容）
            self.assertLess(len(md.encode("utf-8")), 12_000)
        # 段落アンカーが全体で連番になっている
        all_md = render_all_md(doc)
        self.assertIn('<a name="p0001"></a>', all_md)
        self.assertIn('<a name="p0150"></a>', all_md)


class TestCatalog(unittest.TestCase):
    def setUp(self):
        csv_text = (FIXTURES / "catalog.csv").read_text(encoding="utf-8")
        self.catalog = catalog_mod.parse_catalog(csv_text)

    def test_counts_and_rights(self):
        self.assertEqual(len(self.catalog.works), 3)
        self.assertEqual(len(self.catalog.public_domain_works), 2)
        self.assertEqual(len(self.catalog.copyrighted_works), 1)
        self.assertFalse(self.catalog.works["099999"].is_public_domain)

    def test_upstream_path(self):
        work = self.catalog.works["000789"]
        self.assertEqual(work.text_basename, "789_ruby_5639")
        self.assertEqual(work.upstream_path("000148"),
                         "cards/000148/files/789_ruby_5639/789_ruby_5639.txt")

    def test_persons_and_roles(self):
        work = self.catalog.works["088888"]
        roles = dict(work.persons)
        self.assertEqual(roles["000888"], "著者")
        self.assertEqual(roles["000777"], "訳者")
        self.assertEqual(self.catalog.persons["000148"].name, "夏目漱石")

    def test_kana_row(self):
        self.assertEqual(catalog_mod.kana_row("なつめそうせき")[0], "na")
        self.assertEqual(catalog_mod.kana_row("ワガハイ")[0], "wa")
        self.assertEqual(catalog_mod.kana_row("")[0], "other")
        self.assertEqual(catalog_mod.kana_row("123")[0], "other")


class TestGenerate(unittest.TestCase):
    def test_index_and_rights_filter(self):
        csv_text = (FIXTURES / "catalog.csv").read_text(encoding="utf-8")
        catalog = catalog_mod.parse_catalog(csv_text)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 上流fixture: 著作権なし作品だけ本文を用意する
            upstream = root / "upstream"
            sample = (FIXTURES / "sample.txt").read_bytes()
            for rel in ("cards/000148/files/789_ruby_5639/789_ruby_5639.txt",
                        "cards/000888/files/88888_ruby_2/88888_ruby_2.txt",
                        "cards/000999/files/99999_ruby_1/99999_ruby_1.txt"):
                path = upstream / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(sample)
            out = root / "repo"
            result = sync.build(out, catalog, upstream, mode="bootstrap")
            self.assertEqual(result["changed"], 2)  # 著作権ありは対象外

            # 著作権あり作品: 書誌ページのみで本文ファイルがない
            copyrighted = out / "works" / "099999"
            self.assertTrue((copyrighted / "README.md").exists())
            self.assertFalse((copyrighted / "main.tex").exists())
            self.assertEqual(list(copyrighted.glob("[0-9][0-9].md")), [])
            page = (copyrighted / "README.md").read_text(encoding="utf-8")
            self.assertIn("本文は収録していません", page)

            # 著作権なし作品: MD章・TeX・main.tex がある
            work_dir = out / "works" / "000789"
            self.assertTrue((work_dir / "01.md").exists())
            self.assertTrue((work_dir / "chapters" / "01.tex").exists())
            main_tex = (work_dir / "main.tex").read_text(encoding="utf-8")
            self.assertIn(r"\documentclass[fontsize=9pt,paper=a6]{ltjtbook}", main_tex)
            self.assertIn(r"\input{chapters/01}", main_tex)
            work_page = (work_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("吾輩は猫である", work_page)
            self.assertIn("図書カード", work_page)
            self.assertIn("底本", work_page)

            # 索引・作家ページ・works.json・ポータル
            for rel in ("README.md", "index/authors-na.md",
                        "index/titles-wa.md", "index/ndc.md",
                        "index/recent.md", "authors/000148/README.md",
                        "data/works.json", "data/manifest.json"):
                self.assertTrue((out / rel).exists(), rel)
            data = json.loads((out / "data" / "works.json")
                              .read_text(encoding="utf-8"))
            self.assertEqual(len(data), 3)
            by_id = {d["work_id"]: d for d in data}
            self.assertTrue(by_id["000789"]["body_included"])
            self.assertFalse(by_id["099999"]["body_included"])

            # update: 変更なしなら再生成しない
            result2 = sync.build(out, catalog, upstream, mode="update")
            self.assertEqual(result2["changed"], 0)
            self.assertEqual(result2["skipped"], 2)

    def test_guard(self):
        csv_text = (FIXTURES / "catalog.csv").read_text(encoding="utf-8")
        catalog = catalog_mod.parse_catalog(csv_text)
        manifest = {"counts": {"works": 10000, "public_domain": 9000}}
        with self.assertRaises(sync.GuardError):
            sync.check_guard(catalog, manifest)
        # 正常範囲では例外にならない
        sync.check_guard(catalog, {"counts": {"works": 3,
                                              "public_domain": 2}})

    def test_shift_jis_decode(self):
        text = (FIXTURES / "sample.txt").read_text(encoding="utf-8")
        sjis = text.encode("cp932")
        self.assertEqual(aozora.decode_bytes(sjis), text)
        self.assertEqual(aozora.decode_bytes(text.encode("utf-8")), text)


if __name__ == "__main__":
    unittest.main()
