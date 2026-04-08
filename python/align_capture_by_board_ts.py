# -*- coding: utf-8 -*-
"""
根据某次采集目录下的 meta.jsonl 中的 board_timestamp_us，将四路图像按「同一板端时间戳」归到同一文件夹。

输出目录（默认在 run 目录下）: aligned_by_board_ts/board_<timestamp_us>/
  - 192_168_18_11.jpg（与源扩展名一致，可为 .jpg / .raw）
  - board_timestamp_us.txt（该组时间戳）
  - align_manifest.json（该组包含哪些相机、源相对路径）

用法:
  python align_capture_by_board_ts.py captures/run_20260407_221920
  python align_capture_by_board_ts.py captures/run_20260407_221920 --only-complete
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, DefaultDict, Dict, List, Optional, Set, Tuple


def _load_expected_ips(run_dir: Path) -> List[str]:
    summary = run_dir / "summary.json"
    if summary.is_file():
        try:
            data = json.loads(summary.read_text(encoding="utf-8"))
            ips = data.get("camera_ips")
            if isinstance(ips, list) and ips:
                return [str(x) for x in ips]
        except Exception:
            pass
    return []


def _iter_meta(meta_path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(meta_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _primary_media(m: Dict[str, Any]) -> Optional[str]:
    mf = m.get("media_files")
    if not mf:
        return None
    if isinstance(mf, list) and mf:
        return str(mf[0]).replace("\\", "/")
    return None


def align_capture(
    run_dir: Path,
    out_name: str = "aligned_by_board_ts",
    only_complete: bool = False,
    min_cams: int = 1,
) -> Tuple[int, Path]:
    run_dir = run_dir.resolve()
    meta_path = run_dir / "meta.jsonl"
    if not meta_path.is_file():
        raise SystemExit(f"未找到 {meta_path}")

    expected = _load_expected_ips(run_dir)
    expected_set: Set[str] = set(expected)

    # board_timestamp_us -> camera_ip -> first seen row info
    groups: DefaultDict[int, Dict[str, Dict[str, Any]]] = defaultdict(dict)

    for m in _iter_meta(meta_path):
        ts = m.get("board_timestamp_us")
        if ts is None:
            continue
        try:
            ts_i = int(ts)
        except (TypeError, ValueError):
            continue
        ip = str(m.get("camera_ip", ""))
        if not ip:
            continue
        rel = _primary_media(m)
        if not rel:
            continue
        if ip in groups[ts_i]:
            continue
        groups[ts_i][ip] = {"rel": rel, "frame_index": m.get("frame_index"), "sdk_frame_num": m.get("sdk_frame_num")}

    out_root = run_dir / out_name
    out_root.mkdir(parents=True, exist_ok=True)

    complete = 0
    partial = 0
    skipped = 0
    reports: List[Dict[str, Any]] = []

    for ts_i in sorted(groups.keys()):
        g = groups[ts_i]
        n = len(g)
        if n < min_cams:
            skipped += 1
            continue
        if only_complete:
            if expected_set:
                if set(g.keys()) != expected_set:
                    skipped += 1
                    continue
            elif n < 4:
                skipped += 1
                continue

        if expected_set:
            is_complete = set(g.keys()) == expected_set
        else:
            is_complete = n >= 4
        if is_complete:
            complete += 1
        else:
            partial += 1

        d = out_root / f"board_{ts_i}"
        d.mkdir(exist_ok=True)
        manifest: Dict[str, Any] = {
            "board_timestamp_us": ts_i,
            "cameras": {},
        }
        for ip, info in sorted(g.items(), key=lambda x: x[0]):
            rel = info["rel"]
            src = run_dir / rel
            if not src.is_file():
                manifest["cameras"][ip] = {"error": "missing_source", "rel": rel}
                continue
            tag = ip.replace(".", "_")
            dst = d / f"{tag}{src.suffix}"
            shutil.copy2(src, dst)
            manifest["cameras"][ip] = {
                "source_rel": rel,
                "saved_as": dst.name,
                "frame_index": info.get("frame_index"),
                "sdk_frame_num": info.get("sdk_frame_num"),
            }
        (d / "board_timestamp_us.txt").write_text(str(ts_i), encoding="utf-8")
        (d / "align_manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        reports.append({"board_timestamp_us": ts_i, "num_cams": n, "complete": is_complete})

    summary_out = {
        "run_dir": str(run_dir),
        "output_dir": str(out_root),
        "groups_total": len(groups),
        "folders_written": complete + partial,
        "complete_quads": complete,
        "partial_groups": partial,
        "skipped_by_filter": skipped,
        "only_complete": only_complete,
        "min_cams": min_cams,
        "expected_camera_ips": expected,
    }
    (out_root / "align_summary.json").write_text(
        json.dumps(summary_out, indent=2, ensure_ascii=False),
        encoding="utf-8"
    )
    return complete + partial, out_root


def main() -> int:
    p = argparse.ArgumentParser(description="按 meta.jsonl 的 board_timestamp_us 对齐四相机图像到同一子目录")
    p.add_argument("run_dir", type=Path, help="某次采集目录（含 meta.jsonl）")
    p.add_argument(
        "--output-subdir",
        default="aligned_by_board_ts",
        help="在 run 目录下创建的子目录名",
    )
    p.add_argument(
        "--only-complete",
        action="store_true",
        help="仅当该时间戳下四路相机均存在记录时才输出（依赖 summary.json 的 camera_ips 或至少 4 路）",
    )
    p.add_argument(
        "--min-cams",
        type=int,
        default=1,
        help="该时间戳至少有多少台相机才输出目录（默认 1；可与 --only-complete 配合）",
    )
    args = p.parse_args()

    try:
        n, out_root = align_capture(
            args.run_dir,
            out_name=args.output_subdir,
            only_complete=args.only_complete,
            min_cams=max(1, int(args.min_cams)),
        )
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 1

    print(f"已写入 {n} 个 board_* 目录: {out_root}")
    print(f"摘要: {out_root / 'align_summary.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
