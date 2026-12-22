#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每周周报更新。周六运行：

    python3 weekly_report.py

先在 Jira 打开下面的筛选器，用「导出 → Excel（当前域）」把 bug 表下到「下载」：

    https://jira-patac.apps.saic-gm.com/issues/?filter=15201

本周的汇总 sheet 如果已经在，再运行一次不会重新合并，只会按当前规则重算统计、趋势图和周报第 14–18 页。

统计口径
- Cadi：平台/车型/车型年 PVM 正好是下面 6 个之一，其余算 Buick，全部算 JIRA。
- 本周新增：迁入日期在本周一到运行当天之间。
- 累计剩余：迁出状态不是「已迁出」。
- 待集成：累计剩余里，状态是「Resolved 3/4」或「3/4 Reviewed」。
- 解决 = 趋势表上一行的累计剩余 + 本周新增 - 本周累计剩余。
- 本周解决 = 解决 + 待集成。
- P1/P2 页的「处理中」= 该分类剩余的 P1/P2 条数 - 其中的待集成条数。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from xml.dom import minidom

import openpyxl

ROOT = Path("/Users/stanleysun/Documents/Python_repo")
DATA = ROOT / "DataFile"
RTC_NAME = "RTC系统问题汇总--每天更新_2026.xlsx"
RTC_PATH = DATA / RTC_NAME
TREND_NAME = "RTC系统问题趋势说明图.xlsx"
B_PATH = DATA / "b.xlsx"
MERGE_PATH = DATA / "合并结果.xlsx"
BUGMERGE = ROOT / "bugmerge.py"
WEEKLY_DIR = Path(
    "/Users/stanleysun/Library/Mobile Documents/com~apple~CloudDocs/Documents/工作相关/weekly_report"
)
IMAGE_DIR = Path("/Users/stanleysun/Documents/工作相关")
BACKUP_DIR = IMAGE_DIR / "周报备份"
DOWNLOADS = Path.home() / "Downloads"
JIRA_FILTER = "https://jira-patac.apps.saic-gm.com/issues/?filter=15201"

CADI_PVMS = {
    "BEV 3/L232/MY25",
    "BEV 3/L232/MY27",
    "BEV 3/L234/MY27",
    "Crossover/C1UL-2 MEO/MY27",
    "Crossover/C1UL-2/MY25",
    "Crossover/C1UL-2/MY27",
}
PENDING_STATUSES = {"Resolved 3/4", "3/4 Reviewed"}
P12 = {"P1", "P2"}
BRANDS = ("JIRA", "Buick", "Cadi")
P12_TITLES = {
    "Buick": "JIRA Buick 2.0 bug P1 P2 概览",
    "Cadi": "JIRA Cadi Rebuild P1 P2 概览",
}
P12_PICTURE_NAME = "Weekly P1 P2"
RUN_RE = re.compile(r"(<a:t(?:\s[^>]*)?>)(.*?)(</a:t>)", re.S)


def log(message: str) -> None:
    print(message, flush=True)


def run_osascript(script: str) -> str:
    result = subprocess.run(
        ["osascript"],
        input=script,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(detail or "osascript 失败")
    return result.stdout.strip()


def apple_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def can_read(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            handle.read(1)
        return True
    except OSError:
        return False


def weekly_names() -> list[str]:
    if can_read(WEEKLY_DIR):
        return sorted(item.name for item in WEEKLY_DIR.iterdir() if item.is_file())
    script = f'''
    set reportDir to POSIX file "{apple_string(str(WEEKLY_DIR))}"
    tell application "Finder"
      set folderRef to folder reportDir
      set AppleScript's text item delimiters to linefeed
      set names to name of every file of folderRef
      return names as text
    end tell
    '''
    return [line for line in run_osascript(script).splitlines() if line.strip()]


def stage_file(folder: Path, name: str, dest: Path) -> None:
    """把 iCloud 里的文件复制到本地。本机终端能直接读的话就直接复制。"""
    source = folder / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if can_read(source):
        shutil.copy2(source, dest)
        return
    script = f'''
    set srcFile to POSIX file "{apple_string(str(source))}"
    set dstFolder to POSIX file "{apple_string(str(dest.parent))}"
    with timeout of 600 seconds
      tell application "Finder"
        set dup to duplicate file srcFile to folder dstFolder with replacing
        set name of dup to "{apple_string(dest.name)}"
      end tell
    end timeout
    '''
    run_osascript(script)
    if not dest.exists():
        raise RuntimeError(f"没有复制到本地：{name}")


def publish_file(source: Path, folder: Path, name: str) -> None:
    """复制到 iCloud。旧文件只会被新文件整体替换，不会先删掉。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, BACKUP_DIR / name)
    target = folder / name
    if can_read(folder):
        shutil.copy2(source, target)
        return
    with tempfile.TemporaryDirectory(prefix="weekly-publish-") as tmp:
        named = Path(tmp) / name
        shutil.copy2(source, named)
        script = f'''
        set srcFile to POSIX file "{apple_string(str(named))}"
        set dstFolder to POSIX file "{apple_string(str(folder))}"
        with timeout of 1800 seconds
          tell application "Finder"
            duplicate file srcFile to folder dstFolder with replacing
          end tell
        end timeout
        '''
        run_osascript(script)


def report_dates(today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    this_friday = today - dt.timedelta(days=(today.weekday() - 4) % 7)
    monday = this_friday - dt.timedelta(days=4)
    cutoff = this_friday + dt.timedelta(days=1)
    return {
        "today": today,
        "friday": this_friday,
        "monday": monday,
        "cutoff": cutoff,
        "sheet": f"{this_friday.month}月{this_friday.day}日",
        "stamp": this_friday.strftime("%Y%m%d"),
        "label": f"{monday.month}.{monday.day}-{this_friday.month}.{this_friday.day}",
    }


def parse_inbound(value) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    match = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})", str(value).strip())
    if not match:
        return None
    return dt.date(int(match.group(1)), int(match.group(2)), int(match.group(3)))


def norm_pvm(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\t", " ")).strip()


def brand_of(pvm) -> str:
    return "Cadi" if norm_pvm(pvm) in CADI_PVMS else "Buick"


def note_text(pending: int, solved: int) -> str:
    parts = []
    if pending:
        parts.append(f"待集成{pending}")
    if solved:
        parts.append(f"解决{solved}")
    return "，".join(parts) if parts else "解决0"


def load_issue_rows(sheet_name: str) -> list[dict]:
    workbook = openpyxl.load_workbook(RTC_PATH, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet_name]
        iterator = worksheet.iter_rows(values_only=True)
        header = [str(cell).strip() if cell is not None else "" for cell in next(iterator)]
        index = {name: pos for pos, name in enumerate(header)}
        rows = []
        for raw in iterator:
            if not raw or raw[index["关键字"]] in (None, ""):
                continue
            rows.append({name: raw[pos] if pos < len(raw) else None for name, pos in index.items()})
        return rows
    finally:
        workbook.close()


def compute_stats(rows: list[dict], monday: dt.date, today: dt.date, previous: dict[str, int]) -> dict:
    grouped = {name: [] for name in BRANDS}
    for row in rows:
        grouped["JIRA"].append(row)
        grouped[brand_of(row["平台/车型/车型年 PVM"])].append(row)

    stats = {}
    for name in BRANDS:
        subset = grouped[name]
        fresh = []
        remaining = []
        for row in subset:
            inbound = parse_inbound(row.get("迁入日期"))
            if inbound is not None and monday <= inbound <= today:
                fresh.append(row)
            if str(row.get("迁出状态") or "").strip() != "已迁出":
                remaining.append(row)
        pending_rows = [row for row in remaining if str(row.get("状态") or "").strip() in PENDING_STATUSES]
        p12_rows = [row for row in remaining if str(row.get("优先级") or "").strip() in P12]
        p12_pending = [row for row in p12_rows if str(row.get("状态") or "").strip() in PENDING_STATUSES]
        solved = previous[name] + len(fresh) - len(remaining)
        stats[name] = {
            "new": len(fresh),
            "remain": len(remaining),
            "solved": solved,
            "pending": len(pending_rows),
            "resolved": solved + len(pending_rows),
            "note": note_text(len(pending_rows), solved),
            "p12": len(p12_rows),
            "p12_pending": len(p12_pending),
            "p12_open": len(p12_rows) - len(p12_pending),
            "p12_rows": p12_rows,
        }
    return stats


class JiraHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell).strip().replace("\n", " "))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def find_jira_export(today: dt.date, monday: dt.date, explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.exists():
            raise RuntimeError(f"找不到指定的导出文件：{path}")
        return path
    candidates = []
    for path in DOWNLOADS.glob("*.xls"):
        if "jira" not in path.name.lower():
            continue
        modified = dt.date.fromtimestamp(path.stat().st_mtime)
        if modified >= monday:
            candidates.append(path)
    if not candidates:
        raise RuntimeError(
            "下载目录里没有本周的 Jira Excel。请打开筛选器，选「导出 → Excel（当前域）」后再运行：\n"
            f"  {JIRA_FILTER}"
        )
    return max(candidates, key=lambda item: item.stat().st_mtime)


def write_b_xlsx(export_path: Path) -> int:
    parser = JiraHtmlParser()
    parser.feed(export_path.read_text(encoding="utf-8", errors="replace"))
    if len(parser.rows) < 5:
        raise RuntimeError(f"导出的表格行数不对：{export_path.name}")
    kept = parser.rows[3:-1]
    header = kept[0]
    if "关键字" not in header:
        raise RuntimeError("导出表里没有「关键字」列，请确认导出的是「Excel（当前域）」")
    keys = [row[0] for row in kept[1:]]
    if len(keys) != len(set(keys)):
        raise RuntimeError("导出表的关键字有重复，已停止，避免合并写错")
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = "Sheet1"
    full_header = header + ["迁入日期", "迁出状态"]
    for col, name in enumerate(full_header, 1):
        worksheet.cell(1, col, name)
    for row_index, row in enumerate(kept[1:], 2):
        for col, value in enumerate(row + ["", ""], 1):
            worksheet.cell(row_index, col, value)
    workbook.save(B_PATH)
    return len(kept) - 1


def last_sheet_name() -> str:
    workbook = openpyxl.load_workbook(RTC_PATH, read_only=True)
    try:
        return workbook.sheetnames[-1]
    finally:
        workbook.close()


def sheet_exists(name: str) -> bool:
    workbook = openpyxl.load_workbook(RTC_PATH, read_only=True)
    try:
        return name in workbook.sheetnames
    finally:
        workbook.close()


def append_merge_sheet(sheet_name: str) -> None:
    base = openpyxl.load_workbook(RTC_PATH)
    source = openpyxl.load_workbook(MERGE_PATH, data_only=True)
    try:
        if sheet_name in base.sheetnames:
            return
        incoming = source.active
        worksheet = base.create_sheet(sheet_name)
        for row in incoming.iter_rows():
            for cell in row:
                if cell.value is not None:
                    worksheet.cell(cell.row, cell.column, cell.value)
        base.save(RTC_PATH)
    finally:
        source.close()
        base.close()


def import_jira(dates: dict, export: str | None) -> None:
    previous = last_sheet_name()
    if previous == dates["sheet"]:
        raise RuntimeError(f"汇总表最后一个 sheet 已经是 {previous}，但内容检查未通过")
    export_path = find_jira_export(dates["today"], dates["monday"], export)
    count = write_b_xlsx(export_path)
    log(f"使用导出文件 {export_path.name}，有效 bug {count} 条")
    log(f"对照上一张表 {previous} 运行合并")
    subprocess.run([sys.executable, str(BUGMERGE), previous], check=True)
    append_merge_sheet(dates["sheet"])
    publish_file(RTC_PATH, WEEKLY_DIR, RTC_NAME)
    log(f"汇总表已写入 sheet {dates['sheet']}，并覆盖到周报目录")


def parse_shared_strings(xml: str) -> list[str]:
    items = re.findall(r"<si\b[^>]*>(.*?)</si>", xml, flags=re.S)
    return ["".join(re.findall(r"<t[^>]*>(.*?)</t>", item, flags=re.S)) for item in items]


def ensure_shared_string(xml: str, text: str) -> tuple[str, int]:
    texts = parse_shared_strings(xml)
    if text in texts:
        return xml, texts.index(text)
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    xml = xml.replace("</sst>", f"<si><t>{escaped}</t></si></sst>")
    count = len(texts) + 1
    xml = re.sub(r'uniqueCount="\d+"', f'uniqueCount="{count}"', xml, count=1)
    xml = re.sub(r'\bcount="\d+"', f'count="{count}"', xml, count=1)
    return xml, len(texts)


def worksheet_map(files: dict[str, bytes]) -> dict[str, str]:
    workbook = files["xl/workbook.xml"].decode("utf-8")
    rels = files["xl/_rels/workbook.xml.rels"].decode("utf-8")
    mapping = {}
    for name, rel_id in re.findall(r'<sheet[^>]*name="([^"]+)"[^>]*r:id="([^"]+)"', workbook):
        target = re.search(rf'Id="{rel_id}"[^>]*Target="([^"]+)"', rels)
        if target:
            mapping[name] = posixpath.normpath(posixpath.join("xl", target.group(1)))
    return mapping


def chart_for_sheet(files: dict[str, bytes], sheet_path: str) -> str:
    rel_path = posixpath.join(posixpath.dirname(sheet_path), "_rels", posixpath.basename(sheet_path) + ".rels")
    rels = files[rel_path].decode("utf-8")
    drawing = re.search(r'Target="([^"]*drawing[^"]+)"', rels).group(1)
    drawing_path = posixpath.normpath(posixpath.join(posixpath.dirname(sheet_path), drawing))
    drawing_rels = posixpath.join(
        posixpath.dirname(drawing_path), "_rels", posixpath.basename(drawing_path) + ".rels"
    )
    chart = re.search(r'Target="([^"]*chart[^"]+)"', files[drawing_rels].decode("utf-8")).group(1)
    return posixpath.normpath(posixpath.join(posixpath.dirname(drawing_path), chart))


def row_cells(row_xml: str, strings: list[str]) -> dict[str, str]:
    found = {}
    for match in re.finditer(r'<c r="([A-Z]+)\d+"([^>]*)>(.*?)</c>', row_xml, flags=re.S):
        column, attrs, inner = match.group(1), match.group(2), match.group(3)
        value = re.search(r"<v>(.*?)</v>", inner, flags=re.S)
        if not value:
            found[column] = ""
            continue
        raw = value.group(1)
        if 't="s"' in attrs:
            found[column] = strings[int(raw)] if raw.isdigit() and int(raw) < len(strings) else raw
        else:
            found[column] = raw
    return found


def week_rows(sheet_xml: str, strings: list[str]) -> list[dict]:
    rows = []
    for match in re.finditer(r'<row r="(\d+)"[^>]*>.*?</row>', sheet_xml, flags=re.S):
        cells = row_cells(match.group(0), strings)
        if re.fullmatch(r"W\d+", cells.get("B", "")):
            rows.append({"row": int(match.group(1)), "cells": cells, "xml": match.group(0)})
    return rows


def set_number_cell(row_xml: str, ref: str, value: int) -> str:
    updated, count = re.subn(
        rf'(<c r="{ref}"[^>]*>\s*<v>)[^<]*(</v>)',
        rf"\g<1>{value}\2",
        row_xml,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"找不到数值单元格 {ref}")
    return updated


def set_text_cell(row_xml: str, ref: str, index: int) -> str:
    updated, count = re.subn(
        rf'(<c r="{ref}"[^>]*t="s"[^>]*>\s*<v>)\d+(</v>)',
        rf"\g<1>{index}\2",
        row_xml,
        count=1,
    )
    if count != 1:
        raise RuntimeError(f"找不到文本单元格 {ref}")
    return updated


def shift_row_xml(row_xml: str, old: int, new: int) -> str:
    row_xml = re.sub(rf'<row r="{old}"', f'<row r="{new}"', row_xml, count=1)
    return re.sub(rf'r="([A-Z]){old}"', rf'r="\g<1>{new}"', row_xml)


def put_row(sheet_xml: str, row_number: int, row_xml: str) -> str:
    existing = re.search(rf'<row r="{row_number}"[^>]*>.*?</row>', sheet_xml, flags=re.S)
    if existing:
        return sheet_xml[: existing.start()] + row_xml + sheet_xml[existing.end() :]
    return sheet_xml.replace("</sheetData>", row_xml + "</sheetData>", 1)


def bump_dimension(sheet_xml: str, row_number: int) -> str:
    def replace(match: re.Match) -> str:
        start, end = match.group(1).split(":")
        end_match = re.match(r"([A-Z]+)(\d+)", end)
        if end_match and int(end_match.group(2)) < row_number:
            end = f"{end_match.group(1)}{row_number}"
        return f'<dimension ref="{start}:{end}"'

    return re.sub(r'<dimension ref="([^"]+)"', replace, sheet_xml, count=1)


def fill_row(row_xml: str, row_number: int, values: dict, shared_xml: str) -> tuple[str, str]:
    shared_xml, a_index = ensure_shared_string(shared_xml, values["A"])
    shared_xml, b_index = ensure_shared_string(shared_xml, values["B"])
    shared_xml, f_index = ensure_shared_string(shared_xml, values["F"])
    row_xml = set_text_cell(row_xml, f"A{row_number}", a_index)
    row_xml = set_text_cell(row_xml, f"B{row_number}", b_index)
    row_xml = set_number_cell(row_xml, f"C{row_number}", values["C"])
    row_xml = set_number_cell(row_xml, f"D{row_number}", values["D"])
    row_xml = set_number_cell(row_xml, f"E{row_number}", values["E"])
    row_xml = set_text_cell(row_xml, f"F{row_number}", f_index)
    return row_xml, shared_xml


def replace_last_value(block: str, value: str) -> str:
    return re.sub(
        r"(<c:pt idx=\"\d+\"><c:v>)[^<]*(</c:v></c:pt>)(?!.*<c:pt )",
        rf"\g<1>{value}\2",
        block,
        count=1,
        flags=re.S,
    )


def append_cache_point(block: str, value: str, closing: str) -> str:
    count_match = re.search(r'<c:ptCount val="(\d+)"/>', block)
    count = int(count_match.group(1))
    block = block.replace(f'<c:ptCount val="{count}"/>', f'<c:ptCount val="{count + 1}"/>', 1)
    point = f'<c:pt idx="{count}"><c:v>{value}</c:v></c:pt>'
    return block.replace(closing, point + closing)


def sync_chart(xml: str, row_number: int, week_code: str, values: list[int]) -> str:
    end_match = re.search(r"\$B\$2:\$B\$(\d+)", xml)
    if not end_match:
        raise RuntimeError("图表里没有周次数据范围")
    end_row = int(end_match.group(1))
    if end_row == row_number:
        def refresh_numbers(match: re.Match) -> str:
            refresh_numbers.index += 1
            if refresh_numbers.index > 3:
                return match.group(0)
            return replace_last_value(match.group(0), str(values[refresh_numbers.index - 1]))

        refresh_numbers.index = 0
        return re.sub(r"<c:numCache>.*?</c:numCache>", refresh_numbers, xml, flags=re.S)
    if end_row != row_number - 1:
        raise RuntimeError(f"图表数据停在第 {end_row} 行，无法接到第 {row_number} 行")
    for column in "BCDE":
        xml = xml.replace(f"${column}${end_row}", f"${column}${row_number}")

    def grow_categories(match: re.Match) -> str:
        block = match.group(0)
        if re.search(r'<c:ptCount val="1"/>', block):
            return block
        return append_cache_point(block, week_code, "</c:strCache>")

    xml = re.sub(r"<c:strCache>.*?</c:strCache>", grow_categories, xml, flags=re.S)
    sequence = iter(values)

    def grow_values(match: re.Match) -> str:
        block = match.group(0)
        if re.search(r'<c:ptCount val="1"/>', block):
            return block
        return append_cache_point(block, str(next(sequence)), "</c:numCache>")

    return re.sub(r"<c:numCache>.*?</c:numCache>", grow_values, xml, flags=re.S)


def upsert_trend(path: Path, dates: dict, stats: dict) -> tuple[dict[str, int], bool]:
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
        infos = archive.infolist()
    shared_xml = files["xl/sharedStrings.xml"].decode("utf-8")
    strings = parse_shared_strings(shared_xml)
    sheets = worksheet_map(files)
    previous = {}
    changed = False
    for name in BRANDS:
        sheet_xml = files[sheets[name]].decode("utf-8")
        weeks = week_rows(sheet_xml, parse_shared_strings(shared_xml))
        if not weeks:
            raise RuntimeError(f"{name} 里没有周次数据")
        current = next((item for item in weeks if item["cells"].get("A") == dates["label"]), None)
        if current is None:
            base = weeks[-1]
            row_number = base["row"] + 1
            week_code = f"W{int(base['cells']['B'][1:]) + 1}"
            previous[name] = int(float(base["cells"]["D"]))
            row_xml = shift_row_xml(base["xml"], base["row"], row_number)
            extending = True
        else:
            earlier = [item for item in weeks if item["row"] < current["row"]]
            previous[name] = int(float(earlier[-1]["cells"]["D"]))
            row_number = current["row"]
            week_code = current["cells"]["B"]
            row_xml = current["xml"]
            extending = False
        item = stats[name]
        desired = {
            "A": dates["label"],
            "B": week_code,
            "C": item["new"],
            "D": item["remain"],
            "E": item["resolved"],
            "F": item["note"],
        }
        if current is not None and all(str(current["cells"].get(key)) == str(value) for key, value in desired.items()):
            continue
        row_xml, shared_xml = fill_row(row_xml, row_number, desired, shared_xml)
        sheet_xml = put_row(sheet_xml, row_number, row_xml)
        sheet_xml = bump_dimension(sheet_xml, row_number)
        files[sheets[name]] = sheet_xml.encode("utf-8")
        chart_path = chart_for_sheet(files, sheets[name])
        chart_xml = sync_chart(
            files[chart_path].decode("utf-8"),
            row_number,
            week_code,
            [item["new"], item["remain"], item["resolved"]],
        )
        files[chart_path] = chart_xml.encode("utf-8")
        changed = True
        if extending:
            dates["week_code"] = week_code
    files["xl/sharedStrings.xml"] = shared_xml.encode("utf-8")
    if changed:
        temporary = path.with_suffix(".tmp.xlsx")
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(temporary, "w") as target:
            original = {item.filename: item for item in source.infolist()}
            for item in infos:
                target.writestr(original[item.filename], files[item.filename])
        os.replace(temporary, path)
        if zipfile.ZipFile(path).testzip() is not None:
            raise RuntimeError("趋势表写入后校验失败")
    return previous, changed


def export_charts(workbook: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    swift = r'''
import AppKit
let dest = CommandLine.arguments[1]
let pb = NSPasteboard.general
if let data = pb.data(forType: .tiff) {
    try! data.write(to: URL(fileURLWithPath: dest))
    exit(0)
}
fputs("clipboard has no chart image\n", stderr)
exit(1)
'''
    swift_path = Path(tempfile.gettempdir()) / "weekly_saveclip.swift"
    swift_path.write_text(swift, encoding="utf-8")
    for name in BRANDS:
        script = f'''
        set srcFile to POSIX file "{apple_string(str(workbook))}"
        tell application "Microsoft Excel"
          set display alerts to false
          set wb to open workbook workbook file name srcFile
          refresh (chart of chart object 1 of worksheet "{name}" of wb)
          copy picture (chart object 1 of worksheet "{name}" of wb) appearance screen format picture
          close wb saving no
        end tell
        '''
        run_osascript(script)
        tiff = dest_dir / f"{name}.tiff"
        subprocess.run(["swift", str(swift_path), str(tiff)], check=True)
        subprocess.run(
            ["sips", "-s", "format", "png", str(tiff), "--out", str(dest_dir / f"{name}.png")],
            check=True,
            capture_output=True,
        )
        tiff.unlink(missing_ok=True)
        log(f"已导出趋势图 {name}.png")


def render_table(rows: list[list[str]], dest: Path) -> None:
    swift = r'''
import AppKit
let payload = try! Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
let obj = try! JSONSerialization.jsonObject(with: payload) as! [String: Any]
let rows = obj["rows"] as! [[String]]
let out = obj["out"] as! String
let headers = ["关键字", "概要", "优先级", "状态", "平台/车型/车型年 PVM", "经办人"]
let widths: [CGFloat] = [230, 680, 150, 250, 520, 280]
let width = widths.reduce(0, +) + 2
let headerH: CGFloat = 72
let rowH: CGFloat = rows.isEmpty ? 90 : 160
let height = headerH + (rows.isEmpty ? rowH : CGFloat(rows.count) * rowH) + 2
let size = NSSize(width: width, height: height)
let image = NSImage(size: size)
image.lockFocus()
NSColor.white.setFill()
NSRect(origin: .zero, size: size).fill()
let font = NSFont(name: "PingFang SC", size: 28) ?? NSFont.systemFont(ofSize: 28)
let para = NSMutableParagraphStyle()
para.lineBreakMode = .byWordWrapping
func draw(_ cells: [String], yTop: CGFloat, h: CGFloat, used: NSFont, fill: NSColor) {
    fill.setFill()
    NSRect(x: 0, y: height - yTop - h, width: width, height: h).fill()
    let attrs: [NSAttributedString.Key: Any] = [.font: used, .foregroundColor: NSColor.black, .paragraphStyle: para]
    var x: CGFloat = 1
    for (i, w) in widths.enumerated() {
        let text = i < cells.count ? cells[i] : ""
        (text as NSString).draw(in: NSRect(x: x + 8, y: height - yTop - h + 16, width: w - 16, height: h - 20), withAttributes: attrs)
        x += w
    }
    NSColor(calibratedWhite: 0.72, alpha: 1).setStroke()
    let path = NSBezierPath(); path.lineWidth = 1
    path.move(to: NSPoint(x: 0, y: height - yTop)); path.line(to: NSPoint(x: width, y: height - yTop))
    path.move(to: NSPoint(x: 0, y: height - yTop - h)); path.line(to: NSPoint(x: width, y: height - yTop - h))
    var xx: CGFloat = 0
    for w in widths {
        path.move(to: NSPoint(x: xx, y: height - yTop - h)); path.line(to: NSPoint(x: xx, y: height - yTop)); xx += w
    }
    path.stroke()
}
draw(headers, yTop: 0, h: headerH, used: NSFont.boldSystemFont(ofSize: 28), fill: NSColor(calibratedRed: 0.93, green: 0.94, blue: 0.96, alpha: 1))
if rows.isEmpty {
    draw(["无 P1/P2 记录", "", "", "", "", ""], yTop: headerH, h: rowH, used: font, fill: .white)
} else {
    for (i, row) in rows.enumerated() {
        draw(row, yTop: headerH + CGFloat(i) * rowH, h: rowH, used: font, fill: .white)
    }
}
image.unlockFocus()
let tiff = image.tiffRepresentation!
let rep = NSBitmapImageRep(data: tiff)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
'''
    folder = dest.parent
    folder.mkdir(parents=True, exist_ok=True)
    swift_path = folder / "weekly_table.swift"
    payload_path = folder / "weekly_table.json"
    swift_path.write_text(swift, encoding="utf-8")
    payload_path.write_text(json.dumps({"rows": rows, "out": str(dest)}, ensure_ascii=False), encoding="utf-8")
    subprocess.run(["swift", str(swift_path), str(payload_path)], check=True)


def p12_table(rows: list[dict]) -> list[list[str]]:
    table = []
    for row in rows:
        table.append([
            str(row.get("关键字") or ""),
            str(row.get("概要") or ""),
            str(row.get("优先级") or ""),
            str(row.get("状态") or ""),
            norm_pvm(row.get("平台/车型/车型年 PVM")),
            str(row.get("经办人") or ""),
        ])
    return table


def png_size(path: Path) -> tuple[int, int]:
    header = path.read_bytes()[:24]
    return int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")


def slide_kind(texts: list[str]) -> tuple[str, str] | None:
    blob = "".join(texts)
    # 标题可能拆成多个文本段。不能把所有提到 P1 P2 的页面都当作 Buick 概览。
    compact = "".join(blob.split()).casefold()
    for brand, title in P12_TITLES.items():
        if title.replace(" ", "").casefold() in compact:
            return ("p12", brand)
    if "本周累计新增" in blob:
        if "Cadi" in blob:
            return ("chart", "Cadi")
        if "Buick" in blob:
            return ("chart", "Buick")
        return ("chart", "JIRA")
    return None


def rewrite_runs(xml: str, texts: list[str]) -> str:
    matches = list(RUN_RE.finditer(xml))
    if len(matches) != len(texts):
        raise RuntimeError("幻灯片文字数量对不上")
    pieces = []
    cursor = 0
    for match, text in zip(matches, texts):
        pieces.append(xml[cursor : match.start(2)])
        pieces.append(text)
        cursor = match.end(2)
    pieces.append(xml[cursor:])
    return "".join(pieces)


def update_overview_text(texts: list[str], item: dict) -> list[str]:
    updated = list(texts)
    labels = {
        "剩余": str(item["remain"]),
        "本周累计新增": str(item["new"]),
        "处理转出": str(item["solved"]),
        "待集成": str(item["pending"]),
    }
    for index, text in enumerate(updated[:-1]):
        if not updated[index + 1].strip().isdigit():
            continue
        for label, value in labels.items():
            if label in text:
                updated[index + 1] = value
                break
    return updated


def update_p12_text(texts: list[str], item: dict) -> list[str]:
    updated = list(texts)
    for index, text in enumerate(updated):
        if re.search(r"bug\s*\d+", text):
            updated[index] = re.sub(r"bug\s*\d+", f"bug {item['p12']}", text)
        if "个待集成" in text and index > 0 and updated[index - 1].strip().isdigit():
            updated[index - 1] = str(item["p12_pending"])
        if "个处理中" in text and index > 0 and updated[index - 1].strip().isdigit():
            updated[index - 1] = str(item["p12_open"])
    return updated


def image_references(files: dict[str, bytes]) -> Counter[str]:
    """同一张图片可能被多个页面、母版或版式引用。"""
    counts = Counter()
    for name, data in files.items():
        if not name.endswith(".rels"):
            continue
        folder = posixpath.dirname(posixpath.dirname(name))
        for rel in minidom.parseString(data).getElementsByTagName("Relationship"):
            if rel.getAttribute("Type").endswith("/image"):
                target = posixpath.join(folder, rel.getAttribute("Target"))
                counts[posixpath.normpath(target).lstrip("/")] += 1
    return counts


def add_table_picture(slide: minidom.Document) -> minidom.Element:
    def add(parent, tag, **attrs):
        node = slide.createElement(tag)
        for key, value in attrs.items():
            node.setAttribute(key, value)
        parent.appendChild(node)
        return node

    ids = [int(node.getAttribute("id")) for node in slide.getElementsByTagName("p:cNvPr")]
    tree = slide.getElementsByTagName("p:spTree")[0]
    pic = slide.createElement("p:pic")
    extensions = next((node for node in tree.childNodes if node.nodeName == "p:extLst"), None)
    tree.insertBefore(pic, extensions)
    props = add(pic, "p:nvPicPr")
    add(props, "p:cNvPr", id=str(max(ids, default=0) + 1))
    add(add(props, "p:cNvPicPr"), "a:picLocks", noChangeAspect="1")
    add(props, "p:nvPr")
    fill = add(pic, "p:blipFill")
    add(fill, "a:blip")
    add(add(fill, "a:stretch"), "a:fillRect")
    shape = add(pic, "p:spPr")
    transform = add(shape, "a:xfrm")
    add(transform, "a:off")
    add(transform, "a:ext")
    add(add(shape, "a:prstGeom", prst="rect"), "a:avLst")
    return pic


def report_picture(slide: minidom.Document, size: tuple[int, int], table: Path | None) -> minidom.Element:
    """旧模板的正文图横跨大半页。右上角装饰图即使面积最大也不能替换。"""
    width, height = size
    top = height // 3
    candidates = []
    for pic in slide.getElementsByTagName("p:pic"):
        if pic.parentNode.nodeName != "p:spTree":
            continue
        transforms = pic.getElementsByTagName("a:xfrm")
        if not transforms or not pic.getElementsByTagName("a:blip"):
            continue
        off = transforms[0].getElementsByTagName("a:off")[0]
        ext = transforms[0].getElementsByTagName("a:ext")[0]
        x, y = int(off.getAttribute("x")), int(off.getAttribute("y"))
        if x >= width // 2 and y < height // 4:
            top = max(top, y + int(ext.getAttribute("cy")) + height // 50)
            continue
        marked = pic.getElementsByTagName("p:cNvPr")[0].getAttribute("name") == P12_PICTURE_NAME
        cx, cy = int(ext.getAttribute("cx")), int(ext.getAttribute("cy"))
        if marked or (y >= height // 4 and cx >= width // 2):
            candidates.append((marked, cx * cy, pic))
    picture = max(candidates, key=lambda item: item[:2])[2] if candidates else None
    if table is None:
        if picture is None:
            raise RuntimeError("概览页缺少正文趋势图")
        return picture

    if picture is None:
        picture = add_table_picture(slide)
    # 重新生成整张表，去掉旧截图的裁剪，并按比例放在页眉下方。
    for crop in picture.getElementsByTagName("a:srcRect"):
        crop.parentNode.removeChild(crop)
    picture.getElementsByTagName("p:cNvPr")[0].setAttribute("name", P12_PICTURE_NAME)
    image_w, image_h = png_size(table)
    if top >= height * 0.96:
        raise RuntimeError("概览页的页眉下方没有空间放明细表")
    scale = min(width * 0.95 / image_w, (height * 0.96 - top) / image_h)
    cx, cy = round(image_w * scale), round(image_h * scale)
    transform = picture.getElementsByTagName("a:xfrm")[0]
    off = transform.getElementsByTagName("a:off")[0]
    ext = transform.getElementsByTagName("a:ext")[0]
    off.setAttribute("x", str((width - cx) // 2))
    off.setAttribute("y", str(top))
    ext.setAttribute("cx", str(cx))
    ext.setAttribute("cy", str(cy))
    return picture


def set_picture_image(
    files: dict[str, bytes], refs: Counter[str], slide_id: str, picture: minidom.Element, image: Path
) -> None:
    rels_name = f"ppt/slides/_rels/{slide_id}.xml.rels"
    rels = minidom.parseString(files[rels_name])
    links = {rel.getAttribute("Id"): rel for rel in rels.getElementsByTagName("Relationship")}
    blip = picture.getElementsByTagName("a:blip")[0]
    rid = blip.getAttribute("r:embed")
    # 只有本页这一个图形独占的 PNG 才能原地更新。
    blips = picture.ownerDocument.getElementsByTagName("a:blip")
    if rid in links and sum(node.getAttribute("r:embed") == rid for node in blips) == 1:
        target = links[rid].getAttribute("Target")
        media = posixpath.normpath(posixpath.join("ppt/slides", target)).lstrip("/")
        if media in files and media.endswith(".png") and refs[media] == 1:
            files[media] = image.read_bytes()
            return

    index = 1
    while f"rId{index}" in links or f"ppt/media/{slide_id}_{index}.png" in files:
        index += 1
    rid = f"rId{index}"
    filename = f"{slide_id}_{index}.png"
    rel = rels.createElement("Relationship")
    rel.setAttribute("Id", rid)
    rel.setAttribute("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
    rel.setAttribute("Target", f"../media/{filename}")
    rels.documentElement.appendChild(rel)
    blip.setAttribute("r:embed", rid)
    files[rels_name] = rels.toxml(encoding="UTF-8", standalone=True)
    files[f"ppt/media/{filename}"] = image.read_bytes()
    types = minidom.parseString(files["[Content_Types].xml"])
    if not any(node.getAttribute("Extension").lower() == "png" for node in types.getElementsByTagName("Default")):
        png = types.createElement("Default")
        png.setAttribute("Extension", "png")
        png.setAttribute("ContentType", "image/png")
        types.documentElement.appendChild(png)
        files["[Content_Types].xml"] = types.toxml(encoding="UTF-8", standalone=True)


def replace_date_runs(xml: str, old: dt.date, new: dt.date) -> str:
    pairs = {
        f"{old.year}/{old.month}/{old.day:02d}": f"{new.year}/{new.month}/{new.day:02d}",
        f"{old.month}/{old.day:02d}": f"{new.month}/{new.day:02d}",
    }

    def replace(match: re.Match) -> str:
        text = match.group(2)
        return match.group(1) + pairs.get(text, text) + match.group(3)

    return RUN_RE.sub(replace, xml)


def latest_ppt_name(names: list[str]) -> str:
    dated = []
    for name in names:
        match = re.search(r"(\d{8})\.pptx$", name)
        if match:
            dated.append((match.group(1), name))
    if not dated:
        raise RuntimeError("周报目录里没有带日期的 pptx")
    return max(dated)[1]


def update_ppt(path: Path, dates: dict, stats: dict, images: Path, shift_dates: bool, source_friday: dt.date | None) -> None:
    with zipfile.ZipFile(path) as archive:
        infos = {item.filename: item for item in archive.infolist()}
        files = {name: archive.read(name) for name in infos}
    size = minidom.parseString(files["ppt/presentation.xml"]).getElementsByTagName("p:sldSz")[0]
    slide_size = int(size.getAttribute("cx")), int(size.getAttribute("cy"))
    refs = image_references(files)
    if shift_dates and source_friday is not None:
        old_cutoff = source_friday + dt.timedelta(days=1)
        for name in list(files):
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", name):
                files[name] = replace_date_runs(
                    files[name].decode("utf-8"), old_cutoff, dates["cutoff"]
                ).encode("utf-8")
    tables = {}
    for brand in P12_TITLES:
        picture = images / f"{brand}_p12.png"
        render_table(p12_table(stats[brand]["p12_rows"]), picture)
        tables[brand] = picture
    for name in list(files):
        match = re.fullmatch(r"ppt/slides/(slide\d+)\.xml", name)
        if not match:
            continue
        xml = files[name].decode("utf-8")
        texts = [item[1] for item in RUN_RE.findall(xml)]
        kind = slide_kind(texts)
        if kind is None:
            continue
        mode, brand = kind
        if mode == "chart":
            texts = update_overview_text(texts, stats[brand])
            image = images / f"{brand}.png"
        else:
            texts = update_p12_text(texts, stats[brand])
            image = tables[brand]
        slide = minidom.parseString(rewrite_runs(xml, texts))
        picture = report_picture(slide, slide_size, image if mode == "p12" else None)
        set_picture_image(files, refs, match.group(1), picture, image)
        files[name] = slide.toxml(encoding="UTF-8", standalone=True)
    temporary = path.with_suffix(".tmp.pptx")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for name, data in files.items():
            target.writestr(infos.get(name, name), data)
    os.replace(temporary, path)
    if zipfile.ZipFile(path).testzip() is not None:
        raise RuntimeError("周报写入后校验失败")


def print_summary(dates: dict, stats: dict) -> None:
    log("")
    log(f"本周 {dates['label']}  sheet {dates['sheet']}  截止日期 {dates['cutoff'].month}/{dates['cutoff'].day:02d}")
    log(f"{'分类':<8}{'新增':>6}{'剩余':>6}{'解决':>6}{'待集成':>8}{'本周解决':>8}{'P1P2':>6}{'其中待集成':>10}")
    for name in BRANDS:
        item = stats[name]
        log(
            f"{name:<8}{item['new']:>6}{item['remain']:>6}{item['solved']:>6}"
            f"{item['pending']:>8}{item['resolved']:>8}{item['p12']:>6}{item['p12_pending']:>10}"
        )


def self_test() -> None:
    """在临时副本上追加一周，确认趋势表不会把图表范围接错。"""
    with tempfile.TemporaryDirectory(prefix="weekly-selftest-") as folder:
        source = Path(folder) / TREND_NAME
        stage_file(WEEKLY_DIR, TREND_NAME, source)
        fake_dates = {
            "label": "12.14-12.18",
            "sheet": "12月18日",
            "today": dt.date(2026, 12, 19),
            "friday": dt.date(2026, 12, 18),
            "monday": dt.date(2026, 12, 14),
            "cutoff": dt.date(2026, 12, 19),
            "stamp": "20261218",
        }
        stats = {
            name: {
                "new": 1,
                "remain": 2,
                "solved": 3,
                "pending": 4,
                "resolved": 7,
                "note": "待集成4，解决3",
                "p12": 0,
                "p12_pending": 0,
                "p12_open": 0,
                "p12_rows": [],
            }
            for name in BRANDS
        }
        _, changed = upsert_trend(source, fake_dates, stats)
        if not changed:
            raise RuntimeError("自检没有写入新的一周")
        with zipfile.ZipFile(source) as archive:
            packaged = {name: archive.read(name) for name in archive.namelist()}
        strings = parse_shared_strings(packaged["xl/sharedStrings.xml"].decode("utf-8"))
        mapping = worksheet_map(packaged)
        for name in BRANDS:
            weeks = week_rows(packaged[mapping[name]].decode("utf-8"), strings)
            last = weeks[-1]
            if last["cells"].get("A") != "12.14-12.18" or last["cells"].get("E") != "7":
                raise RuntimeError(f"{name} 自检行不正确：{last['cells']}")
            chart = packaged[chart_for_sheet(packaged, mapping[name])].decode("utf-8")
            if f"$B$2:$B${last['row']}" not in chart or ">W50<" not in chart:
                raise RuntimeError(f"{name} 图表没有延伸到新的一周")
        log("趋势表追加一周的自检通过")


def main() -> None:
    parser = argparse.ArgumentParser(description="更新每周 Jira 周报、汇总表和趋势图")
    parser.add_argument("--export", help="Jira 导出的 xls 路径。不填则用下载目录里本周最新的一份")
    parser.add_argument("--dry-run", action="store_true", help="只计算并打印，不写文件")
    parser.add_argument("--self-test", action="store_true", help="在临时副本上检查趋势表追加一周")
    parser.add_argument("--today", help="按这个日期运行，格式 YYYY-MM-DD，用于补跑")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return

    today = dt.date.fromisoformat(args.today) if args.today else None
    dates = report_dates(today)
    if dates["today"].weekday() != 5:
        log(f"今天不是周六。按最近的周五 {dates['friday'].isoformat()} 处理。")
    if not RTC_PATH.exists():
        raise RuntimeError(f"找不到汇总表 {RTC_PATH}")

    if not sheet_exists(dates["sheet"]):
        if args.dry_run:
            log(f"将会从 Jira 导出新建 sheet {dates['sheet']}")
            return
        import_jira(dates, args.export)
    else:
        log(f"汇总表已有 {dates['sheet']}，跳过 Jira 导入和合并")

    rows = load_issue_rows(dates["sheet"])
    with tempfile.TemporaryDirectory(prefix="weekly-report-") as folder:
        work = Path(folder)
        trend_local = work / TREND_NAME
        stage_file(WEEKLY_DIR, TREND_NAME, trend_local)
        previous = {}
        with zipfile.ZipFile(trend_local) as archive:
            strings = parse_shared_strings(archive.read("xl/sharedStrings.xml").decode("utf-8"))
            needed = ["xl/workbook.xml", "xl/_rels/workbook.xml.rels"]
            files = {name: archive.read(name) for name in needed}
            mapping = worksheet_map(files)
            for name in BRANDS:
                sheet_xml = archive.read(mapping[name]).decode("utf-8")
                weeks = week_rows(sheet_xml, strings)
                current = next((item for item in weeks if item["cells"].get("A") == dates["label"]), None)
                base = current["row"] if current else weeks[-1]["row"]
                earlier = [item for item in weeks if item["row"] < (current["row"] if current else base + 1)]
                if current:
                    earlier = [item for item in weeks if item["row"] < current["row"]]
                previous[name] = int(float(earlier[-1]["cells"]["D"]))
        stats = compute_stats(rows, dates["monday"], dates["today"], previous)
        print_summary(dates, stats)
        if args.dry_run:
            log("dry-run：没有写文件")
            return
        _, trend_changed = upsert_trend(trend_local, dates, stats)
        export_charts(trend_local, IMAGE_DIR)
        names = weekly_names()
        latest = latest_ppt_name(names)
        target = re.sub(r"\d{8}(?=\.pptx$)", dates["stamp"], latest)
        source_match = re.search(r"(\d{8})\.pptx$", latest)
        source_friday = dt.datetime.strptime(source_match.group(1), "%Y%m%d").date()
        ppt_local = work / "weekly.pptx"
        if target in names:
            stage_file(WEEKLY_DIR, target, ppt_local)
            shift = False
        else:
            stage_file(WEEKLY_DIR, latest, ppt_local)
            shift = True
        update_ppt(ppt_local, dates, stats, IMAGE_DIR, shift, source_friday)
        if trend_changed:
            publish_file(trend_local, WEEKLY_DIR, TREND_NAME)
            log("趋势说明图已更新")
        else:
            log("趋势说明图的数据已经是本周结果，没有改动")
        publish_file(ppt_local, WEEKLY_DIR, target)
        log(f"周报已更新：{target}")
        log(f"趋势图图片在 {IMAGE_DIR}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"失败：{exc}")
        sys.exit(1)
