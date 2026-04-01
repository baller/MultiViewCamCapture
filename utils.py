import os
import json
import yaml
import cv2
import numpy as np
from pathlib import Path


def load_config(config_path: str = "config.yaml") -> dict:
    with open(config_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def get_camera_stream_params(cfg: dict) -> tuple:
    """GigE tuning from camera_params: (gev_scpd, image_node_num)."""
    cp = cfg.get("camera_params") or {}
    return (
        int(cp.get("gev_scpd", 0)),
        int(cp.get("image_node_num", 10)),
    )


def ensure_dirs(*dirs):
    for d in dirs:
        os.makedirs(d, exist_ok=True)


def get_board_and_detector(cfg: dict):
    """Create an AprilTag GridBoard and ArucoDetector from config."""
    board_cfg = cfg["board"]
    aruco_dict = cv2.aruco.getPredefinedDictionary(
        getattr(cv2.aruco, board_cfg["dictionary"])
    )
    board = cv2.aruco.GridBoard(
        (board_cfg["markers_x"], board_cfg["markers_y"]),
        markerLength=board_cfg["marker_length"],
        markerSeparation=board_cfg["marker_separation"],
        dictionary=aruco_dict,
    )
    detector = cv2.aruco.ArucoDetector(aruco_dict, cv2.aruco.DetectorParameters())
    return board, detector


def detect_board_centers(image: np.ndarray, cfg: dict, detector,
                         min_markers: int = 4):
    """Detect AprilTag markers and return 3D/2D correspondences using
    marker CENTERS, which are robust to the corner-position offset
    present in AprilTag detection.

    Returns (obj_points_Nx3, img_points_Nx2, marker_corners, marker_ids).
    """
    board_cfg = cfg["board"]
    markers_x = board_cfg["markers_x"]
    marker_length = board_cfg["marker_length"]
    marker_separation = board_cfg["marker_separation"]
    pitch = marker_length + marker_separation

    marker_corners, marker_ids, _ = detector.detectMarkers(image)

    if marker_ids is None or len(marker_ids) < min_markers:
        return None, None, marker_corners, marker_ids

    obj_pts = []
    img_pts = []
    for k, mid in enumerate(marker_ids):
        marker_id = int(mid[0])
        col = marker_id % markers_x
        row = marker_id // markers_x
        cx3 = col * pitch + marker_length / 2.0
        cy3 = row * pitch + marker_length / 2.0
        obj_pts.append([cx3, cy3, 0.0])
        center_2d = marker_corners[k][0].mean(axis=0)
        img_pts.append(center_2d)

    obj_pts = np.array(obj_pts, dtype=np.float32)
    img_pts = np.array(img_pts, dtype=np.float32)

    return obj_pts, img_pts, marker_corners, marker_ids


def draw_board_detection(image: np.ndarray, marker_corners, marker_ids) -> np.ndarray:
    vis = image.copy()
    if marker_ids is not None:
        cv2.aruco.drawDetectedMarkers(vis, marker_corners, marker_ids)
    return vis


def preview_stereo(img0: np.ndarray, img1: np.ndarray,
                   scale: float = 0.5, window_name: str = "Stereo Preview"):
    """Show two images side by side."""
    h0, w0 = img0.shape[:2]
    h1, w1 = img1.shape[:2]
    h = max(h0, h1)

    pad0 = np.zeros((h - h0, w0, 3), dtype=np.uint8) if h > h0 else np.empty((0, w0, 3), dtype=np.uint8)
    pad1 = np.zeros((h - h1, w1, 3), dtype=np.uint8) if h > h1 else np.empty((0, w1, 3), dtype=np.uint8)

    combined = np.hstack([
        np.vstack([img0, pad0]),
        np.vstack([img1, pad1]),
    ])
    if scale != 1.0:
        combined = cv2.resize(combined, None, fx=scale, fy=scale)
    cv2.imshow(window_name, combined)


def save_calibration(filepath: str, data: dict):
    """Save calibration results to JSON (convert numpy arrays to lists)."""

    def convert(obj):
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, (np.float32, np.float64)):
            return float(obj)
        if isinstance(obj, (np.int32, np.int64)):
            return int(obj)
        raise TypeError(f"Cannot serialize {type(obj)}")

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=convert, ensure_ascii=False)
    print(f"Calibration saved: {filepath}")


def load_calibration(filepath: str) -> dict:
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    for key in ("camera_matrix", "dist_coeffs", "R", "T", "E", "F",
                "R1", "R2", "P1", "P2", "Q"):
        if key in data and data[key] is not None:
            data[key] = np.array(data[key])
    return data
