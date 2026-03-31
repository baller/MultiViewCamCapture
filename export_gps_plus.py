"""
Export captured data to GPS+ processed_data format with stereo rectification.

Follows the rectification approach from GPS+ step_0rect.py:
  1) Undistort each frame with cv2.undistort
  2) Compute stereoRectify with dist=0 (already undistorted)
  3) Remap to produce epipolar-aligned image pairs
  4) Generate masks marking valid pixel regions after rectification

Frame pairs are timestamp-aligned: for each cam0 frame the closest cam1
frame is found by timestamp, and only pairs within a configurable threshold
are exported.

Usage:
    python export_gps_plus.py --session mydata
    python export_gps_plus.py --session mydata --no-rectify
    python export_gps_plus.py --session mydata --max-dt 60
"""

import argparse
import os
import json
import cv2
import numpy as np

from utils import load_config, ensure_dirs, load_calibration


def scale_intrinsic(K, scale_x, scale_y):
    """Scale intrinsic matrix for image resize (NOT crop)."""
    K_s = K.copy().astype(np.float64)
    K_s[0, 0] *= scale_x
    K_s[0, 2] *= scale_x
    K_s[1, 1] *= scale_y
    K_s[1, 2] *= scale_y
    return K_s


def align_timestamps(ts0_list, ts1_list, max_dt_ms):
    """Match cam0 frames to nearest cam1 frame by timestamp_ms.

    Returns list of (idx0, idx1, dt_ms) tuples where |dt| < max_dt_ms,
    sorted by idx0.
    """
    if not ts0_list or not ts1_list:
        return []

    ts1_arr = np.array([t["timestamp_ms"] for t in ts1_list], dtype=np.int64)
    pairs = []
    for i0, t0 in enumerate(ts0_list):
        t0_ms = t0["timestamp_ms"]
        diffs = np.abs(ts1_arr - t0_ms)
        i1 = int(np.argmin(diffs))
        dt = int(diffs[i1])
        if dt <= max_dt_ms:
            pairs.append((i0, i1, dt))
    return pairs


def get_rectified_stereo_data(img0, intr0, extr0, img1, intr1, extr1, img_sz):
    """Stereo rectification following GPS+ step_0rect.py get_rectified_stereo_data.

    Images must already be undistorted (dist=0 passed to stereoRectify).
    Returns dict with rectified images, masks, camera parameters, and remap tables.
    """
    W, H = img_sz

    r0, t0 = extr0[:3, :3], extr0[:3, 3:]
    r1, t1 = extr1[:3, :3], extr1[:3, 3:]
    inv_r0 = r0.T
    inv_t0 = -r0.T @ t0
    E0 = np.eye(4)
    E0[:3, :3], E0[:3, 3:] = inv_r0, inv_t0
    E1 = np.eye(4)
    E1[:3, :3], E1[:3, 3:] = r1, t1
    E = E1 @ E0
    R, T = E[:3, :3], E[:3, 3]

    dist0, dist1 = np.zeros(4), np.zeros(4)
    R0, R1, P0, P1, _, _, _ = cv2.stereoRectify(
        intr0, dist0, intr1, dist1, (W, H), R, T, flags=0)

    new_extr0 = R0 @ extr0
    new_intr0 = P0[:3, :3]
    new_extr1 = R1 @ extr1
    new_intr1 = P1[:3, :3]
    Tf_x = np.array(P1[0, 3])

    camera = {
        "intr0": new_intr0,
        "intr1": new_intr1,
        "extr0": new_extr0,
        "extr1": new_extr1,
        "Tf_x": Tf_x,
    }

    mask0 = np.ones_like(img0) * 255
    mask1 = np.ones_like(img1) * 255

    map0x, map0y = cv2.initUndistortRectifyMap(
        intr0, dist0, R0, P0, (W, H), cv2.CV_32FC1)
    map1x, map1y = cv2.initUndistortRectifyMap(
        intr1, dist1, R1, P1, (W, H), cv2.CV_32FC1)

    new_img0 = cv2.remap(img0, map0x, map0y, cv2.INTER_LINEAR)
    new_mask0 = cv2.remap(mask0, map0x, map0y, cv2.INTER_LINEAR)
    new_img1 = cv2.remap(img1, map1x, map1y, cv2.INTER_LINEAR)
    new_mask1 = cv2.remap(mask1, map1x, map1y, cv2.INTER_LINEAR)

    return {
        "img0": new_img0,
        "mask0": new_mask0,
        "img1": new_img1,
        "mask1": new_mask1,
        "camera": camera,
        "maps": (map0x, map0y, map1x, map1y),
    }


def save_camera_json(parm, save_name):
    """Save camera parameter dict to JSON (numpy arrays -> lists)."""
    out = {}
    for key in parm:
        v = parm[key]
        out[key] = v.tolist() if isinstance(v, np.ndarray) else v
    with open(save_name, "w") as f:
        json.dump(out, f, indent=1)


def main():
    parser = argparse.ArgumentParser(description="Export to GPS+ format")
    parser.add_argument("--session", required=True)
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--output", default="")
    parser.add_argument("--quality", type=int, default=95)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--end", type=int, default=0, help="0 = all")
    parser.add_argument("--step", type=int, default=1)
    parser.add_argument("--no-rectify", action="store_true",
                        help="Skip stereo rectification (export raw frames)")
    parser.add_argument("--max-dt", type=int, default=0,
                        help="Max timestamp difference (ms) for frame pairing. "
                             "0 = auto (half frame interval)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    base_dir = os.path.join(cfg["capture"]["output_dir"], args.session)
    meta_path = os.path.join(base_dir, "metadata.json")
    if not os.path.exists(meta_path):
        print(f"ERROR: {meta_path} not found")
        return

    with open(meta_path, "r", encoding="utf-8") as f:
        metadata = json.load(f)

    results_dir = os.path.join(cfg["calibration"]["output_dir"], "results")
    cam0_calib = load_calibration(os.path.join(results_dir, "cam0_intrinsic.json"))
    cam1_calib = load_calibration(os.path.join(results_dir, "cam1_intrinsic.json"))
    stereo_calib = load_calibration(os.path.join(results_dir, "stereo_calibration.json"))

    R_stereo = np.array(stereo_calib["R"])
    T_stereo = np.array(stereo_calib["T"]).ravel()

    # --- Determine scale factors and open video ---
    fmt = metadata.get("format", "mp4")
    scale_x = metadata["scale_x"]
    scale_y = metadata["scale_y"]
    out_w, out_h = metadata["output_size"]
    cam0_path = os.path.join(base_dir, metadata["cam0_video"])
    cam1_path = os.path.join(base_dir, metadata["cam1_video"])

    cap0 = cv2.VideoCapture(cam0_path)
    cap1 = cv2.VideoCapture(cam1_path)
    if not cap0.isOpened() or not cap1.isOpened():
        print("ERROR: cannot open video files")
        return

    total0 = int(cap0.get(cv2.CAP_PROP_FRAME_COUNT))
    total1 = int(cap1.get(cv2.CAP_PROP_FRAME_COUNT))

    # --- Timestamp alignment ---
    ts0 = metadata.get("cam0_timestamps", [])
    ts1 = metadata.get("cam1_timestamps", [])

    target_fps = metadata.get("target_fps", 20)
    max_dt = args.max_dt if args.max_dt > 0 else int(1000 / target_fps / 2)

    if ts0 and ts1:
        pairs = align_timestamps(ts0, ts1, max_dt)
        print(f"Timestamp alignment: {len(pairs)} matched pairs "
              f"(cam0={total0}, cam1={total1}, max_dt={max_dt}ms)")
        if pairs:
            dts = [p[2] for p in pairs]
            print(f"  dt stats: avg={np.mean(dts):.1f}ms, "
                  f"max={max(dts)}ms, min={min(dts)}ms")
        n_dropped = min(total0, total1) - len(pairs)
        if n_dropped > 0:
            print(f"  {n_dropped} frames dropped (timestamp mismatch > {max_dt}ms)")
    else:
        print("WARNING: no timestamps in metadata, using sequential pairing")
        n = min(total0, total1)
        pairs = [(i, i, 0) for i in range(n)]

    # --- Apply start/end/step to aligned pairs ---
    end_idx = args.end if 0 < args.end <= len(pairs) else len(pairs)
    pairs = pairs[args.start:end_idx:args.step]

    # --- Scale intrinsics to output resolution ---
    K0_orig = np.array(cam0_calib["camera_matrix"])
    D0_orig = np.array(cam0_calib["dist_coeffs"])
    K1_orig = np.array(cam1_calib["camera_matrix"])
    D1_orig = np.array(cam1_calib["dist_coeffs"])

    K0_s = scale_intrinsic(K0_orig, scale_x, scale_y)
    K1_s = scale_intrinsic(K1_orig, scale_x, scale_y)

    # --- Build extrinsics (cam0 = world origin) ---
    extr0 = np.hstack([np.eye(3), np.zeros((3, 1))])
    extr1 = np.hstack([R_stereo, T_stereo.reshape(3, 1)])

    # --- Output directories ---
    out_root = args.output or os.path.join(base_dir, "gps_plus")
    img_dir = os.path.join(out_root, "img")
    mask_dir = os.path.join(out_root, "mask")
    param_dir = os.path.join(out_root, "parameter")
    ensure_dirs(out_root, img_dir, mask_dir, param_dir)

    cam0_sn = metadata["cameras"]["cam0"]["serial_number"]
    cam1_sn = metadata["cameras"]["cam1"]["serial_number"]

    do_rectify = not args.no_rectify
    jpg_params = [cv2.IMWRITE_JPEG_QUALITY, args.quality]
    session = args.session
    img_sz = (out_w, out_h)

    # --- Pre-compute rectification maps (only once) ---
    rect_maps = None
    rect_camera = None
    if do_rectify:
        dummy0 = np.zeros((out_h, out_w, 3), dtype=np.uint8)
        dummy1 = np.zeros((out_h, out_w, 3), dtype=np.uint8)
        rect_result = get_rectified_stereo_data(
            dummy0, K0_s.copy(), extr0.copy(),
            dummy1, K1_s.copy(), extr1.copy(),
            img_sz)
        rect_camera = rect_result["camera"]
        map0x, map0y, map1x, map1y = rect_result["maps"]
        rect_maps = (map0x, map0y, map1x, map1y)

    # --- Build calibration_full.json ---
    if do_rectify and rect_camera is not None:
        new_intr0 = rect_camera["intr0"]
        new_intr1 = rect_camera["intr1"]
        new_extr0 = rect_camera["extr0"]
        new_extr1 = rect_camera["extr1"]
        calib_full = {
            cam0_sn: {
                "K": new_intr0.ravel().tolist(),
                "R": new_extr0[:3, :3].ravel().tolist(),
                "T": new_extr0[:3, 3].tolist(),
                "distCoeff": np.zeros(5).tolist(),
                "imgSize": [out_w, out_h],
                "rectifyAlpha": 0.0,
            },
            cam1_sn: {
                "K": new_intr1.ravel().tolist(),
                "R": new_extr1[:3, :3].ravel().tolist(),
                "T": new_extr1[:3, 3].tolist(),
                "distCoeff": np.zeros(5).tolist(),
                "imgSize": [out_w, out_h],
                "rectifyAlpha": 0.0,
            },
        }
    else:
        calib_full = {
            cam0_sn: {
                "K": K0_s.ravel().tolist(),
                "R": np.eye(3).ravel().tolist(),
                "T": np.zeros(3).tolist(),
                "distCoeff": D0_orig.ravel().tolist(),
                "imgSize": [out_w, out_h],
                "rectifyAlpha": 0.0,
            },
            cam1_sn: {
                "K": K1_s.ravel().tolist(),
                "R": R_stereo.ravel().tolist(),
                "T": T_stereo.tolist(),
                "distCoeff": D1_orig.ravel().tolist(),
                "imgSize": [out_w, out_h],
                "rectifyAlpha": 0.0,
            },
        }
    with open(os.path.join(out_root, "calibration_full.json"), "w") as f:
        json.dump(calib_full, f, indent="\t")

    # --- Per-frame camera params (constant across frames) ---
    if do_rectify and rect_camera is not None:
        pair_data = {
            "intr0": rect_camera["intr0"],
            "intr1": rect_camera["intr1"],
            "extr0": rect_camera["extr0"],
            "extr1": rect_camera["extr1"],
            "Tf_x": rect_camera["Tf_x"],
        }
    else:
        pair_data = {
            "intr0": K0_s,
            "intr1": K1_s,
            "extr0": extr0,
            "extr1": extr1,
            "Tf_x": np.array(K0_s[0, 0] * T_stereo[0]),
        }

    print(f"\n=== Export to GPS+ format ===")
    print(f"Session:     {session}")
    print(f"Format:      {fmt}")
    print(f"Output size: {out_w}x{out_h}")
    print(f"Rectify:     {'YES' if do_rectify else 'NO'}")
    print(f"Pairs:       {len(pairs)} (start={args.start}, step={args.step})")
    print(f"Output:      {out_root}")
    print()

    saved = 0
    try:
        for pair_idx, (i0, i1, dt) in enumerate(pairs):
            seq_name = f"{session}_{pair_idx:04d}"
            seq_img = os.path.join(img_dir, seq_name)
            seq_mask = os.path.join(mask_dir, seq_name)
            seq_param = os.path.join(param_dir, seq_name)
            ensure_dirs(seq_img, seq_mask, seq_param)

            cap0.set(cv2.CAP_PROP_POS_FRAMES, i0)
            cap1.set(cv2.CAP_PROP_POS_FRAMES, i1)
            ok0, bgr0 = cap0.read()
            ok1, bgr1 = cap1.read()
            if not ok0 or not ok1:
                print(f"  WARNING: cannot read frame pair ({i0}, {i1})")
                break

            if do_rectify and rect_maps is not None:
                bgr0_ud = cv2.undistort(bgr0, K0_s, D0_orig)
                bgr1_ud = cv2.undistort(bgr1, K1_s, D1_orig)

                m0x, m0y, m1x, m1y = rect_maps
                rect0 = cv2.remap(bgr0_ud, m0x, m0y, cv2.INTER_LINEAR)
                rect1 = cv2.remap(bgr1_ud, m1x, m1y, cv2.INTER_LINEAR)

                mask0_src = np.ones_like(bgr0_ud) * 255
                mask1_src = np.ones_like(bgr1_ud) * 255
                msk0 = cv2.remap(mask0_src, m0x, m0y, cv2.INTER_LINEAR)
                msk1 = cv2.remap(mask1_src, m1x, m1y, cv2.INTER_LINEAR)

                cv2.imwrite(os.path.join(seq_img, "0.jpg"), rect0, jpg_params)
                cv2.imwrite(os.path.join(seq_img, "1.jpg"), rect1, jpg_params)
                cv2.imwrite(os.path.join(seq_mask, "0.jpg"), msk0, jpg_params)
                cv2.imwrite(os.path.join(seq_mask, "1.jpg"), msk1, jpg_params)
            else:
                white = np.full((out_h, out_w, 3), 255, dtype=np.uint8)
                cv2.imwrite(os.path.join(seq_img, "0.jpg"), bgr0, jpg_params)
                cv2.imwrite(os.path.join(seq_img, "1.jpg"), bgr1, jpg_params)
                cv2.imwrite(os.path.join(seq_mask, "0.jpg"), white, jpg_params)
                cv2.imwrite(os.path.join(seq_mask, "1.jpg"), white, jpg_params)

            save_camera_json(pair_data, os.path.join(seq_param, "0_1.json"))

            saved += 1
            if saved % 50 == 0:
                print(f"  {saved} frames exported...")
    finally:
        cap0.release()
        cap1.release()

    print(f"\n=== Export Complete ===")
    print(f"Frames exported: {saved}")
    print(f"Rectified:   {'YES' if do_rectify else 'NO'}")
    print(f"Output:      {out_root}")
    print(f"  img/       {saved} x 2 images ({out_w}x{out_h})")
    print(f"  mask/      {saved} x 2 masks")
    print(f"  parameter/ {saved} x 0_1.json")
    print(f"  calibration_full.json")


if __name__ == "__main__":
    main()
