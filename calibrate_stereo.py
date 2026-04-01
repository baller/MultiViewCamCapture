"""
Stereo extrinsic calibration using AprilTag GridBoard marker centers.
Requires intrinsic calibration to be done first.

Usage:
    python calibrate_stereo.py                # Live capture + calibrate
    python calibrate_stereo.py --from-files   # Calibrate from saved images
"""

import argparse
import os
import glob
import cv2
import numpy as np

from utils import (
    load_config, ensure_dirs, get_board_and_detector, get_camera_stream_params,
    detect_board_centers, draw_board_detection,
    save_calibration, load_calibration, preview_stereo,
)
from camera_manager import DualCameraManager


def find_common_centers(obj0, img0, mi0, obj1, img1, mi1):
    """Find common marker centers visible in both views by matching IDs."""
    if obj0 is None or obj1 is None or mi0 is None or mi1 is None:
        return None, None, None

    ids0 = set(int(m[0]) for m in mi0)
    ids1 = set(int(m[0]) for m in mi1)
    common_ids = ids0 & ids1

    if len(common_ids) < 6:
        return None, None, None

    id_to_idx0 = {int(mi0[i][0]): i for i in range(len(mi0))}
    id_to_idx1 = {int(mi1[i][0]): i for i in range(len(mi1))}

    common_obj = []
    common_img0 = []
    common_img1 = []
    for cid in sorted(common_ids):
        i0 = id_to_idx0[cid]
        i1 = id_to_idx1[cid]
        common_obj.append(obj0[i0])
        common_img0.append(img0[i0])
        common_img1.append(img1[i1])

    return (
        np.array(common_obj, dtype=np.float32),
        np.array(common_img0, dtype=np.float32),
        np.array(common_img1, dtype=np.float32),
    )


def stereo_calibrate_from_images(cam0_dir, cam1_dir, cam0_intrinsic, cam1_intrinsic,
                                 cfg, detector, image_size):
    """Perform stereo calibration from saved image pairs."""
    cam0_paths = sorted(glob.glob(os.path.join(cam0_dir, "*.png"))
                        + glob.glob(os.path.join(cam0_dir, "*.jpg")))
    cam1_paths = sorted(glob.glob(os.path.join(cam1_dir, "*.png"))
                        + glob.glob(os.path.join(cam1_dir, "*.jpg")))

    n = min(len(cam0_paths), len(cam1_paths))
    if n == 0:
        print("No stereo image pairs found")
        return None

    all_obj = []
    all_img0 = []
    all_img1 = []

    for i in range(n):
        img0 = cv2.imread(cam0_paths[i])
        img1 = cv2.imread(cam1_paths[i])
        if img0 is None or img1 is None:
            continue
        gray0 = cv2.cvtColor(img0, cv2.COLOR_BGR2GRAY)
        gray1 = cv2.cvtColor(img1, cv2.COLOR_BGR2GRAY)

        o0, p0, _, mi0 = detect_board_centers(gray0, cfg, detector)
        o1, p1, _, mi1 = detect_board_centers(gray1, cfg, detector)

        obj, ip0, ip1 = find_common_centers(o0, p0, mi0, o1, p1, mi1)
        if obj is not None:
            all_obj.append(obj.reshape(-1, 1, 3))
            all_img0.append(ip0.reshape(-1, 1, 2))
            all_img1.append(ip1.reshape(-1, 1, 2))
            print(f"  pair {i:03d}: {len(obj)} common centers")
        else:
            print(f"  pair {i:03d}: insufficient common markers, skipped")

    if len(all_obj) < 5:
        print(f"Not enough valid pairs (need>=5, have {len(all_obj)})")
        return None

    K0 = np.array(cam0_intrinsic["camera_matrix"])
    D0 = np.array(cam0_intrinsic["dist_coeffs"])
    K1 = np.array(cam1_intrinsic["camera_matrix"])
    D1 = np.array(cam1_intrinsic["dist_coeffs"])

    print(f"\nStereo calibrating with {len(all_obj)} valid pairs ...")
    ret, K0, D0, K1, D1, R, T, E, F = cv2.stereoCalibrate(
        all_obj, all_img0, all_img1,
        K0, D0, K1, D1,
        tuple(image_size),
        flags=cv2.CALIB_FIX_INTRINSIC,
    )

    print(f"Stereo calibration done! Reprojection error: {ret:.4f} px")
    print(f"R:\n{R}")
    print(f"T: {T.ravel()}")

    return {
        "reprojection_error": ret,
        "R": R, "T": T, "E": E, "F": F,
        "cam0_matrix": K0, "cam0_dist": D0,
        "cam1_matrix": K1, "cam1_dist": D1,
        "image_size": list(image_size),
    }


def capture_stereo_images(manager: DualCameraManager, cfg, detector,
                          cam0_dir: str, cam1_dir: str, num_images: int = 20):
    """Interactive synchronized capture for stereo calibration."""
    ensure_dirs(cam0_dir, cam1_dir)
    captured = 0

    print(f"\n--- Stereo calibration capture ---")
    print(f"SPACE=capture | Q=done | Target: {num_images} pairs")

    manager.start_software_trigger()

    while captured < num_images:
        img0, _, img1, _ = manager.trigger_and_grab()
        if img0 is None or img1 is None:
            continue

        gray0 = cv2.cvtColor(img0, cv2.COLOR_BGR2GRAY)
        gray1 = cv2.cvtColor(img1, cv2.COLOR_BGR2GRAY)
        o0, p0, mc0, mi0 = detect_board_centers(gray0, cfg, detector)
        o1, p1, mc1, mi1 = detect_board_centers(gray1, cfg, detector)

        vis0 = draw_board_detection(img0, mc0, mi0)
        vis1 = draw_board_detection(img1, mc1, mi1)

        obj, _, _ = find_common_centers(o0, p0, mi0, o1, p1, mi1)
        n0 = 0 if mi0 is None else len(mi0)
        n1 = 0 if mi1 is None else len(mi1)
        n_common = 0 if obj is None else len(obj)
        status = f"Captured: {captured}/{num_images} | M: {n0},{n1} | Common: {n_common}"
        color = (0, 255, 0) if obj is not None else (0, 0, 255)
        cv2.putText(vis0, status, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
        cv2.putText(vis1, status, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

        preview_stereo(vis0, vis1, scale=0.35, window_name="Stereo Calibration")

        key = cv2.waitKey(30) & 0xFF
        if key == ord(' '):
            if obj is not None and len(obj) >= 6:
                cv2.imwrite(os.path.join(cam0_dir, f"stereo_{captured:03d}.png"), img0)
                cv2.imwrite(os.path.join(cam1_dir, f"stereo_{captured:03d}.png"), img1)
                captured += 1
                print(f"  [{captured}/{num_images}] saved ({n_common} common centers)")
            else:
                print(f"  Not enough common markers ({n_common}), reposition board")
        elif key == ord('q'):
            break

    manager.cam0.stop_grabbing()
    manager.cam1.stop_grabbing()
    cv2.destroyAllWindows()
    print(f"Capture done: {captured} pairs")
    return captured


def main():
    parser = argparse.ArgumentParser(description="Stereo extrinsic calibration")
    parser.add_argument("--from-files", action="store_true")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    _, detector = get_board_and_detector(cfg)
    calib_dir = cfg["calibration"]["output_dir"]
    results_dir = os.path.join(calib_dir, "results")
    stereo_cam0_dir = os.path.join(calib_dir, "stereo_cam0")
    stereo_cam1_dir = os.path.join(calib_dir, "stereo_cam1")
    ensure_dirs(results_dir, stereo_cam0_dir, stereo_cam1_dir)

    cam0_calib_path = os.path.join(results_dir, "cam0_intrinsic.json")
    cam1_calib_path = os.path.join(results_dir, "cam1_intrinsic.json")

    if not os.path.exists(cam0_calib_path) or not os.path.exists(cam1_calib_path):
        print("Error: run calibrate_intrinsic.py first")
        print(f"  Need: {cam0_calib_path}")
        print(f"  Need: {cam1_calib_path}")
        return

    cam0_intrinsic = load_calibration(cam0_calib_path)
    cam1_intrinsic = load_calibration(cam1_calib_path)
    image_size = cam0_intrinsic["image_size"]

    if not args.from_files:
        cam_cfg = cfg["cameras"]
        gev_scpd, image_node_num = get_camera_stream_params(cfg)
        manager = DualCameraManager(
            cam0_sn=cam_cfg["cam0"]["serial_number"],
            cam1_sn=cam_cfg["cam1"]["serial_number"],
            exposure_time=cfg["camera_params"]["exposure_time"],
            gain=cfg["camera_params"]["gain"],
            gev_scpd=gev_scpd,
            image_node_num=image_node_num,
        )
        with manager:
            capture_stereo_images(
                manager, cfg, detector,
                stereo_cam0_dir, stereo_cam1_dir,
                cfg["calibration"]["num_images"],
            )

    result = stereo_calibrate_from_images(
        stereo_cam0_dir, stereo_cam1_dir,
        cam0_intrinsic, cam1_intrinsic,
        cfg, detector, image_size,
    )
    if result:
        save_calibration(os.path.join(results_dir, "stereo_calibration.json"), result)


if __name__ == "__main__":
    main()
