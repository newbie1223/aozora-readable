"""青空文庫形式テキストのパーサと Markdown / LaTeX レンダラ。

青空文庫形式テキストを中間表現（ブロック＋インライン要素）に変換し、
そこから Markdown と LaTeX の両方を生成する。標準ライブラリのみ。

方針: 本文を欠落させない。未知の注記は Markdown では注記として残し、
LaTeX ではコメントとして残す。
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# 中間表現
# ---------------------------------------------------------------------------

@dataclass
class Text:
    text: str

@dataclass
class Ruby:
    base: str
    reading: str

@dataclass
class Styled:
    """傍点・太字・斜体・割注・傍記・横組み・訓点など。"""
    kind: str  # kenten / bold / italic / warichu / boki / yoko / kunten / small
    children: list = field(default_factory=list)

@dataclass
class Gaiji:
    description: str
    char: str = ""  # Unicode が判明すれば実文字

@dataclass
class Note:
    """未知・未対応の注記。本文保持のため残す。"""
    text: str

@dataclass
class Figure:
    caption: str
    filename: str = ""

Inline = object  # Text | Ruby | Styled | Gaiji | Note | Figure


@dataclass
class Heading:
    level: int  # 1=大見出し 2=中見出し 3=小見出し
    inlines: list = field(default_factory=list)

@dataclass
class Paragraph:
    inlines: list = field(default_factory=list)
    indent: int = 0  # 字下げ量（0=通常）

@dataclass
class PageBreak:
    kind: str = "改ページ"  # 改ページ / 改丁 / 改見開き

@dataclass
class BlockNote:
    text: str


@dataclass
class Document:
    title: str = ""
    author: str = ""
    header_lines: list = field(default_factory=list)
    blocks: list = field(default_factory=list)
    provenance: list = field(default_factory=list)  # 底本・入力者・校正者など
    unknown_notes: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# デコード
# ---------------------------------------------------------------------------

def decode_bytes(data: bytes) -> str:
    """Shift_JIS / UTF-8 のどちらでも読めるようにする。"""
    for enc in ("utf-8-sig", "cp932", "shift_jis"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("cp932", errors="replace")


# ---------------------------------------------------------------------------
# インライン解析
# ---------------------------------------------------------------------------

_KANJI = r"一-鿿々〆ヶ"
# ｜なしルビ: 漢字列（繰り返し記号含む）に直接《読み》が付く形
_IMPLICIT_RUBY = re.compile(rf"([{_KANJI}]+)《([^》]+)》")
_EXPLICIT_RUBY = re.compile(r"｜([^《]+)《([^》]+)》")
_NOTE = re.compile(r"［＃([^］]*)］")
_GAIJI = re.compile(r"※［＃([^］]*)］")

# 「X」に傍点 / 「X」は太字 のような後置指定
_RETRO = re.compile(
    r"「([^」]+)」(に|は)(傍点|圏点|太字|斜体|傍線|二重傍線|波線|破線|鎖線|点線)"
)
_RETRO_KIND = {
    "傍点": "kenten", "圏点": "kenten", "太字": "bold", "斜体": "italic",
    "傍線": "underline", "二重傍線": "underline", "波線": "underline",
    "破線": "underline", "鎖線": "underline", "点線": "underline",
}
# 開始／終了で囲む注記
_RANGE_START = {
    "傍点": "kenten", "圏点": "kenten", "太字": "bold", "斜体": "italic",
    "割り注": "warichu", "割注": "warichu", "傍記": "boki", "横組み": "yoko",
    "傍線": "underline", "二重傍線": "underline", "波線": "underline",
    "破線": "underline", "鎖線": "underline", "点線": "underline",
    "訓点": "kunten", "返り点": "kunten",
}
_HEADING_NOTE = re.compile(r"「([^」]+)」は(大見出し|中見出し|小見出し)")
_HEADING_LEVEL = {"大見出し": 1, "中見出し": 2, "小見出し": 3}
_UNICODE_IN_NOTE = re.compile(r"U\+([0-9A-Fa-f]{4,6})")


def _gaiji_char(description: str) -> str:
    m = _UNICODE_IN_NOTE.search(description)
    if m:
        try:
            return chr(int(m.group(1), 16))
        except (ValueError, OverflowError):
            return ""
    return ""


def parse_inlines(text: str, doc: Document | None = None) -> list:
    """1行分のテキストをインライン要素列にする。"""
    # まず注記・ルビで分割するためのトークン化
    tokens: list[tuple[str, str, str]] = []  # (kind, a, b)
    pos = 0
    while pos < len(text):
        candidates = []
        for kind, rx in (("gaiji", _GAIJI), ("note", _NOTE),
                         ("ruby", _EXPLICIT_RUBY)):
            m = rx.search(text, pos)
            if m:
                candidates.append((m.start(), kind, m))
        if not candidates:
            tokens.append(("text", text[pos:], ""))
            break
        start, kind, m = min(candidates)
        if start > pos:
            tokens.append(("text", text[pos:start], ""))
        if kind == "ruby":
            tokens.append(("ruby", m.group(1), m.group(2)))
        elif kind == "gaiji":
            tokens.append(("gaiji", m.group(1), ""))
        else:
            tokens.append(("note", m.group(1), ""))
        pos = m.end()

    # ｜なしルビは text トークンの中で処理する
    expanded: list[tuple[str, str, str]] = []
    for kind, a, b in tokens:
        if kind != "text":
            expanded.append((kind, a, b))
            continue
        p = 0
        for m in _IMPLICIT_RUBY.finditer(a):
            if m.start() > p:
                expanded.append(("text", a[p:m.start()], ""))
            expanded.append(("ruby", m.group(1), m.group(2)))
            p = m.end()
        if p < len(a):
            expanded.append(("text", a[p:], ""))

    # 注記を解釈しながら要素列を組み立てる（範囲注記はスタックで処理）
    root: list = []
    stack: list[tuple[str, list]] = []  # (kind, children)

    def current() -> list:
        return stack[-1][1] if stack else root

    def add_text(s: str) -> None:
        if s:
            current().append(Text(s))

    for kind, a, b in expanded:
        if kind == "text":
            add_text(a)
        elif kind == "ruby":
            current().append(Ruby(a, b))
        elif kind == "gaiji":
            current().append(Gaiji(a, _gaiji_char(a)))
        elif kind == "note":
            note = a.strip()
            retro = _RETRO.fullmatch(note)
            if retro:
                _apply_retro(root, stack, retro.group(1),
                             _RETRO_KIND[retro.group(3)])
                continue
            if note in _RANGE_START:
                stack.append((_RANGE_START[note], []))
                continue
            end_match = re.fullmatch(r"(.+?)終わり", note)
            if end_match and end_match.group(1) in _RANGE_START:
                want = _RANGE_START[end_match.group(1)]
                # 対応する開始があれば閉じる。なければ注記として残す
                for i in range(len(stack) - 1, -1, -1):
                    if stack[i][0] == want:
                        while len(stack) > i:
                            k, children = stack.pop()
                            current().append(Styled(k, children))
                        break
                else:
                    current().append(Note(note))
                    if doc is not None:
                        doc.unknown_notes.append(note)
                continue
            if note in ("レ", "一", "二", "三", "上", "中", "下", "甲", "乙", "丙", "丁") \
                    or re.fullmatch(r"[一二三四五六七八九十上中下甲乙丙丁天地人レ]+", note):
                # 訓点・返り点
                current().append(Styled("kunten", [Text(note)]))
                continue
            fig = re.match(r"図[（(]([^）)]*)[）)]入る", note) or \
                re.match(r"「([^」]+)」の図", note)
            if fig:
                current().append(Figure(note, fig.group(1)))
                continue
            if "図" in note and ("入る" in note or "キャプション" in note):
                current().append(Figure(note))
                continue
            # 未知の注記: 落とさず残す
            current().append(Note(note))
            if doc is not None:
                doc.unknown_notes.append(note)

    # 閉じられていない範囲注記はそのまま包んで閉じる
    while stack:
        k, children = stack.pop()
        current().append(Styled(k, children))
    return root


def _apply_retro(root: list, stack: list, target: str, kind: str) -> None:
    """直前のテキスト中にある target の最後の出現を Styled で包む。"""
    container = stack[-1][1] if stack else root
    for idx in range(len(container) - 1, -1, -1):
        node = container[idx]
        if isinstance(node, Text) and target in node.text:
            before, _, after = node.text.rpartition(target)
            replacement = []
            if before:
                replacement.append(Text(before))
            replacement.append(Styled(kind, [Text(target)]))
            if after:
                replacement.append(Text(after))
            container[idx:idx + 1] = replacement
            return
        if isinstance(node, Ruby) and node.base == target:
            container[idx] = Styled(kind, [node])
            return
    # 見つからなければ対象文字列自体を包んで残す（欠落防止）
    container.append(Styled(kind, [Text(target)]))


def inlines_plain_text(inlines: list) -> str:
    out = []
    for node in inlines:
        if isinstance(node, Text):
            out.append(node.text)
        elif isinstance(node, Ruby):
            out.append(node.base)
        elif isinstance(node, Styled):
            out.append(inlines_plain_text(node.children))
        elif isinstance(node, Gaiji):
            out.append(node.char or f"※［＃{node.description}］")
        elif isinstance(node, Note):
            out.append(f"［＃{node.text}］")
        elif isinstance(node, Figure):
            out.append(f"［＃{node.caption}］")
    return "".join(out)


# ---------------------------------------------------------------------------
# ブロック解析
# ---------------------------------------------------------------------------

_SEPARATOR = re.compile(r"^-{10,}\s*$")
_PROVENANCE_START = re.compile(
    r"^(底本|底本の親本|初出|入力|校正|青空文庫作成ファイル|このファイルは|"
    r"このテキストは|作成者|※底本)"
)
_PAGEBREAK = re.compile(r"^［＃(改ページ|改丁|改見開き)］$")
_INDENT_START = re.compile(r"^［＃ここから(\d+)字下げ］$")
_INDENT_END = re.compile(r"^［＃ここで字下げ終わり］$")
_INDENT_LINE = re.compile(r"^［＃(\d+)字下げ］(.*)$")
_HEADING_RANGE = re.compile(r"^［＃(大見出し|中見出し|小見出し)］(.*)［＃\1終わり］$")
_HEADING_ONLY_NOTE = re.compile(r"^［＃「([^」]+)」は(大見出し|中見出し|小見出し)］$")


def parse_document(text: str) -> Document:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    doc = Document()

    # ヘッダ: 最初の区切り線まで（題名・著者など）
    i = 0
    header = []
    while i < len(lines) and not _SEPARATOR.match(lines[i]):
        if lines[i].strip():
            header.append(lines[i].strip())
        i += 1
    doc.header_lines = header
    if header:
        doc.title = header[0]
    if len(header) > 1:
        doc.author = header[1]

    # 記号説明ブロック（区切り線〜区切り線）を読み飛ばす
    if i < len(lines):
        i += 1
        while i < len(lines) and not _SEPARATOR.match(lines[i]):
            i += 1
        i += 1  # 2本目の区切り線

    body_lines = lines[i:]

    # 由来ブロック（底本：以降）を分離する
    prov_start = None
    for idx, line in enumerate(body_lines):
        if _PROVENANCE_START.match(line.strip()):
            prov_start = idx
            break
    if prov_start is not None:
        doc.provenance = [ln.rstrip() for ln in body_lines[prov_start:]
                          if ln.strip()]
        body_lines = body_lines[:prov_start]

    indent = 0
    for raw in body_lines:
        line = raw.strip()
        if not line:
            continue
        m = _PAGEBREAK.match(line)
        if m:
            doc.blocks.append(PageBreak(m.group(1)))
            continue
        m = _INDENT_START.match(line)
        if m:
            indent = int(m.group(1))
            continue
        if _INDENT_END.match(line):
            indent = 0
            continue
        # 字下げ注記が見出しの前に付く形式（例: ［＃１字下げ］［＃大見出し］…）
        # でも見出しとして認識できるよう、先頭の字下げ注記を取り除く
        heading_line = line
        im = _INDENT_LINE.match(heading_line)
        if im:
            heading_line = im.group(2).strip()
        m = _HEADING_RANGE.match(heading_line)
        if m:
            doc.blocks.append(Heading(_HEADING_LEVEL[m.group(1)],
                                      parse_inlines(m.group(2), doc)))
            continue
        m = _HEADING_ONLY_NOTE.match(line)
        if m:
            # 直前の段落が見出しである、という指定
            if doc.blocks and isinstance(doc.blocks[-1], Paragraph):
                prev = doc.blocks.pop()
                doc.blocks.append(Heading(_HEADING_LEVEL[m.group(2)],
                                          prev.inlines))
            else:
                doc.blocks.append(Heading(_HEADING_LEVEL[m.group(2)],
                                          parse_inlines(m.group(1), doc)))
            continue
        line_indent = indent
        m = _INDENT_LINE.match(line)
        if m:
            line_indent = int(m.group(1))
            line = m.group(2).strip()
            if not line:
                continue
        # 行末の見出し後置注記: 「…」は大見出し
        hm = re.search(r"［＃「([^」]+)」は(大見出し|中見出し|小見出し)］$", line)
        if hm and hm.group(1) in line[:hm.start()]:
            heading_text = line[:hm.start()].strip()
            doc.blocks.append(Heading(_HEADING_LEVEL[hm.group(2)],
                                      parse_inlines(heading_text, doc)))
            continue
        doc.blocks.append(Paragraph(parse_inlines(line, doc), line_indent))
    return doc


def document_plain_text(doc: Document) -> str:
    parts = []
    for block in doc.blocks:
        if isinstance(block, (Heading, Paragraph)):
            parts.append(inlines_plain_text(block.inlines))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Markdown レンダラ
# ---------------------------------------------------------------------------

def _md_escape(s: str) -> str:
    s = html.escape(s, quote=False)
    # Markdown として解釈されうる行頭記号などは最小限エスケープ
    return s.replace("\\", "\\\\")


def render_inlines_md(inlines: list) -> str:
    out = []
    for node in inlines:
        if isinstance(node, Text):
            out.append(_md_escape(node.text))
        elif isinstance(node, Ruby):
            out.append(f"<ruby>{_md_escape(node.base)}"
                       f"<rt>{_md_escape(node.reading)}</rt></ruby>")
        elif isinstance(node, Styled):
            inner = render_inlines_md(node.children)
            if node.kind == "kenten":
                out.append(f'<span style="text-emphasis: filled dot">{inner}</span>')
            elif node.kind == "bold":
                out.append(f"**{inner}**")
            elif node.kind == "italic":
                out.append(f"*{inner}*")
            elif node.kind == "underline":
                out.append(f"<u>{inner}</u>")
            elif node.kind == "warichu":
                out.append(f"<small>（{inner}）</small>")
            elif node.kind == "boki":
                out.append(f"<small>〔傍記：{inner}〕</small>")
            elif node.kind == "yoko":
                out.append(inner)
            elif node.kind == "kunten":
                out.append(f"<sup>{inner}</sup>")
            else:
                out.append(inner)
        elif isinstance(node, Gaiji):
            if node.char:
                out.append(_md_escape(node.char))
            else:
                out.append(f"〔外字：{_md_escape(node.description)}〕")
        elif isinstance(node, Note):
            out.append(f"<small>〔注記：{_md_escape(node.text)}〕</small>")
        elif isinstance(node, Figure):
            out.append(f"\n\n> 〔図版：{_md_escape(node.caption)}〕\n\n")
    return "".join(out)


def render_block_md(block, para_no: int | None = None,
                    anchors: bool = True) -> str:
    if isinstance(block, Heading):
        return "#" * (block.level + 1) + " " + render_inlines_md(block.inlines)
    if isinstance(block, Paragraph):
        body = render_inlines_md(block.inlines)
        if anchors and para_no is not None:
            body = f'<a name="p{para_no:04d}"></a>' + body
        if block.indent:
            return "\n".join("> " + ln for ln in body.split("\n"))
        return body
    if isinstance(block, PageBreak):
        return f"---\n\n<small>〔{block.kind}〕</small>"
    if isinstance(block, BlockNote):
        return f"<small>〔注記：{_md_escape(block.text)}〕</small>"
    return ""


# ---------------------------------------------------------------------------
# LaTeX レンダラ
# ---------------------------------------------------------------------------

_TEX_ESCAPES = {
    "\\": r"\textbackslash{}", "%": r"\%", "&": r"\&", "#": r"\#",
    "_": r"\_", "$": r"\$", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def tex_escape(s: str) -> str:
    return "".join(_TEX_ESCAPES.get(ch, ch) for ch in s)


def render_inlines_tex(inlines: list) -> str:
    out = []
    for node in inlines:
        if isinstance(node, Text):
            out.append(tex_escape(node.text))
        elif isinstance(node, Ruby):
            # ルビ親文字中の外字注記は長い説明のままだと pxrubrica が
            # Arithmetic overflow になるため ※ に置き換える（説明は
            # Markdown 側に残る）
            base = _GAIJI.sub("※", node.base)
            reading = _GAIJI.sub("※", node.reading)
            out.append(rf"\ruby[g]{{{tex_escape(base)}}}"
                       rf"{{{tex_escape(reading)}}}")
        elif isinstance(node, Styled):
            inner = render_inlines_tex(node.children)
            if node.kind == "kenten":
                out.append(rf"\kenten{{{inner}}}")
            elif node.kind == "bold":
                out.append(rf"\textbf{{{inner}}}")
            elif node.kind == "italic":
                out.append(rf"\textit{{{inner}}}")
            elif node.kind == "underline":
                out.append(rf"\aozoraunderline{{{inner}}}")
            elif node.kind == "warichu":
                out.append(rf"\aozorawarichu{{{inner}}}")
            elif node.kind == "boki":
                out.append(rf"\aozoraboki{{{inner}}}")
            elif node.kind == "yoko":
                out.append(rf"\aozorayoko{{{inner}}}")
            elif node.kind == "kunten":
                out.append(rf"\textsuperscript{{{inner}}}")
            else:
                out.append(inner)
        elif isinstance(node, Gaiji):
            if node.char:
                out.append(tex_escape(node.char))
            else:
                out.append(rf"\aozoragaiji{{{tex_escape(node.description)}}}")
        elif isinstance(node, Note):
            # コメントとして残し、本文は欠落させない
            safe = node.text.replace("\n", " ")
            out.append(f"% 〔注記：{safe}〕\n")
        elif isinstance(node, Figure):
            out.append(rf"\aozorafigure{{{tex_escape(node.caption)}}}")
    return "".join(out)


_TEX_HEADING = {1: r"\chapter", 2: r"\section", 3: r"\subsection"}


def render_block_tex(block, para_no: int | None = None,
                     para_labels: bool = False) -> str:
    if isinstance(block, Heading):
        title = render_inlines_tex(block.inlines)
        plain = inlines_plain_text(block.inlines)
        label = re.sub(r"[^0-9A-Za-z]+", "-", plain).strip("-")[:40]
        out = f"{_TEX_HEADING[block.level]}{{{title}}}"
        if label:
            out += f"\n\\label{{sec:{label}}}"
        return out
    if isinstance(block, Paragraph):
        body = render_inlines_tex(block.inlines)
        if para_labels and para_no is not None:
            body = rf"\label{{para:{para_no:04d}}}" + body
        if block.indent:
            return "\\begin{quote}\n" + body + "\n\\end{quote}"
        return body
    if isinstance(block, PageBreak):
        return r"\clearpage" + f" % {block.kind}"
    if isinstance(block, BlockNote):
        return f"% 〔注記：{block.text}〕"
    return ""


# ---------------------------------------------------------------------------
# 章分割
# ---------------------------------------------------------------------------

@dataclass
class Chunk:
    index: int            # 1始まり
    title: str            # 章題（なければ「本文」等）
    blocks: list
    para_start: int       # このチャンク最初の段落番号（1始まり、段落が無ければ0）


def split_chunks(doc: Document, max_bytes: int = 400_000,
                 anchors: bool = True) -> list[Chunk]:
    """見出し単位で分割し、各チャンクの Markdown が max_bytes 以下になるよう詰める。"""
    # 段落番号を振る
    para_numbers: dict[int, int] = {}
    n = 0
    for block in doc.blocks:
        if isinstance(block, Paragraph):
            n += 1
            para_numbers[id(block)] = n

    def block_bytes(block) -> int:
        return len(render_block_md(block, para_numbers.get(id(block)),
                                   anchors).encode("utf-8")) + 2

    # まず大見出し（なければ中見出し）で粗く分ける
    split_level = 1
    if not any(isinstance(b, Heading) and b.level == 1 for b in doc.blocks):
        split_level = 2
    groups: list[tuple[str, list]] = []
    current_title = "本文"
    current: list = []
    for block in doc.blocks:
        if isinstance(block, Heading) and block.level <= split_level and current:
            groups.append((current_title, current))
            current = []
        if isinstance(block, Heading) and block.level <= split_level:
            current_title = inlines_plain_text(block.inlines) or "無題"
        current.append(block)
    if current:
        groups.append((current_title, current))
    if not groups:
        groups = [("本文", [])]

    # サイズ上限でさらに分割（段落単位）
    chunks: list[Chunk] = []
    for title, blocks in groups:
        part: list = []
        part_bytes = 0
        part_no = 1
        for block in blocks:
            size = block_bytes(block)
            if part and part_bytes + size > max_bytes:
                chunks.append(_make_chunk(len(chunks) + 1, title, part,
                                          part_no, para_numbers))
                part, part_bytes = [], 0
                part_no += 1
            part.append(block)
            part_bytes += size
        if part or not blocks:
            chunks.append(_make_chunk(len(chunks) + 1, title, part,
                                      part_no, para_numbers))
    return chunks


def _make_chunk(index: int, title: str, blocks: list, part_no: int,
                para_numbers: dict) -> Chunk:
    display = title if part_no == 1 else f"{title}（{part_no}）"
    para_start = 0
    for block in blocks:
        if isinstance(block, Paragraph):
            para_start = para_numbers.get(id(block), 0)
            break
    chunk = Chunk(index=index, title=display, blocks=blocks,
                  para_start=para_start)
    chunk._para_numbers = para_numbers  # type: ignore[attr-defined]
    return chunk


def render_chunk_md(chunk: Chunk, work_title: str, anchors: bool = True,
                    total: int = 1) -> str:
    lines = [f"# {work_title} {chunk.title}", ""]
    nav = []
    if chunk.index > 1:
        nav.append(f"[前へ]({chunk.index - 1:02d}.md)")
    nav.append("[作品トップへ](README.md)")
    if chunk.index < total:
        nav.append(f"[次へ]({chunk.index + 1:02d}.md)")
    lines.append(" / ".join(nav))
    lines.append("")
    para_numbers = getattr(chunk, "_para_numbers", {})
    for block in chunk.blocks:
        rendered = render_block_md(block, para_numbers.get(id(block)), anchors)
        if rendered:
            lines.append(rendered)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_chunk_tex(chunk: Chunk, para_labels: bool = False) -> str:
    lines = [f"% {chunk.title}"]
    para_numbers = getattr(chunk, "_para_numbers", {})
    for block in chunk.blocks:
        rendered = render_block_tex(block, para_numbers.get(id(block)),
                                    para_labels)
        if rendered:
            lines.append(rendered)
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
