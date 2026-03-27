"""
Export captured data to GPS+ processed_data format.

Reads MP4 video recordings + calibration results and produces:

    {output}/
      calibration_full.json
      img/{seq_name}/0.jpg, 1.jpg
      mask/{seq_name}/0.jpg, 1.jpg
      parameter/{seq_name}/cameras.json
      parameter/{seq_name}/0_1.json

Intrinsics are automatically scaled for the resize from full sensor to
the output resolution recorded in metadata.

Usage:
    python export_gps_plus.py --session mydata
    python export_gps_plus.py --session mydata --output gps_export
    python export_gps_plus.py --session mydata --quality 95
    python export_gps_plus.py --session mydata --step 2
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
    K_s[0, 0] *= scale_x   # fx
    K_s[0, 2] *= scale_x   # cx
    K_s[1, 1] *= scale_y   # fy
    K_s[1, 2] *= scale_y   # cy
    return K_s


def build_calibration_full(cam0_calib, cam1_calib, stereo_calib,
                           cam0_sn, cam1_sn, scale_x, scale_y, out_size):
    K0 = scale_intrinsic(np.array(cam0_calib["camera_matrix"]), scale_x, scale_y)
    D0 = np.array(cam0_calib["dist_coeffs"]).ravel()
    K1 = scale_intrinsic(np.array(cam1_calib["camera_matrix"]), scale_x, scale_y)
    D1 = np.array(cam1_calib["dist_coeffs"]).ravel()
    R_stereo = np.array(stereo_calib["R"])
    T_stereo = np.array(stereo_calib["T"]).ravel()

    return {
        cam0_sn: {
            "K": K0.ravel().tolist(),
            "R": np.eye(3).ravel().tolist(),
            "T": np.zeros(3).tolist(),
            "distCoeff": D0.tolist(),
            "imgSize": list(out_size),
            "rectifyAlpha": 0.0,
        },
        cam1_sn: {
            "K": K1.ravel().tolist(),
            "R": R_stereo.ravel().tolist(),
            "T": T_stereo.tolist(),
            "distCoeff": D1.tolist(),
            "imgSize": list(out_size),
            "rectifyAlpha": 0.0,
        },
    }


def build_cameras_json(K0, K1, R_stereo, T_stereo):
    extr0 = np.hstack([np.eye(3), np.zeros((3, 1))])
    extr1 = np.hstack([R_stereo, T_stereo.reshape(3, 1)])
    Tf_x = float(K0[0, 0] * T_stereo[0])
    return {
        "0": {"intrinsic": K0.tolist(), "extrinsic": extr0.tolist()},
        "1": {"intrinsic": K1.tolist(), "extrinsic": extr1.tolist()},
        "Tf_x": Tf_x,
    }


def build_0_1_json(K0, K1, R_stereo, T_stereo):
    extr0 = np.hstack([np.eye(3), np.zeros((3, 1))])
    extr1 = np.hstack([R_stereo, T_stereo.reshape(3, 1)])
    Tf_x = float(K0[0, 0] * T_stereo[0])
    return {
        "intr0": K0.tolist(), "intr1": K1.tolist(),
        "extr0": extr0.tolist(), "extr1": extr1.tolist(),
        "Tf_x": Tf_x,
    }


def main():
    parser = argparse.ArgumentParser(description="Export to GPS+ format")
    parser.add_argument("--session", required=True)
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--output", default="")
    parser.add_argument("--quality", type=int, default=95)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--end", type=int, default=0, help="0 = all")
    parser.add_argument("--step", type=int, default=1)
    args = parser.parse_args()

    cfg = load_config(args.config)
    base_dir = os.path.join(cfg["capture"]["output_dir"], args.session)
    meta_path = os.path.join(base_dir, "metadata.json")
    if not os.path.exists(meta_path):
        print(f"ERROR: {meta_path} not found")
        return

    with open(meta_path, "r", encoding="utf-8") as f:
        metadata = json.load(f)

    # Load calibration (calibrated at full sensor resolution)
    results_dir = os.path.join(cfg["calibration"]["output_dir"], "results")
    cam0_calib = load_calibration(os.path.join(results_dir, "cam0_intrinsic.json"))
    cam1_calib = load_calibration(os.path.join(results_dir, "cam1_intrinsic.json"))
    stereo_calib = load_calibration(os.path.join(results_dir, "stereo_calibration.json"))

    R_stereo = np.array(stereo_calib["R"])
    T_stereo = np.array(stereo_calib["T"]).ravel()

    # Determine scale factors
    fmt = metadata.get("format", "mp4")
    if fmt == "mp4":
        scale_x = metadata["scale_x"]
        scale_y = metadata["scale_y"]
        out_w, out_h = metadata["output_size"]
        cam0_path = os.path.join(base_dir, metadata["cam0_video"])
        cam1_path = os.path.join(base_dir, metadata["cam1_video"])
    elif fmt == "raw_bayer":
        # Legacy raw mode — fall back to ROI offset
        roi_offset = metadata.get("roi_offset", [0, 0])
        w, h = metadata["sensor_resolution"]
        out_w, out_h = w, h
        scale_x, scale_y = 1.0, 1.0
        cam0_path = os.path.join(base_dir, metadata["cam0_raw"])
        cam1_path = os.path.join(base_dir, metadata["cam1_raw"])
    else:
        print(f"ERROR: unknown format '{fmt}'")
        return

    # Scale intrinsics
    K0 = scale_intrinsic(np.array(cam0_calib["camera_matrix"]), scale_x, scale_y)
    K1 = scale_intrinsic(np.array(cam1_calib["camera_matrix"]), scale_x, scale_y)

    # Output paths
    out_root = args.output or os.path.join(base_dir, "gps_plus")
    img_dir = os.path.join(out_root, "img")
    mask_dir = os.path.join(out_root, "mask")
    param_dir = os.path.join(out_root, "parameter")
    ensure_dirs(out_root, img_dir, mask_dir, param_dir)

    cam0_sn = metadata["cameras"]["cam0"]["serial_number"]
    cam1_sn = metadata["cameras"]["cam1"]["serial_number"]

    # calibration_full.json
    calib_full = build_calibration_full(
        cam0_calib, cam1_calib, stereo_calib,
        cam0_sn, cam1_sn, scale_x, scale_y, [out_w, out_h],
    )
    with open(os.path.join(out_root, "calibration_full.json"), "w") as f:
        json.dump(calib_full, f, indent="\t")

    cameras_data = build_cameras_json(K0, K1, R_stereo, T_stereo)
    pair_data = build_0_1_json(K0, K1, R_stereo, T_stereo)

    white_mask = np.full((out_h, out_w, 3), 255, dtype=np.uint8)
    jpg_params = [cv2.IMWRITE_JPEG_QUALITY, args.quality]
    session = args.session

    # Open video sources
    if fmt == "mp4":
        cap0 = cv2.VideoCapture(cam0_path)
        cap1 = cv2.VideoCapture(cam1_path)
        if not cap0.isOpened() or not cap1.isOpened():
            print(f"ERROR: cannot open video files")
            return
        total = min(
            int(cap0.get(cv2.CAP_PROP_FRAME_COUNT)),
            int(cap1.get(cv2.CAP_PROP_FRAME_COUNT)),
        )
    else:
        # raw_bayer path
        bayer_pattern = metadata.get("bayer_pattern", "BayerBG")
        bayer_code = {
            "BayerRG": cv2.COLOR_BayerRG2BGR,
            "BayerBG": cv2.COLOR_BayerBG2BGR,
            "BayerGR": cv2.COLOR_BayerGR2BGR,
            "BayerGB": cv2.COLOR_BayerGB2BGR,
        }.get(bayer_pattern, cv2.COLOR_BayerBG2BGR)
        w, h = metadata["sensor_resolution"]
        frame_bytes = w * h
        fh0 = open(cam0_path, "rb")
        fh1 = open(cam1_path, "rb")
        total = min(
            metadata.get("total_frames_cam0", 0),
            metadata.get("total_frames_cam1", 0),
        )
        if total == 0:
            total = min(os.path.getsize(cam0_path), os.path.getsize(cam1_path)) // frame_bytes

    end = args.end if 0 < args.end <= total else total

    print(f"=== Export to GPS+ format ===")
    print(f"Session:     {session}")
    print(f"Format:      {fmt}")
    print(f"Output size: {out_w}x{out_h}")
    print(f"Scale:       x={scale_x:.4f} y={scale_y:.4f}")
    print(f"Frames:      [{args.start}, {end}) step={args.step}")
    print(f"Output:      {out_root}")
    print()

    saved = 0
    try:
        for i in range(args.start, end, args.step):
            seq_name = f"{session}_{i:04d}"
            seq_img = os.path.join(img_dir, seq_name)
            seq_mask = os.path.join(mask_dir, seq_name)
            seq_param = os.path.join(param_dir, seq_name)
            ensure_dirs(seq_img, seq_mask, seq_param)

            if fmt == "mp4":
                cap0.set(cv2.CAP_PROP_POS_FRAMES, i)
                cap1.set(cv2.CAP_PROP_POS_FRAMES, i)
                ok0, bgr0 = cap0.read()
                ok1, bgr1 = cap1.read()
                if not ok0 or not ok1:
                    print(f"  WARNING: cannot read frame {i}")
                    break
            else:
                fh0.seek(i * frame_bytes)
                fh1.seek(i * frame_bytes)
                raw0 = fh0.read(frame_bytes)
                raw1 = fh1.read(frame_bytes)
                if len(raw0) < frame_bytes or len(raw1) < frame_bytes:
                    break
                bgr0 = cv2.cvtColor(
                    np.frombuffer(raw0, dtype=np.uint8).reshape(h, w), bayer_code)
                bgr1 = cv2.cvtColor(
                    np.frombuffer(raw1, dtype=np.uint8).reshape(h, w), bayer_code)

            cv2.imwrite(os.path.join(seq_img, "0.jpg"), bgr0, jpg_params)
            cv2.imwrite(os.path.join(seq_img, "1.jpg"), bgr1, jpg_params)

            cv2.imwrite(os.path.join(seq_mask, "0.jpg"), white_mask, jpg_params)
            cv2.imwrite(os.path.join(seq_mask, "1.jpg"), white_mask, jpg_params)

            with open(os.path.join(seq_param, "cameras.json"), "w") as f:
                json.dump(cameras_data, f, indent=" ")
            with open(os.path.join(seq_param, "0_1.json"), "w") as f:
                json.dump(pair_data, f, indent="    ")

            saved += 1
            if saved % 50 == 0:
                print(f"  {saved} frames exported...")
    finally:
        if fmt == "mp4":
            cap0.release()
            cap1.release()
        else:
            fh0.close()
            fh1.close()

    print(f"\n=== Export Complete ===")
    print(f"Frames exported: {saved}")
    print(f"Output:      {out_root}")
    print(f"  img/       {saved} x 2 images ({out_w}x{out_h})")
    print(f"  mask/      {saved} x 2 masks")
    print(f"  parameter/ {saved} x (cameras.json + 0_1.json)")
    print(f"  calibration_full.json")


if __name__ == "__main__":
    main()
