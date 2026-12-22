"""同期・構築スクリプト。

モード:
  bootstrap  全件構築（初回。GitHub Actions 上で実行する想定）
  update     差分更新（manifest のハッシュと比較し、変わった作品だけ再生成）
  index      索引のみ再生成（本文は触らない）
  convert    単一テキストファイルの変換（動作確認用）

取得元:
  - 公式CSV: list_person_all_extended_utf8.zip
  - 上流テキスト: aozorahack/aozorabunko_text（git clone --depth 1）

異常ガード: 作品数・本文収録数が manifest 記録から大きく減っていたら、
何も書かずに失敗する（上流やCSVの異常で全消しになる事故の防止）。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

from . import aozora, catalog as catalog_mod
from .catalog import CSV_URL, Catalog, Work, parse_catalog

UPSTREAM_GIT = "https://github.com/aozorahack/aozorabunko_text.git"
MANIFEST_NAME = "data/manifest.json"
# 前回比でこれ以上減ったら異常とみなす
GUARD_RATIO = 0.98
GUARD_MIN_DROP = 50


class GuardError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 取得
# ---------------------------------------------------------------------------

def fetch_csv_text(cache_dir: Path) -> str:
    cache_dir.mkdir(parents=True, exist_ok=True)
    zip_path = cache_dir / "list_person_all_extended_utf8.zip"
    print(f"CSV取得: {CSV_URL}", file=sys.stderr)
    with urllib.request.urlopen(CSV_URL, timeout=120) as resp:
        zip_path.write_bytes(resp.read())
    with zipfile.ZipFile(io.BytesIO(zip_path.read_bytes())) as zf:
        names = [n for n in zf.namelist() if n.endswith(".csv")]
        if not names:
            raise RuntimeError("CSV zip の中に .csv がありません")
        return zf.read(names[0]).decode("utf-8-sig")


def fetch_upstream(cache_dir: Path) -> Path:
    dest = cache_dir / "aozorabunko_text"
    if (dest / ".git").exists():
        print("上流更新: git pull", file=sys.stderr)
        subprocess.run(["git", "-C", str(dest), "pull", "--ff-only"],
                       check=True)
    else:
        print(f"上流取得: git clone --depth 1 {UPSTREAM_GIT}", file=sys.stderr)
        subprocess.run(["git", "clone", "--depth", "1", UPSTREAM_GIT,
                        str(dest)], check=True)
    return dest


# ---------------------------------------------------------------------------
# 作品ビルド
# ---------------------------------------------------------------------------

def render_main_tex(work: Work, author_names: str, chapter_files: list[str],
                    provenance: list[str]) -> str:
    inputs = "\n".join(rf"\input{{chapters/{Path(f).stem}}}"
                       for f in chapter_files)
    prov = "\n".join(aozora.tex_escape(line) + r"\\" for line in provenance)
    title = aozora.tex_escape(work.title)
    author = aozora.tex_escape(author_names)
    return rf"""% {work.title}（{author_names}）作品ID {work.work_id}
% コンパイル: lualatex main.tex （縦書き・文庫判）
% 横書きにしたい場合は ltjtbook を ltjsbook にし、paper=a5 などに変える
% jlreq は apt の TeX Live 2023（LaTeX 2023-11）では \PushPostHook 未定義で
% コンパイルできないため、luatexja の ltjtbook を使う
\documentclass[fontsize=9pt,paper=a6]{{ltjtbook}}
\usepackage{{../../style/aozora}}
\hypersetup{{unicode,pdftitle={{{title}}},pdfauthor={{{author}}}}}

\title{{{title}}}
\author{{{author}}}
\date{{}}

\begin{{document}}
\maketitle
\tableofcontents

{inputs}

\chapter*{{底本・由来}}
{prov}

\end{{document}}
"""


def build_work(root: Path, catalog: Catalog, work: Work,
               source_text: str, anchors: bool = True,
               para_labels: bool = False,
               max_bytes: int = 400_000) -> dict:
    """1作品分の Markdown 章ファイルと LaTeX を生成し、built 情報を返す。"""
    doc = aozora.parse_document(source_text)
    chunks = aozora.split_chunks(doc, max_bytes=max_bytes, anchors=anchors)
    work_dir = root / "works" / work.work_id
    chapters_dir = work_dir / "chapters"
    chapters_dir.mkdir(parents=True, exist_ok=True)

    # 古い章ファイルを掃除（章数が減った場合の残骸防止）
    for old in work_dir.glob("[0-9][0-9].md"):
        old.unlink()
    for old in chapters_dir.glob("[0-9][0-9].tex"):
        old.unlink()

    chapter_links = []
    tex_files = []
    for chunk in chunks:
        md_name = f"{chunk.index:02d}.md"
        (work_dir / md_name).write_text(
            aozora.render_chunk_md(chunk, work.title, anchors=anchors,
                                   total=len(chunks)),
            encoding="utf-8")
        tex_name = f"{chunk.index:02d}.tex"
        (chapters_dir / tex_name).write_text(
            aozora.render_chunk_tex(chunk, para_labels=para_labels),
            encoding="utf-8")
        chapter_links.append((md_name, chunk.title))
        tex_files.append(tex_name)

    author_names = "、".join(
        catalog.persons[pid].name for pid, role in work.persons
        if pid in catalog.persons and role in ("著者", "作者"))
    if not author_names:
        author_names = "、".join(catalog.persons[pid].name
                                 for pid, _ in work.persons
                                 if pid in catalog.persons)
    (work_dir / "main.tex").write_text(
        render_main_tex(work, author_names, tex_files, doc.provenance),
        encoding="utf-8")
    return {"chapters": chapter_links, "tex": True,
            "provenance": doc.provenance,
            "unknown_notes": len(doc.unknown_notes)}


def _source_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _row_fingerprint(work: Work) -> str:
    payload = json.dumps(
        [work.title, work.copyright, work.text_url, work.updated,
         work.persons], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 異常ガード
# ---------------------------------------------------------------------------

def check_guard(catalog: Catalog, manifest: dict) -> None:
    prev = manifest.get("counts") or {}
    now = {"works": len(catalog.works),
           "public_domain": len(catalog.public_domain_works)}
    for key, current in now.items():
        previous = prev.get(key)
        if previous and current < previous * GUARD_RATIO \
                and previous - current > GUARD_MIN_DROP:
            raise GuardError(
                f"異常ガード: {key} が {previous} → {current} に減少。"
                "上流またはCSVの異常が疑われるため、何も書かずに終了します。")


# ---------------------------------------------------------------------------
# 構築本体
# ---------------------------------------------------------------------------

def build(root: Path, catalog: Catalog, upstream_dir: Path | None,
          mode: str, limit: int | None = None, anchors: bool = True,
          para_labels: bool = False, dry_run: bool = False) -> dict:
    manifest_path = root / MANIFEST_NAME
    manifest = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    check_guard(catalog, manifest)

    old_entries: dict = manifest.get("works") or {}
    new_entries: dict = {}
    built: dict = {}
    changed = skipped = missing = 0

    targets = [w for w in sorted(catalog.works.values(),
                                 key=lambda w: w.work_id)
               if w.is_public_domain]
    if limit:
        targets = targets[:limit]

    for work in targets:
        upstream_rel = work.upstream_path(work.primary_person_id)
        source_path = (upstream_dir / upstream_rel) if upstream_dir and upstream_rel else None
        if source_path is None or not source_path.exists():
            missing += 1
            # 本文が取れなくても書誌ページは作る（built には入れない）
            continue
        data = source_path.read_bytes()
        digest = _source_hash(data)
        fingerprint = _row_fingerprint(work)
        entry = {"sha256": digest, "fingerprint": fingerprint,
                 "upstream_path": upstream_rel}
        new_entries[work.work_id] = entry
        old = old_entries.get(work.work_id) or {}
        work_dir = root / "works" / work.work_id
        if mode == "update" and old.get("sha256") == digest \
                and old.get("fingerprint") == fingerprint \
                and (work_dir / "main.tex").exists():
            skipped += 1
            # 既存の章リンクを復元する
            chapters = sorted(p.name for p in work_dir.glob("[0-9][0-9].md"))
            built[work.work_id] = {
                "chapters": [(name, f"第{i + 1}部" if len(chapters) > 1 else "本文")
                             for i, name in enumerate(chapters)],
                "tex": True, "provenance": []}
            continue
        changed += 1
        if dry_run:
            continue
        info = build_work(root, catalog, work, aozora.decode_bytes(data),
                          anchors=anchors, para_labels=para_labels)
        built[work.work_id] = info

    # 消えた作品・著作権ありに変わった作品の本文を掃除する
    removed = 0
    if mode in ("bootstrap", "update") and not limit and not dry_run:
        keep = {w.work_id for w in catalog.public_domain_works}
        works_root = root / "works"
        if works_root.exists():
            for child in works_root.iterdir():
                if child.is_dir() and child.name not in keep \
                        and child.name not in catalog.works:
                    shutil.rmtree(child)
                    removed += 1
                elif child.is_dir() and child.name in catalog.works \
                        and not catalog.works[child.name].is_public_domain:
                    # 著作権ありに変わった: 本文ファイルだけ消す
                    for p in list(child.glob("[0-9][0-9].md")) + \
                            [child / "main.tex"]:
                        if p.exists():
                            p.unlink()
                    chapters = child / "chapters"
                    if chapters.exists():
                        shutil.rmtree(chapters)
                    removed += 1

    if dry_run:
        return {"changed": changed, "skipped": skipped, "missing": missing,
                "removed": removed, "dry_run": True}

    stats = catalog_mod.generate_indexes(catalog, root, built)
    manifest_out = {
        "counts": {"works": len(catalog.works),
                   "public_domain": len(catalog.public_domain_works),
                   "copyrighted": len(catalog.copyrighted_works),
                   "persons": len(catalog.persons)},
        "works": new_entries if not limit else {**old_entries, **new_entries},
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest_out, ensure_ascii=False,
                                        indent=1) + "\n", encoding="utf-8")
    return {"changed": changed, "skipped": skipped, "missing": missing,
            "removed": removed, "stats": stats}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="青空文庫 readable builder")
    parser.add_argument("mode", choices=["bootstrap", "update", "index",
                                         "convert"])
    parser.add_argument("--root", default=".", help="出力リポジトリのルート")
    parser.add_argument("--cache", default=".cache", help="取得物のキャッシュ")
    parser.add_argument("--csv", help="ローカルのCSVファイル（省略時は取得）")
    parser.add_argument("--upstream", help="上流リポジトリのローカルパス（省略時は取得）")
    parser.add_argument("--limit", type=int, help="対象作品数の上限（検証用）")
    parser.add_argument("--no-anchors", action="store_true",
                        help="Markdown段落アンカーを付けない")
    parser.add_argument("--para-labels", action="store_true",
                        help="LaTeXに段落ラベルを付ける")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("input", nargs="?", help="convert モードの入力テキスト")
    args = parser.parse_args(argv)

    root = Path(args.root)
    cache = Path(args.cache)

    if args.mode == "convert":
        if not args.input:
            parser.error("convert には入力ファイルが必要です")
        data = Path(args.input).read_bytes()
        doc = aozora.parse_document(aozora.decode_bytes(data))
        chunks = aozora.split_chunks(doc, anchors=not args.no_anchors)
        for chunk in chunks:
            print(f"===== {chunk.index:02d}.md : {chunk.title} =====")
            print(aozora.render_chunk_md(chunk, doc.title,
                                         anchors=not args.no_anchors,
                                         total=len(chunks)))
            print(f"===== chapters/{chunk.index:02d}.tex =====")
            print(aozora.render_chunk_tex(chunk,
                                          para_labels=args.para_labels))
        if doc.provenance:
            print("===== 由来 =====")
            print("\n".join(doc.provenance))
        if doc.unknown_notes:
            print(f"未知の注記 {len(doc.unknown_notes)} 件: "
                  f"{doc.unknown_notes[:10]}", file=sys.stderr)
        return 0

    if args.csv:
        csv_text = Path(args.csv).read_text(encoding="utf-8-sig")
    else:
        csv_text = fetch_csv_text(cache)
    catalog = parse_catalog(csv_text)
    print(f"CSV: 全{len(catalog.works)}作 / 著作権なし"
          f"{len(catalog.public_domain_works)}作 / 著作権あり"
          f"{len(catalog.copyrighted_works)}作 / 人物{len(catalog.persons)}人",
          file=sys.stderr)

    if args.mode == "index":
        stats = catalog_mod.generate_indexes(catalog, root, {})
        print(json.dumps(stats, ensure_ascii=False))
        return 0

    upstream_dir = Path(args.upstream) if args.upstream \
        else fetch_upstream(cache)
    try:
        result = build(root, catalog, upstream_dir, mode=args.mode,
                       limit=args.limit, anchors=not args.no_anchors,
                       para_labels=args.para_labels, dry_run=args.dry_run)
    except GuardError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
