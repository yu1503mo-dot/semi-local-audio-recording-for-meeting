"""GitHub Markdown tables keyed by recording ID."""
from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal, get_args

Category = Literal["企業説明会・インターン", "面接の会話・就活対策", "講義", "会議・打ち合わせ",
                   "物語・短い発話", "その他", "動作テスト"]
CATEGORIES = (*get_args(Category), "原文のみ")
START = "<!-- meeting-transcriber:index:start -->"
END = "<!-- meeting-transcriber:index:end -->"
HEADER = "| 記録日時 | タイトル（議事録を開く） | 文字起こし |\n|---|---|---|"
STAMP = r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:_\d{6})?"
ROW = re.compile(r"\| [\d: -]{19} \| (.+) \| \[原文\]\((?:meetings/)?(" + STAMP + r")\.md\) \|")


def safe_title(text):
    text = " ".join(text.split()).translate(str.maketrans("|[]<>\\\x60*_~@#", "｜［］＜＞＼｀＊＿～＠＃"))
    return text[:90].strip() or "内容を特定できない記録"


@dataclass(frozen=True)
class Entry:
    stem: str
    title: str
    category: str

    def row(self, prefix):
        stamp = datetime.strptime(self.stem[:19], "%Y-%m-%d_%H-%M-%S")
        title = self.title
        if self.category != "原文のみ":
            title = f"[{title}]({prefix}{self.stem}_議事録.md)"
        return f"| {stamp:%Y-%m-%d %H:%M:%S} | {title} | [原文]({prefix}{self.stem}.md) |"


def recording(stem, markdown):
    if not markdown:
        return Entry(stem, "原文のみ", "原文のみ")
    heading = markdown.splitlines()[0].removeprefix("# ").strip()
    found = re.search(r"^分類：([^\r\n]+)", markdown, re.M)
    category = found[1] if found and found[1] in get_args(Category) else "その他"
    return Entry(stem, safe_title(heading), category)


def _parse(block, by_date):
    entries = {}
    group = "その他"
    prefix = "" if by_date else "meetings/"
    for line in block.splitlines():
        section = re.fullmatch(r"## (.+)（\d+件）", line)
        if section and section[1] in CATEGORIES:
            group = section[1]
        elif match := ROW.fullmatch(line):
            label, stem = match.groups()
            title = label.removeprefix("[").removesuffix(f"]({prefix}{stem}_議事録.md)")
            entries[stem] = Entry(stem, title, "原文のみ" if label == "原文のみ" else group)
    return entries


def _table(rows, prefix):
    return HEADER + "\n" + "\n".join(r.row(prefix) for r in rows)


def _render(entries, by_date):
    rows = sorted(entries.values(), key=lambda r: r.stem, reverse=True)
    if by_date:
        return "# 記録一覧（新しい順）\n\n[分類別に探す](../README.md)\n\n" + _table(rows, "")
    parts = ["# 文字起こし・議事録の一覧",
             f"全{len(rows)}件。タイトルから議事録、右端の「原文」から文字起こしを開けます。日付は録音ファイルの作成日時です。",
             "[日時順で探す](meetings/README.md)　·　[全ファイル](meetings/)"]
    for group in CATEGORIES:
        subset = [r for r in rows if r.category == group]
        if subset:
            parts.extend([f"## {group}（{len(subset)}件）", _table(subset, "meetings/")])
    return "\n\n".join(parts)


def update(text, entry, by_date):
    newline = "\r\n" if "\r\n" in text else "\n"
    text = text.replace("\r\n", "\n")
    if START in text or END in text:
        if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
            raise ValueError("damaged index markers")
        before, rest = text.split(START)
        block, after = rest.split(END)
        block = block.strip("\n")
    elif text.startswith("# 記録一覧（新しい順）\n" if by_date else "# 文字起こし・議事録の一覧\n") and HEADER in text:
        # Adopt the earlier static archive only if its tables round-trip exactly.
        before, block, after = "", text.rstrip("\n"), "\n"
        if not by_date:
            block = block.replace("\n\nこの一覧は整理時点の記録です。以後の自動バックアップは「全ファイル」に追加されます。", "")
            block = re.sub(r"(?m)^\d{4}年\d+月\d+日〜(?:\d{4}年)?\d+月\d+日の(\d+)件。", r"全\1件。", block)
    else:
        before, block, after = text + ("\n\n" if text else ""), "", "\n"
    entries = _parse(block, by_date)
    if block and _render(entries, by_date) != block:
        raise ValueError("index edited")
    old = entries.get(entry.stem)
    if not old or old.category == "原文のみ" or (
            not by_date and old.category == "その他" and old.title == entry.title
            and entry.category != "原文のみ"):
        entries[entry.stem] = entry
    output = before + START + "\n" + _render(entries, by_date) + "\n" + END + after
    return output.replace("\n", newline)
