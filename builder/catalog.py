"""公式「作家別作品一覧拡充版」CSVの読み込みと索引生成。

CSVカラム（list_person_all_extended_utf8.csv）:
作品ID, 作品名, 作品名読み, ソート用読み, 副題, 副題読み, 原題, 初出,
分類番号, 文字遣い種別, 作品著作権フラグ, 公開日, 最終更新日, 図書カードURL,
人物ID, 姓, 名, 姓読み, 名読み, 姓読みソート用, 名読みソート用,
姓ローマ字, 名ローマ字, 役割フラグ, 生年月日, 没年月日,
入力に使用した版1, 校正に使用した版1, 入力に使用した版2, 校正に使用した版2,
入力者, 校正者, テキストファイルURL, テキストファイル最終更新日,
テキストファイル符号化方式, テキストファイル文字集合, テキストファイル修正回数,
XHTML/HTMLファイルURL, ... など

1行 = 1作品×1人物。同じ作品に著者・訳者などが複数いれば複数行になる。
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

UPSTREAM_REPO = "https://github.com/aozorahack/aozorabunko_text"
UPSTREAM_RAW = "https://raw.githubusercontent.com/aozorahack/aozorabunko_text/master"
CSV_URL = "https://www.aozora.gr.jp/index_pages/list_person_all_extended_utf8.zip"

ROLE_NAMES = {
    "著者": "著者", "訳者": "訳者", "編者": "編者", "校訂者": "校訂者",
    "翻訳者": "訳者", "作者": "著者",
}


@dataclass
class Person:
    person_id: str
    family: str = ""
    given: str = ""
    family_reading: str = ""
    given_reading: str = ""
    sort_reading: str = ""
    romaji: str = ""
    birth: str = ""
    death: str = ""
    roles: dict = field(default_factory=dict)  # work_id -> role

    @property
    def name(self) -> str:
        return (self.family + self.given).strip() or self.person_id

    @property
    def reading(self) -> str:
        return " ".join(x for x in (self.family_reading, self.given_reading) if x)


@dataclass
class Work:
    work_id: str
    title: str = ""
    title_reading: str = ""
    sort_reading: str = ""
    subtitle: str = ""
    original_title: str = ""
    first_published: str = ""
    ndc: str = ""
    kana_type: str = ""        # 文字遣い種別
    copyright: str = ""        # あり / なし
    published: str = ""        # 公開日
    updated: str = ""          # 最終更新日
    card_url: str = ""
    text_url: str = ""
    text_updated: str = ""
    text_encoding: str = ""
    input_edition: str = ""
    proof_edition: str = ""
    input_by: str = ""
    proof_by: str = ""
    persons: list = field(default_factory=list)  # [(person_id, role)]

    @property
    def is_public_domain(self) -> bool:
        return self.copyright.strip() == "なし"

    @property
    def text_basename(self) -> str:
        """テキストファイルURL末尾から 789_ruby_5639 のような名前を取り出す。"""
        if not self.text_url:
            return ""
        name = self.text_url.rstrip("/").rsplit("/", 1)[-1]
        return re.sub(r"\.zip$", "", name)

    def upstream_path(self, person_id: str) -> str:
        base = self.text_basename
        if not base or not person_id:
            return ""
        return f"cards/{person_id}/files/{base}/{base}.txt"

    @property
    def primary_person_id(self) -> str:
        for pid, role in self.persons:
            if role in ("著者", "作者"):
                return pid
        return self.persons[0][0] if self.persons else ""


@dataclass
class Catalog:
    works: dict = field(default_factory=dict)    # work_id -> Work
    persons: dict = field(default_factory=dict)  # person_id -> Person

    @property
    def public_domain_works(self) -> list:
        return [w for w in self.works.values() if w.is_public_domain]

    @property
    def copyrighted_works(self) -> list:
        return [w for w in self.works.values() if not w.is_public_domain]


def _get(row: dict, *names: str) -> str:
    for name in names:
        value = row.get(name)
        if value:
            return value.strip()
    return ""


def parse_catalog(csv_text: str) -> Catalog:
    catalog = Catalog()
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("﻿")))
    for row in reader:
        if not row:
            continue
        # カラム名の前後空白・BOMを吸収
        row = {(k or "").strip().lstrip("﻿"): (v or "") for k, v in row.items()}
        work_id = _get(row, "作品ID").zfill(6)
        person_id = _get(row, "人物ID").zfill(6)
        if not work_id.strip("0") and not _get(row, "作品名"):
            continue

        work = catalog.works.get(work_id)
        if work is None:
            work = Work(
                work_id=work_id,
                title=_get(row, "作品名"),
                title_reading=_get(row, "作品名読み"),
                sort_reading=_get(row, "ソート用読み"),
                subtitle=_get(row, "副題"),
                original_title=_get(row, "原題"),
                first_published=_get(row, "初出"),
                ndc=_get(row, "分類番号"),
                kana_type=_get(row, "文字遣い種別"),
                copyright=_get(row, "作品著作権フラグ"),
                published=_get(row, "公開日"),
                updated=_get(row, "最終更新日"),
                card_url=_get(row, "図書カードURL"),
                text_url=_get(row, "テキストファイルURL"),
                text_updated=_get(row, "テキストファイル最終更新日"),
                text_encoding=_get(row, "テキストファイル符号化方式"),
                input_edition=_get(row, "入力に使用した版1"),
                proof_edition=_get(row, "校正に使用した版1"),
                input_by=_get(row, "入力者"),
                proof_by=_get(row, "校正者"),
            )
            catalog.works[work_id] = work

        if person_id.strip("0"):
            role = ROLE_NAMES.get(_get(row, "役割フラグ"), _get(row, "役割フラグ") or "著者")
            if (person_id, role) not in work.persons:
                work.persons.append((person_id, role))
            person = catalog.persons.get(person_id)
            if person is None:
                person = Person(
                    person_id=person_id,
                    family=_get(row, "姓"),
                    given=_get(row, "名"),
                    family_reading=_get(row, "姓読み"),
                    given_reading=_get(row, "名読み"),
                    sort_reading=(_get(row, "姓読みソート用")
                                  + _get(row, "名読みソート用")),
                    romaji=" ".join(x for x in (_get(row, "姓ローマ字"),
                                                 _get(row, "名ローマ字")) if x),
                    birth=_get(row, "生年月日"),
                    death=_get(row, "没年月日"),
                )
                catalog.persons[person_id] = person
            person.roles[work_id] = role
    return catalog


# ---------------------------------------------------------------------------
# 五十音分類
# ---------------------------------------------------------------------------

_ROWS = [
    ("a", "あ行", "あいうえお"),
    ("ka", "か行", "かきくけこがぎぐげご"),
    ("sa", "さ行", "さしすせそざじずぜぞ"),
    ("ta", "た行", "たちつてとだぢづでど"),
    ("na", "な行", "なにぬねの"),
    ("ha", "は行", "はひふへほばびぶべぼぱぴぷぺぽ"),
    ("ma", "ま行", "まみむめも"),
    ("ya", "や行", "やゆよ"),
    ("ra", "ら行", "らりるれろ"),
    ("wa", "わ行", "わをん"),
]
_SMALL = str.maketrans("ぁぃぅぇぉゃゅょっゎ", "あいうえおやゆよつわ")


def kana_row(reading: str) -> tuple[str, str]:
    """読みの先頭文字から (slug, 行名) を返す。判定できなければ他。"""
    if not reading:
        return ("other", "他")
    ch = reading.strip()[0]
    # カタカナ→ひらがな
    if "ァ" <= ch <= "ヶ":
        ch = chr(ord(ch) - 0x60)
    ch = ch.translate(_SMALL)
    for slug, name, chars in _ROWS:
        if ch in chars:
            return (slug, name)
    return ("other", "他")


def _sort_key_reading(reading: str) -> str:
    return reading.translate(_SMALL)


# ---------------------------------------------------------------------------
# 索引生成
# ---------------------------------------------------------------------------

MAX_INDEX_BYTES = 450_000  # GitHub の 500KiB 表示上限を避ける


def _md(s: str) -> str:
    return html.escape(s or "", quote=False).replace("|", "\\|")


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_split(root: Path, base_name: str, header: str,
                 lines: list[str]) -> list[str]:
    """行リストを MAX_INDEX_BYTES 以下に分割して書き、ファイル名一覧を返す。"""
    files: list[str] = []
    part: list[str] = []
    size = len(header.encode("utf-8"))
    part_no = 1

    def flush(part_lines: list[str], no: int) -> str:
        name = f"{base_name}.md" if no == 1 else f"{base_name}-{no}.md"
        _write(root / "index" / name,
               header + "\n" + "\n".join(part_lines) + "\n")
        return name

    for line in lines:
        line_size = len(line.encode("utf-8")) + 1
        if part and size + line_size > MAX_INDEX_BYTES:
            files.append(flush(part, part_no))
            part, size = [], len(header.encode("utf-8"))
            part_no += 1
        part.append(line)
        size += line_size
    files.append(flush(part, part_no))
    return files


def generate_indexes(catalog: Catalog, root: Path,
                     built: dict | None = None) -> dict:
    """索引・作家ページ・作品トップ・works.json・トップREADMEを生成する。

    built: work_id -> {"chapters": [(file, title)], "tex": bool} 本文生成済み情報
    """
    built = built or {}
    stats = {"works": len(catalog.works), "persons": len(catalog.persons),
             "public_domain": len(catalog.public_domain_works),
             "copyrighted": len(catalog.copyrighted_works)}

    # --- 作家五十音索引 ---
    persons_by_row: dict[str, list[Person]] = defaultdict(list)
    for person in catalog.persons.values():
        slug, _ = kana_row(person.sort_reading or person.reading)
        persons_by_row[slug].append(person)
    author_index_files: dict[str, list[str]] = {}
    for slug, row_name, _ in _ROWS + [("other", "他", "")]:
        people = sorted(persons_by_row.get(slug, []),
                        key=lambda p: _sort_key_reading(p.sort_reading or p.reading))
        lines = []
        for p in people:
            count = len(p.roles)
            lines.append(f"- [{_md(p.name)}](../authors/{p.person_id}/README.md)"
                         f"（{_md(p.reading)}）— {count}作")
        header = f"# 作家索引 {row_name}\n\n[トップへ](../README.md)\n"
        author_index_files[slug] = _write_split(root, f"authors-{slug}",
                                                header, lines)

    # --- 作品五十音索引 ---
    works_by_row: dict[str, list[Work]] = defaultdict(list)
    for work in catalog.works.values():
        slug, _ = kana_row(work.sort_reading or work.title_reading)
        works_by_row[slug].append(work)
    title_index_files: dict[str, list[str]] = {}
    for slug, row_name, _ in _ROWS + [("other", "他", "")]:
        works = sorted(works_by_row.get(slug, []),
                       key=lambda w: _sort_key_reading(w.sort_reading
                                                        or w.title_reading))
        lines = []
        for w in works:
            authors = "、".join(catalog.persons[pid].name
                                for pid, _ in w.persons
                                if pid in catalog.persons)
            mark = "" if w.is_public_domain else "（書誌のみ）"
            lines.append(f"- [{_md(w.title)}](../works/{w.work_id}/README.md)"
                         f" — {_md(authors)}{mark}")
        header = f"# 作品索引 {row_name}\n\n[トップへ](../README.md)\n"
        title_index_files[slug] = _write_split(root, f"titles-{slug}",
                                               header, lines)

    # --- NDC分類索引 ---
    by_ndc: dict[str, list[Work]] = defaultdict(list)
    for work in catalog.works.values():
        m = re.search(r"\d", work.ndc or "")
        key = work.ndc[m.start():m.start() + 3] if m else "分類なし"
        by_ndc[key].append(work)
    ndc_lines = ["# 分類（NDC）索引", "", "[トップへ](../README.md)", ""]
    for key in sorted(by_ndc):
        ndc_lines.append(f"## {key}（{len(by_ndc[key])}作）")
        ndc_lines.append("")
        for w in sorted(by_ndc[key],
                        key=lambda w: _sort_key_reading(w.sort_reading
                                                         or w.title_reading)):
            authors = "、".join(catalog.persons[pid].name
                                for pid, _ in w.persons
                                if pid in catalog.persons)
            ndc_lines.append(f"- [{_md(w.title)}](../works/{w.work_id}/README.md)"
                             f" — {_md(authors)}")
        ndc_lines.append("")
    _write_split(root, "ndc", "", ndc_lines)

    # --- 新着・更新一覧 ---
    recent = sorted(catalog.works.values(),
                    key=lambda w: (w.updated or w.published or ""),
                    reverse=True)[:200]
    lines = ["# 最近公開・更新された作品", "", "[トップへ](../README.md)", "",
             "| 更新日 | 作品名 | 著者 |", "| --- | --- | --- |"]
    for w in recent:
        authors = "、".join(catalog.persons[pid].name
                            for pid, _ in w.persons if pid in catalog.persons)
        lines.append(f"| {_md(w.updated or w.published)} "
                     f"| [{_md(w.title)}](../works/{w.work_id}/README.md) "
                     f"| {_md(authors)} |")
    _write(root / "index" / "recent.md", "\n".join(lines) + "\n")

    # --- 作家ページ ---
    for person in catalog.persons.values():
        works = [catalog.works[wid] for wid in person.roles
                 if wid in catalog.works]
        works.sort(key=lambda w: _sort_key_reading(w.sort_reading
                                                   or w.title_reading))
        body_count = sum(1 for w in works if w.is_public_domain)
        out = [f"# {_md(person.name)}"
               + (f"（{_md(person.reading)}）" if person.reading else ""),
               "", "[トップへ](../../README.md)", "",
               "| 項目 | 内容 |", "| --- | --- |",
               f"| 人物ID | {person.person_id} |"]
        if person.romaji:
            out.append(f"| ローマ字 | {_md(person.romaji)} |")
        if person.birth or person.death:
            out.append(f"| 生没年 | {_md(person.birth)} – {_md(person.death)} |")
        out.append(f"| 収録作品 | {len(works)}作"
                   f"（うち本文収録 {body_count}作、"
                   f"書誌のみ {len(works) - body_count}作） |")
        out += ["", "## 作品一覧", "",
                "| 作品名 | 役割 | 文字遣い | 分類 | 公開日 | 本文 |",
                "| --- | --- | --- | --- | --- | --- |"]
        for w in works:
            role = person.roles.get(w.work_id, "")
            body = "あり" if w.is_public_domain else "書誌のみ"
            out.append(f"| [{_md(w.title)}](../../works/{w.work_id}/README.md) "
                       f"| {_md(role)} | {_md(w.kana_type)} | {_md(w.ndc)} "
                       f"| {_md(w.published)} | {body} |")
        _write(root / "authors" / person.person_id / "README.md",
               "\n".join(out) + "\n")

    # --- 作品トップ ---
    for work in catalog.works.values():
        _write(root / "works" / work.work_id / "README.md",
               render_work_page(catalog, work, built.get(work.work_id)))

    # --- data/works.json ---
    data = []
    for work in sorted(catalog.works.values(), key=lambda w: w.work_id):
        data.append({
            "work_id": work.work_id,
            "title": work.title,
            "title_reading": work.title_reading,
            "subtitle": work.subtitle,
            "original_title": work.original_title,
            "first_published": work.first_published,
            "ndc": work.ndc,
            "kana_type": work.kana_type,
            "copyright": work.copyright,
            "public_domain": work.is_public_domain,
            "published": work.published,
            "updated": work.updated,
            "card_url": work.card_url,
            "text_url": work.text_url,
            "upstream_path": work.upstream_path(work.primary_person_id),
            "persons": [{"person_id": pid,
                         "name": catalog.persons[pid].name
                         if pid in catalog.persons else "",
                         "role": role}
                        for pid, role in work.persons],
            "body_included": bool(built.get(work.work_id)),
        })
    _write(root / "data" / "works.json",
           json.dumps(data, ensure_ascii=False, indent=1) + "\n")

    # --- トップREADME ---
    _write(root / "README.md",
           render_portal(stats, author_index_files, title_index_files))
    return stats


def render_work_page(catalog: Catalog, work: Work,
                     built_info: dict | None = None) -> str:
    authors = []
    for pid, role in work.persons:
        name = catalog.persons[pid].name if pid in catalog.persons else pid
        authors.append(f"[{_md(name)}](../../authors/{pid}/README.md)（{_md(role)}）")
    out = [f"# {_md(work.title)}", ""]
    if work.subtitle:
        out += [f"## {_md(work.subtitle)}", ""]
    out += [" / ".join(authors), "", "[トップへ](../../README.md)", "",
            "| 項目 | 内容 |", "| --- | --- |",
            f"| 作品ID | {work.work_id} |"]
    if work.title_reading:
        out.append(f"| 読み | {_md(work.title_reading)} |")
    if work.original_title:
        out.append(f"| 原題 | {_md(work.original_title)} |")
    if work.first_published:
        out.append(f"| 初出 | {_md(work.first_published)} |")
    if work.kana_type:
        out.append(f"| 文字遣い | {_md(work.kana_type)} |")
    if work.ndc:
        out.append(f"| 分類 | {_md(work.ndc)} |")
    out.append(f"| 著作権 | {_md(work.copyright)}"
               + ("（本文収録）" if work.is_public_domain else "（書誌のみ）") + " |")
    if work.published:
        out.append(f"| 公開日 | {_md(work.published)} |")
    if work.updated:
        out.append(f"| 最終更新日 | {_md(work.updated)} |")
    if work.card_url:
        out.append(f"| 図書カード | {work.card_url} |")
    upstream = work.upstream_path(work.primary_person_id)
    if upstream:
        out.append(f"| 原文テキスト | [{upstream}]"
                   f"({UPSTREAM_REPO}/blob/master/{upstream}) |")
    for label, value in (("底本", work.input_edition),
                         ("校正に使用した版", work.proof_edition),
                         ("入力者", work.input_by),
                         ("校正者", work.proof_by)):
        if value:
            out.append(f"| {label} | {_md(value)} |")
    out.append("")

    if not work.is_public_domain:
        out += ["この作品は著作権があるため、本文は収録していません。"
                "図書カードから青空文庫でお読みください。", ""]
        return "\n".join(out)

    out += ["## 本文（Markdown）", ""]
    chapters = (built_info or {}).get("chapters") or []
    if chapters:
        for filename, title in chapters:
            out.append(f"- [{_md(title)}]({filename})")
    else:
        out.append("（本文は構築時に生成されます）")
    out += ["", "## LaTeX", "",
            "- [main.tex](main.tex)（縦書き・文庫判。"
            "PDF化は Actions の pdf ワークフロー、または手元で "
            "`lualatex main.tex`）", ""]
    provenance = (built_info or {}).get("provenance") or []
    if provenance:
        out += ["## 底本・由来", ""]
        out += [f"- {_md(line)}" for line in provenance]
        out.append("")
    return "\n".join(out)


def render_portal(stats: dict, author_files: dict, title_files: dict) -> str:
    def row_links(files: dict) -> str:
        parts = []
        for slug, row_name, _ in _ROWS + [("other", "他", "")]:
            names = files.get(slug) or [f"authors-{slug}.md"]
            parts.append(f"[{row_name}](index/{names[0]})")
        return " / ".join(parts)

    return f"""# 青空文庫 Markdown＋LaTeX版

青空文庫の著作権の切れた作品を、作家名・作品名から辿れて章ごとに読める形に変換したリポジトリです。
本文は Markdown（GitHubでそのまま読める）と LaTeX（縦書き・文庫判で組版できる）の両方を収録しています。
著作権のある作品は書誌情報と図書カードへのリンクのみを載せています。

収録: 全{stats['works']:,}作（本文収録 {stats['public_domain']:,}作、書誌のみ {stats['copyrighted']:,}作）／作家等 {stats['persons']:,}人

## 探す

- 作家から: {row_links(author_files)}
- 作品名から: {row_links(title_files)}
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
- 原文テキストの取得元: [aozorahack/aozorabunko_text]({UPSTREAM_REPO})
- 底本・入力者・校正者などの由来情報は各作品トップに保持しています
- 本リポジトリは青空文庫の公式サービスではありません
"""
