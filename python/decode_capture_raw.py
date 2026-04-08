# -*- coding: utf-8 -*-
"""
将 hikvision_quad_sync_capture.py 保存的 .raw 转为可查看的 PNG（或无可选依赖时输出 PGM/PPM）。

用法示例:
  # 某次采集目录下，导出四路相机的「最后一帧」为 PNG
  python decode_capture_raw.py --run captures/run_20260404_011017 --last-only

  # 指定某一帧（与文件名 frame_XXXXXX.raw 中的编号一致）
  python decode_capture_raw.py --run captures/run_20260404_011017 --frame 877

  # 单个文件 + 宽高 + 像素类型（十进制或 0x 十六进制）
  python decode_capture_raw.py --raw path/to/frame_000000.raw --width 1920 --height 1200 --pixel-type 0x01080001

常见 pixel_type（与海康 MvGvspPixelType 一致）:
  0x01080001  Mono8
  0x01080008~0x0108000B, 0x01080046 等  Bayer8（与 Mono8 同为每像素 1 字节，脚本按灰度预览）
  0x02180014  RGB8_Packed
  0x02180015  BGR8_Packed
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import numpy as np

# 与海康 PixelType.h 一致（常用）
PIX_MONO8 = 0x01080001
PIX_MONO8_SIGNED = 0x01080002
PIX_RGB8_PACKED = 0x02180014
PIX_BGR8_PACKED = 0x02180015


def _is_gvsp_mono_8bit_family(pt: int) -> bool:
    """
    Mono8 / Mono8_Signed / 全部 Bayer*8 等：MV_GVSP_PIX_MONO + MV_PIXEL_BIT_COUNT(8) + 低 16 位 ID。
    此时每像素 1 字节，展开为 h x w。
    """
    return (pt & 0xFF000000) == 0x01000000 and (pt >> 16) & 0xFF == 0x08


def _is_gvsp_rgb24_packed_family(pt: int) -> bool:
    """RGB8_Packed / BGR8_Packed：每像素 3 字节。"""
    return (pt & 0xFF000000) == 0x02000000 and (pt >> 16) & 0xFF == 0x18


def _iter_meta(meta_path: Path) -> Iterator[Dict[str, Any]]:
    with open(meta_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def _last_meta_per_cam(meta_path: Path) -> Dict[str, Dict[str, Any]]:
    """按 camera_ip 保留最后一行元数据（同一 IP 多帧时后者覆盖前者）。"""
    last: Dict[str, Dict[str, Any]] = {}
    for m in _iter_meta(meta_path):
        ip = m.get("camera_ip")
        if ip:
            last[str(ip)] = m
    return last


def _find_meta_for_frame(
    meta_path: Path, camera_ip: str, frame_index: int
) -> Optional[Dict[str, Any]]:
    for m in _iter_meta(meta_path):
        if m.get("camera_ip") == camera_ip and int(m.get("frame_index", -1)) == frame_index:
            return m
    return None


def _resolve_captured_frame_path(
    run_dir: Path, cam_folder: str, frame_index: int, meta: Dict[str, Any]
) -> Optional[Path]:
    """
    采集目录下该帧对应的文件。
    新布局: run_dir/frame_NNNNNN/<ip_underscore>.jpg
    旧布局: run_dir/cam_xxx/frame_NNNNNN.jpg
    """
    for name in meta.get("media_files") or []:
        p = run_dir / str(name).replace("\\", "/")
        if p.is_file():
            return p
    ip = str(meta.get("camera_ip", ""))
    tag = ip.replace(".", "_")
    for ext in (".jpg", ".jpeg", ".raw"):
        p = run_dir / f"frame_{frame_index:06d}" / f"{tag}{ext}"
        if p.is_file():
            return p
    d = run_dir / cam_folder
    stem = f"frame_{frame_index:06d}"
    for ext in (".jpg", ".jpeg", ".raw"):
        p = d / f"{stem}{ext}"
        if p.is_file():
            return p
    return None


def _convert_or_copy_image(src: Path, meta: Dict[str, Any], out_path: Path, fmt: str) -> None:
    """源为 raw 则按像素格式解码；已为 JPG 则打开后转存为目标格式。"""
    suf = src.suffix.lower()
    if suf in (".jpg", ".jpeg"):
        try:
            from PIL import Image
        except ImportError as e:
            raise SystemExit("需要 Pillow: pip install pillow") from e
        im = Image.open(src)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "png":
            im.save(out_path)
        elif fmt == "pgm":
            arr = np.asarray(im.convert("L"))
            _save_pgm_gray(arr, out_path)
        elif fmt == "ppm":
            arr = np.asarray(im.convert("RGB"))
            _save_ppm_rgb(arr, out_path)
        else:
            raise ValueError(fmt)
        print(f"已写入 {out_path}（由 {src.name} 转换）")
        return
    convert_one(meta, src, out_path, fmt)


def _save_png(arr: np.ndarray, path: Path) -> None:
    try:
        from PIL import Image
    except ImportError as e:
        raise SystemExit(
            "需要 Pillow 才能写 PNG: pip install pillow\n"
            f"或改用 --format pgm（仅 Mono8）/ 自行用 numpy 处理。"
        ) from e
    if arr.ndim == 2:
        Image.fromarray(arr, mode="L").save(path)
    elif arr.ndim == 3 and arr.shape[2] == 3:
        Image.fromarray(arr, mode="RGB").save(path)
    else:
        raise ValueError(f"不支持的数组形状: {arr.shape}")


def _save_pgm_gray(arr: np.ndarray, path: Path) -> None:
    h, w = arr.shape
    with open(path, "wb") as f:
        f.write(f"P5\n{w} {h}\n255\n".encode("ascii"))
        f.write(arr.tobytes())


def _save_ppm_rgb(arr: np.ndarray, path: Path) -> None:
    h, w, _ = arr.shape
    with open(path, "wb") as f:
        f.write(f"P6\n{w} {h}\n255\n".encode("ascii"))
        f.write(arr.tobytes())


def raw_to_array(meta: Dict[str, Any], raw_bytes: bytes) -> np.ndarray:
    w = int(meta["width"])
    h = int(meta["height"])
    pt = int(meta["pixel_type"])
    fl = int(meta["frame_len"])
    if len(raw_bytes) < fl:
        raise ValueError(f"raw 长度 {len(raw_bytes)} < meta.frame_len {fl}")
    data = np.frombuffer(raw_bytes[:fl], dtype=np.uint8)

    if _is_gvsp_mono_8bit_family(pt):
        expected = w * h
        if fl < expected:
            raise ValueError(f"Mono/Bayer8 数据不足: got {fl}, need >= {w*h}")
        return data[: w * h].reshape((h, w))

    if _is_gvsp_rgb24_packed_family(pt):
        expected = w * h * 3
        if fl < expected:
            raise ValueError(f"RGB/BGR8 数据不足: got {fl}, need >= {expected}")
        arr = data[: w * h * 3].reshape((h, w, 3))
        if pt == PIX_BGR8_PACKED:
            return arr[:, :, ::-1].copy()
        return arr

    raise ValueError(
        f"未内置解析 pixel_type=0x{pt:x}（十进制 {pt}）。请在 MVS 中查看像素格式，"
        f"或先用海康 SDK 转为 Mono8 / RGB8 再采集。"
    )


def convert_one(
    meta: Dict[str, Any],
    raw_path: Path,
    out_path: Path,
    fmt: str,
) -> None:
    raw_bytes = raw_path.read_bytes()
    arr = raw_to_array(meta, raw_bytes)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pt = int(meta["pixel_type"])

    if fmt == "png":
        _save_png(arr, out_path)
    elif fmt == "pgm":
        if arr.ndim != 2:
            raise SystemExit("PGM 仅支持单通道（Mono8 或 Bayer 灰度预览）")
        _save_pgm_gray(arr, out_path)
    elif fmt == "ppm":
        if arr.ndim != 3:
            raise SystemExit("PPM 仅支持 RGB")
        _save_ppm_rgb(arr, out_path)
    else:
        raise ValueError(fmt)

    note = ""
    if _is_gvsp_mono_8bit_family(pt) and pt not in (PIX_MONO8, PIX_MONO8_SIGNED):
        note = "（Bayer 马赛克图按灰度预览；真彩色需 OpenCV/MVS 去马赛克）"
    print(f"已写入 {out_path}{note}")


def main() -> int:
    p = argparse.ArgumentParser(description="将采集的 .raw 转为 PNG/PGM/PPM")
    p.add_argument("--run", type=Path, help="某次 run 目录（含 meta.jsonl 与 cam_* 子目录）")
    p.add_argument("--last-only", action="store_true", help="只导出各相机 meta 中最后一帧")
    p.add_argument("--frame", type=int, default=None, help="导出所有相机该 frame_index（与文件名一致）")
    p.add_argument(
        "--format",
        choices=("png", "pgm", "ppm"),
        default="png",
        help="输出格式（png 需 pillow）",
    )
    p.add_argument("--out-dir", type=Path, default=None, help="输出目录，默认 run 下 decoded/")
    # 单文件模式
    p.add_argument("--raw", type=Path, default=None)
    p.add_argument("--width", type=int, default=None)
    p.add_argument("--height", type=int, default=None)
    p.add_argument("--pixel-type", type=lambda x: int(x, 0), default=None)
    p.add_argument("--frame-len", type=int, default=None)
    args = p.parse_args()

    if args.raw is not None:
        if args.width is None or args.height is None or args.pixel_type is None:
            print("单文件模式需要: --raw --width --height --pixel-type", file=sys.stderr)
            return 2
        fl = args.frame_len
        if fl is None:
            fl = args.raw.stat().st_size
        meta = {
            "width": args.width,
            "height": args.height,
            "pixel_type": args.pixel_type,
            "frame_len": fl,
            "camera_ip": "manual",
            "frame_index": 0,
        }
        out = args.raw.with_suffix(f".{args.format}")
        convert_one(meta, args.raw, out, args.format)
        return 0

    if args.run is None:
        print("请指定 --run 目录，或使用 --raw 单文件模式", file=sys.stderr)
        return 2

    run_dir = args.run.resolve()
    meta_path = run_dir / "meta.jsonl"
    if not meta_path.is_file():
        print(f"未找到 {meta_path}", file=sys.stderr)
        return 1

    out_root = args.out_dir or (run_dir / "decoded")
    out_root.mkdir(parents=True, exist_ok=True)

    if args.last_only:
        last_map = _last_meta_per_cam(meta_path)
        if not last_map:
            print("meta.jsonl 为空", file=sys.stderr)
            return 1
        for ip, meta in sorted(last_map.items()):
            idx = int(meta["frame_index"])
            cam_folder = f"cam_{ip.replace('.', '_')}"
            src = _resolve_captured_frame_path(run_dir, cam_folder, idx, meta)
            if src is None:
                print(
                    f"缺少帧文件: frame_{idx:06d}/ 下 {ip.replace('.', '_')}.(jpg|raw) 或旧路径 {cam_folder}/",
                    file=sys.stderr,
                )
                return 1
            out_name = f"last_{cam_folder}.{args.format}"
            _convert_or_copy_image(src, meta, out_root / out_name, args.format)
        return 0

    if args.frame is not None:
        # 从 meta 找所有 camera_ip，各导出该 frame_index
        ips: List[str] = []
        for m in _iter_meta(meta_path):
            ip = m.get("camera_ip")
            if ip and ip not in ips:
                ips.append(str(ip))
        for ip in sorted(ips):
            meta = _find_meta_for_frame(meta_path, ip, args.frame)
            if meta is None:
                print(f"未在 meta.jsonl 找到 {ip} frame_index={args.frame}", file=sys.stderr)
                return 1
            cam_folder = f"cam_{ip.replace('.', '_')}"
            src = _resolve_captured_frame_path(run_dir, cam_folder, args.frame, meta)
            if src is None:
                print(
                    f"缺少帧文件: frame_{args.frame:06d}/ 或 {cam_folder}/frame_{args.frame:06d}.(jpg|raw)",
                    file=sys.stderr,
                )
                return 1
            out_name = f"frame_{args.frame:06d}_{cam_folder}.{args.format}"
            _convert_or_copy_image(src, meta, out_root / out_name, args.format)
        return 0

    print("请指定 --last-only 或 --frame N", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
