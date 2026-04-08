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
  0x01080008~0x0108000B, 0x01080046 等  Bayer8（默认经 OpenCV 去马赛克后输出 RGB）
  0x02180014  RGB8_Packed
  0x02180015  BGR8_Packed

``--color-mode gray`` 时 PNG 仍按单通道灰度输出；Bayer 去马赛克需 ``rgb``（默认）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore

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


def _bayer_pixel_id(pt: int) -> int:
    """海康 MvGvspPixelType 低 16 位（Bayer 排列 ID）。"""
    return int(pt) & 0xFFFF


def array_to_rgb_u8(arr: np.ndarray, pixel_type: int) -> np.ndarray:
    """
    将 raw_to_array 得到的数组转为 uint8 H×W×3 RGB。
    - 已为 RGB/BGR Packed：输出 RGB。
    - Mono8：三通道复制（灰度图）。
    - Bayer8：OpenCV 去马赛克（Hikvision ID → BayerXX2BGR → RGB）。
    """
    pt = int(pixel_type)
    if arr.ndim == 3 and arr.shape[2] == 3:
        # 与 raw_to_array 一致：BGR8 已在 raw_to_array 中转为 RGB
        return np.ascontiguousarray(arr)

    if arr.ndim != 2:
        raise ValueError(f"array_to_rgb_u8 需要 2D 或 HWx3，得到 shape={arr.shape}")

    pid = _bayer_pixel_id(pt)
    if pid in (0x0001, 0x0002):
        g = arr
        return np.stack([g, g, g], axis=-1)

    if cv2 is None:
        raise RuntimeError("需要 opencv-python-headless 才能对 Bayer 去马赛克: pip install opencv-python-headless")

    # 与海康 PixelType.h 中 Bayer*8 的低位 ID 对应（见 OpenCV BayerXX2BGR）
    bayer_to_bgr = {
        0x0008: cv2.COLOR_BayerGB2BGR,  # 原 GR 改为 GB
        0x0009: cv2.COLOR_BayerBG2BGR,  # 原 RG 改为 BG
        0x000A: cv2.COLOR_BayerGR2BGR,  # 原 GB 改为 GR
        0x000B: cv2.COLOR_BayerRG2BGR,  # 原 BG 改为 RG
        0x0046: cv2.COLOR_BayerBG2BGR,  # 原 RG 改为 BG
    }
    code = bayer_to_bgr.get(pid)
    if code is None:
        raise ValueError(
            f"不支持的 pixel_type=0x{pt:x}（低位 0x{pid:04x}）转 RGB；"
            "若为 Bayer 请在 PixelType.h 核对 ID 并扩展 bayer_to_bgr 映射"
        )

    bgr = cv2.cvtColor(arr, code)
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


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


def _convert_or_copy_image(
    src: Path, meta: Dict[str, Any], out_path: Path, fmt: str, color_mode: str = "rgb"
) -> None:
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
    convert_one(meta, src, out_path, fmt, color_mode=color_mode)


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
    color_mode: str = "rgb",
) -> None:
    raw_bytes = raw_path.read_bytes()
    arr = raw_to_array(meta, raw_bytes)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pt = int(meta["pixel_type"])

    if fmt == "png":
        if color_mode == "rgb":
            rgb = array_to_rgb_u8(arr, pt)
            _save_png(rgb, out_path)
        else:
            _save_png(arr, out_path)
    elif fmt == "pgm":
        if arr.ndim != 2:
            raise SystemExit("PGM 仅支持单通道；请从 Mono/Bayer raw 导出或使用 --color-mode gray 得到 2D")
        _save_pgm_gray(arr, out_path)
    elif fmt == "ppm":
        rgb = array_to_rgb_u8(arr, pt) if color_mode == "rgb" else arr
        if rgb.ndim != 3 or rgb.shape[2] != 3:
            raise SystemExit("PPM 需要 RGB；请使用 --color-mode rgb")
        _save_ppm_rgb(rgb, out_path)
    else:
        raise ValueError(fmt)

    print(f"已写入 {out_path}")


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
    p.add_argument(
        "--color-mode",
        choices=("rgb", "gray"),
        default="rgb",
        help="从 raw 解码时：rgb=Bayer 去马赛克/Mono 复制为三通道；gray=单通道灰度",
    )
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
        convert_one(meta, args.raw, out, args.format, color_mode=args.color_mode)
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
            _convert_or_copy_image(
                src, meta, out_root / out_name, args.format, color_mode=args.color_mode
            )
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
            _convert_or_copy_image(
                src, meta, out_root / out_name, args.format, color_mode=args.color_mode
            )
        return 0

    print("请指定 --last-only 或 --frame N", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
