"""
Single-camera intrinsic calibration using AprilTag GridBoard marker centers.

Usage:
    python calibrate_intrinsic.py                # Live capture + calibrate
    python calibrate_intrinsic.py --from-files   # Calibrate from saved images
"""

import argparse
import os
import glob
import cv2
import numpy as np

from utils import (
    load_config, ensure_dirs, get_board_and_detector, get_camera_stream_params,
    detect_board_centers, draw_board_detection, save_calibration,
)
from camera_manager import DualCameraManager


def calibrate_from_images(image_dir: str, cfg: dict, detector):
    """Calibrate one camera from saved images using marker centers."""
    image_paths = sorted(
        glob.glob(os.path.join(image_dir, "*.png"))
        + glob.glob(os.path.join(image_dir, "*.jpg"))
    )
    if not image_paths:
        print(f"No images in {image_dir}")
        return None

    all_obj = []
    all_img = []
    image_size = None

    for path in image_paths:
        img = cv2.imread(path)
        if img is None:
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        if image_size is None:
            image_size = (gray.shape[1], gray.shape[0])

        obj_pts, img_pts, mc, mi = detect_board_centers(gray, cfg, detector)
        if obj_pts is not None and len(obj_pts) >= 6:
            all_obj.append(obj_pts.reshape(-1, 1, 3))
            all_img.append(img_pts.reshape(-1, 1, 2))
            print(f"  {os.path.basename(path)}: {len(obj_pts)} marker centers")
        else:
            n = 0 if mi is None else len(mi)
            print(f"  {os.path.basename(path)}: {n} markers (insufficient)")

    if len(all_obj) < 5:
        print(f"Not enough valid images (need>=5, have {len(all_obj)})")
        return None

    print(f"\nCalibrating with {len(all_obj)} valid images (marker centers) ...")
    ret, camera_matrix, dist_coeffs, rvecs, tvecs = cv2.calibrateCamera(
        all_obj, all_img, image_size, None, None,
    )

    print(f"Calibration done! Reprojection error: {ret:.4f} px")
    print(f"Camera matrix:\n{camera_matrix}")
    print(f"Distortion: {dist_coeffs.ravel()[:5]}")

    return {
        "reprojection_error": ret,
        "camera_matrix": camera_matrix,
        "dist_coeffs": dist_coeffs,
        "image_size": list(image_size),
    }


def capture_calibration_images(cam_name: str, camera, cfg: dict, detector,
                               output_dir: str, num_images: int = 20):
    """Interactive capture: live feed, press SPACE to capture."""
    ensure_dirs(output_dir)
    captured = 0

    print(f"\n--- {cam_name} intrinsic calibration capture ---")
    print(f"SPACE=capture | Q=done | Target: {num_images} images")

    camera.set_continuous_mode()
    camera.start_grabbing()

    while captured < num_images:
        img, info = camera.grab_frame(1000)
        if img is None:
            continue

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        obj_pts, img_pts, mc, mi = detect_board_centers(gray, cfg, detector)
        vis = draw_board_detection(img, mc, mi)

        n_markers = 0 if mi is None else len(mi)
        ok = obj_pts is not None and len(obj_pts) >= 6
        status = f"{cam_name} | Captured: {captured}/{num_images} | Markers: {n_markers}"
        color = (0, 255, 0) if ok else (0, 0, 255)
        cv2.putText(vis, status, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)

        display = cv2.resize(vis, None, fx=0.4, fy=0.4)
        cv2.imshow(f"Calibration - {cam_name}", display)

        key = cv2.waitKey(30) & 0xFF
        if key == ord(' '):
            if ok:
                fname = os.path.join(output_dir, f"calib_{captured:03d}.png")
                cv2.imwrite(fname, img)
                captured += 1
                print(f"  [{captured}/{num_images}] saved {fname} ({n_markers} markers)")
            else:
                print(f"  Not enough markers ({n_markers}), adjust board position")
        elif key == ord('q'):
            break

    camera.stop_grabbing()
    cv2.destroyAllWindows()
    print(f"{cam_name} capture done: {captured} images")
    return captured


def main():
    parser = argparse.ArgumentParser(description="Intrinsic calibration (AprilTag centers)")
    parser.add_argument("--from-files", action="store_true",
                        help="Calibrate from saved images")
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args()

    cfg = load_config(args.config)
    _, detector = get_board_and_detector(cfg)
    calib_dir = cfg["calibration"]["output_dir"]
    results_dir = os.path.join(calib_dir, "results")
    ensure_dirs(results_dir)

    if args.from_files:
        for cam_name in ("cam0", "cam1"):
            img_dir = os.path.join(calib_dir, cam_name)
            print(f"\n=== Calibrating {cam_name} (from {img_dir}) ===")
            result = calibrate_from_images(img_dir, cfg, detector)
            if result:
                save_calibration(
                    os.path.join(results_dir, f"{cam_name}_intrinsic.json"),
                    result,
                )
    else:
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
            num_images = cfg["calibration"]["num_images"]
            for cam_name, cam_obj in [("cam0", manager.cam0), ("cam1", manager.cam1)]:
                img_dir = os.path.join(calib_dir, cam_name)
                capture_calibration_images(
                    cam_name, cam_obj, cfg, detector, img_dir, num_images
                )
                print(f"\n=== Calibrating {cam_name} ===")
                result = calibrate_from_images(img_dir, cfg, detector)
                if result:
                    save_calibration(
                        os.path.join(results_dir, f"{cam_name}_intrinsic.json"),
                        result,
                    )


if __name__ == "__main__":
    main()
