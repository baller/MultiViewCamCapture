# 双目工业相机多视角数据采集系统

基于两台海康威视 MV-CS050-10GC 工业相机的多视角同步数据采集系统。完成相机内参/外参标定后，可以录制同步 MP4 视频，并导出为 GPS+ 数据集格式，用于新视角合成等下游任务的训练数据。

---

## 目录

- [硬件需求](#硬件需求)
- [软件依赖](#软件依赖)
- [环境搭建](#环境搭建)
- [网络配置](#网络配置)
- [项目文件结构](#项目文件结构)
- [操作流程](#操作流程)
  - [Step 0: 测试相机连接](#step-0-测试相机连接)
  - [Step 1: 内参标定](#step-1-内参标定)
  - [Step 2: 外参标定（双目标定）](#step-2-外参标定双目标定)
  - [Step 3: 录制 MP4 视频](#step-3-录制-mp4-视频)
  - [Step 4: 导出 GPS+ 数据集](#step-4-导出-gps-数据集)
- [GPS+ 输出格式详解](#gps-输出格式详解)
- [配置文件说明](#配置文件说明)
- [常见问题](#常见问题)

---

## 硬件需求

| 硬件 | 规格 |
|------|------|
| 相机 | 海康威视 MV-CS050-10GC × 2（500 万像素 GigE 彩色相机，传感器 2448×2048） |
| 网络 | 千兆交换机 × 1，千兆网线 × 3（主机 + 两台相机各一根） |
| 标定板 | AprilTag GridBoard（6×6 布局，tag 尺寸 8.8cm，间距 2.64cm，字典 `36h11`） |
| 主机 | Windows 10/11，千兆网口 |

### 标定板规格图

```
+-----+  +-----+  +-----+  ...  (6 列)
| Tag |  | Tag |  | Tag |
| 8.8 |  | 8.8 |  | 8.8 |  cm
+-----+  +-----+  +-----+
  2.64cm 间距
+-----+  +-----+  +-----+
  ...     (共 6 行 × 6 列 = 36 个 AprilTag)
```

可自行打印，确保打印尺寸精确，标定精度取决于此。

---

## 软件依赖

- **Anaconda / Miniconda**：管理 Python 环境
- **海康威视 MVS 客户端**：安装后提供 SDK（`MvCameraControl.dll` 等），下载地址：[海康机器人 MVS 下载页](https://www.hikrobotics.com/cn/machinevision/service/download)
  - 安装路径默认为 `C:\Program Files (x86)\Common Files\MVS\`
  - 本项目需要其中的 **Runtime DLL** 和 **Python 接口**（已包含在 `MvImport/` 目录中）

---

## 环境搭建

### 1. 创建 Conda 环境

```bash
conda create -n multiview python=3.10 -y
```

### 2. 安装 Python 依赖

```bash
conda activate multiview
pip install opencv-contrib-python numpy scipy pyyaml matplotlib Pillow
```

### 3. 验证安装

```bash
conda activate multiview
python -c "import cv2; print('OpenCV', cv2.__version__); import numpy; print('NumPy', numpy.__version__)"
```

应输出 OpenCV 和 NumPy 的版本号，无报错即可。

---

## 网络配置

### IP 地址规划

| 设备 | IP 地址 |
|------|---------|
| 主机（本机） | 192.168.10.10 |
| cam0（相机 0） | 192.168.10.12 |
| cam1（相机 1） | 192.168.10.11 |

### 配置步骤

1. **设置主机网卡 IP**
   - 打开 `控制面板 → 网络和 Internet → 网络连接`
   - 右键连接相机的网卡 → `属性` → `Internet 协议版本 4 (TCP/IPv4)`
   - 设为固定 IP：`192.168.10.10`，子网掩码 `255.255.255.0`

2. **设置相机 IP**
   - 打开海康 MVS 客户端，搜索设备
   - 分别右键相机 → `修改 IP` → 设置为 `192.168.10.12` 和 `192.168.10.11`

3. **验证网络连通**

   ```bash
   ping 192.168.10.11
   ping 192.168.10.12
   ```

   确保两台相机都能 ping 通（延迟通常 < 1ms）。

> **重要**：在运行本项目的脚本之前，请先**关闭** MVS 客户端软件，否则会因设备占用导致 `0x80000203` 错误。

---

## 项目文件结构

```
d:\liangsifangFiles\
├── README.md                   ← 本文档
├── config.yaml                 ← 配置文件（相机序列号、标定板参数等）
├── environment.yml             ← Conda 环境定义
├── camera_manager.py           ← 海康 SDK 封装（相机控制核心模块）
├── utils.py                    ← 工具函数（配置加载、标定板检测等）
├── test_cameras.py             ← Step 0: 相机连接测试
├── calibrate_intrinsic.py      ← Step 1: 单目内参标定
├── calibrate_stereo.py         ← Step 2: 双目外参标定
├── capture_data.py             ← Step 3: 双目 MP4 视频录制
├── export_gps_plus.py          ← Step 4: 导出 GPS+ 数据集格式
├── MvImport/                   ← 海康 MVS SDK Python 接口（勿修改）
├── calibration_data/           ← 标定数据（运行标定后生成）
│   ├── cam0/                   ← cam0 内参标定图像
│   ├── cam1/                   ← cam1 内参标定图像
│   ├── stereo_cam0/            ← 外参标定图像（cam0 视角）
│   ├── stereo_cam1/            ← 外参标定图像（cam1 视角）
│   └── results/                ← 标定结果 JSON 文件
│       ├── cam0_intrinsic.json
│       ├── cam1_intrinsic.json
│       └── stereo_calibration.json
└── captured_data/              ← 录制数据（运行录制后生成）
    └── <session_name>/
        ├── cam0.mp4
        ├── cam1.mp4
        ├── metadata.json
        └── gps_plus/           ← 导出的 GPS+ 数据集
```

---

## 操作流程

> 以下所有命令均在 Conda `multiview` 环境下执行。先激活环境：
>
> ```bash
> conda activate multiview
> ```
>
> 或直接使用 Conda 环境中的 Python 可执行文件路径（示例使用 Anaconda 默认安装路径）：
>
> ```
> C:\ProgramData\anaconda3\envs\multiview\python.exe
> ```

### Step 0: 测试相机连接

验证两台相机能正常连接和取图。

```bash
python test_cameras.py
```

**预期输出：**

```
==================================================
Multi-View Capture System - Camera Test
==================================================
Found 2 device(s)
Opened: cam0(DA9728577), cam1(DA9728544)
[OK] Both cameras connected
[OK] Software trigger mode set
[OK] cam0 grab OK: 2448x2048, frame=1
[OK] cam1 grab OK: 2448x2048, frame=1

All tests passed! Camera system ready.
Cameras closed.
```

如果出错，参考末尾 [常见问题](#常见问题) 排查。

---

### Step 1: 内参标定

为两台相机分别标定内参（焦距、主点、畸变系数）。

#### 方式 A：实时拍摄标定（推荐）

```bash
python calibrate_intrinsic.py
```

程序会依次打开 cam0 和 cam1 的实时画面。操作方法：

1. 将 AprilTag 标定板放在相机视野内，确保检测到足够多的标记（画面上方有绿色提示）
2. 按 **空格键** 拍摄一张标定图（图片自动保存到 `calibration_data/camX/`）
3. 变换标定板的角度和位置，拍摄不同位姿（建议覆盖画面各区域）
4. 至少拍 **20 张**（默认目标），拍完后按 **Q** 结束
5. 程序自动对采集的图像进行标定

**拍摄建议：**

- 标定板要倾斜不同角度（水平、竖直、斜 30°/45° 等）
- 标定板在画面的上/下/左/右/中心都要有覆盖
- 每张图应能检测到至少 6 个标记点
- 不要只在画面中心拍，边缘区域的覆盖对畸变标定很重要

#### 方式 B：从已有图像标定

如果之前已经拍好标定图并保存在 `calibration_data/cam0/` 和 `calibration_data/cam1/` 中：

```bash
python calibrate_intrinsic.py --from-files
```

**预期输出：**

```
=== Calibrating cam0 (from calibration_data/cam0) ===
  calib_000.png: 36 marker centers
  calib_001.png: 35 marker centers
  ...
Calibrating with 20 valid images (marker centers) ...
Calibration done! Reprojection error: 0.2143 px
Camera matrix:
[[2430.12    0.   1228.45]
 [   0.   2429.87 1020.33]
 [   0.      0.      1.  ]]
Calibration saved: calibration_data/results/cam0_intrinsic.json

=== Calibrating cam1 (from calibration_data/cam1) ===
  ...
Calibration saved: calibration_data/results/cam1_intrinsic.json
```

**重要指标**：`Reprojection error` 应小于 **0.5 像素**，若大于 1.0 说明标定质量不佳，需要重新拍摄。

---

### Step 2: 外参标定（双目标定）

标定两台相机之间的相对位姿（旋转矩阵 R 和平移向量 T）。

> **前提**：已完成 Step 1，`calibration_data/results/` 下存在 `cam0_intrinsic.json` 和 `cam1_intrinsic.json`。

#### 方式 A：实时拍摄

```bash
python calibrate_stereo.py
```

程序同时显示两台相机的画面。操作方法：

1. 将标定板放在**两台相机都能看到**的位置
2. 确保两个画面都检测到足够标记（Common 数量显示为绿色）
3. 按 **空格键** 同时拍摄一对标定图
4. 变换标定板位姿，拍摄至少 **20 对**
5. 按 **Q** 结束，程序自动进行双目标定

#### 方式 B：从已有图像

```bash
python calibrate_stereo.py --from-files
```

**预期输出：**

```
Stereo calibrating with 20 valid pairs ...
Stereo calibration done! Reprojection error: 0.3521 px
R:
[[ 0.9998  0.0012  0.0189]
 [-0.0015  0.9999  0.0122]
 [-0.0189 -0.0122  0.9997]]
T: [-0.1523  0.0028  0.0041]
Calibration saved: calibration_data/results/stereo_calibration.json
```

R 接近单位矩阵说明两台相机方向几乎一致；T 的第一个分量（约 -0.15）代表两台相机水平间距约 15cm。

---

### Step 3: 录制 MP4 视频

使用两台相机同步录制 MP4 视频。全传感器 2448×2048 采集，经 SDK 颜色转换后缩放至 1024×1024 保存。

> **前提**：已完成 Step 1 和 Step 2 的标定。

```bash
python capture_data.py --session my_recording --duration 30
```

**主要参数：**

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--session` | 当前时间戳 | 录制会话名称（用于创建子目录） |
| `--duration` | 0（手动） | 自动录制时长（秒），0 为手动控制 |
| `--fps` | 20 | 目标帧率 |
| `--exposure` | 0 | 曝光时间（微秒），0 表示使用 config.yaml 中的值 |
| `--size` | 1024 | 输出正方形尺寸 |

**操作方法：**

1. 运行命令后会出现双路预览窗口
2. 按 **空格键** 开始录制（标题显示 `[REC]`）
3. 再按 **空格键** 停止录制
4. 按 **Q** 退出程序

如果使用了 `--duration`，录制到指定时长后自动停止。

**预期输出：**

```
Sensor: 2448x2048 -> resize to 1024x1024

=== MP4 Recording ===
Session:  my_recording
Output:   captured_data\my_recording
FPS:      20.0  |  Exposure: 20000.0us
Size:     1024x1024

SPACE=start/stop | Q=quit

  [REC START]
  [REC STOP] 30.1s, 13.9fps, cam0=418 cam1=418

=== Recording Complete ===
cam0: 418 frames, 152.3MB -> captured_data\my_recording\cam0.mp4
cam1: 418 frames, 148.7MB -> captured_data\my_recording\cam1.mp4
Metadata: captured_data\my_recording\metadata.json

Next: python export_gps_plus.py --session my_recording
```

> **关于帧率**：由于两台 500 万像素相机共享 1Gbps 千兆网络带宽，实际帧率通常在 **13~14 fps** 左右。如需更高帧率，可使用 `--size 512` 减小分辨率，或使用 2.5GbE / 10GbE 网络。

---

### Step 4: 导出 GPS+ 数据集

将录制的视频转换为 GPS+ 格式的训练数据集。

```bash
python export_gps_plus.py --session my_recording
```

**主要参数：**

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--session` | （必填） | 要导出的会话名 |
| `--output` | `<session>/gps_plus` | 输出目录 |
| `--quality` | 95 | JPEG 压缩质量 |
| `--start` | 0 | 起始帧号 |
| `--end` | 0（全部） | 结束帧号，0 表示所有帧 |
| `--step` | 1 | 帧采样间隔（如 2 表示每隔一帧取一帧） |

**示例：只导出第 100~200 帧，每隔 2 帧取一帧**

```bash
python export_gps_plus.py --session my_recording --start 100 --end 200 --step 2
```

**预期输出：**

```
=== Export to GPS+ format ===
Session:     my_recording
Format:      mp4
Output size: 1024x1024
Scale:       x=0.4183 y=0.5000
Frames:      [0, 418) step=1
Output:      captured_data\my_recording\gps_plus

  50 frames exported...
  100 frames exported...
  ...

=== Export Complete ===
Frames exported: 418
Output:      captured_data\my_recording\gps_plus
  img/       418 x 2 images (1024x1024)
  mask/      418 x 2 masks
  parameter/ 418 x (cameras.json + 0_1.json)
  calibration_full.json
```

---

## GPS+ 输出格式详解

导出后的目录结构如下：

```
gps_plus/
├── calibration_full.json          ← 全局相机标定信息
├── img/
│   ├── my_recording_0000/
│   │   ├── 0.jpg                  ← cam0 图像（1024×1024）
│   │   └── 1.jpg                  ← cam1 图像（1024×1024）
│   ├── my_recording_0001/
│   │   ├── 0.jpg
│   │   └── 1.jpg
│   └── ...
├── mask/
│   ├── my_recording_0000/
│   │   ├── 0.jpg                  ← cam0 掩码（全白 = 全部有效）
│   │   └── 1.jpg                  ← cam1 掩码
│   └── ...
└── parameter/
    ├── my_recording_0000/
    │   ├── cameras.json            ← 该帧的相机参数
    │   └── 0_1.json                ← cam0-cam1 对的参数
    └── ...
```

### calibration_full.json

每台相机一个条目（以序列号为 key），包含：

```json
{
    "DA9728577": {
        "K": [fx, 0, cx, 0, fy, cy, 0, 0, 1],
        "R": [1, 0, 0, 0, 1, 0, 0, 0, 1],
        "T": [0, 0, 0],
        "distCoeff": [k1, k2, p1, p2, k3],
        "imgSize": [1024, 1024],
        "rectifyAlpha": 0.0
    },
    "DA9728544": {
        "K": [...],
        "R": [...],
        "T": [tx, ty, tz],
        "distCoeff": [...],
        "imgSize": [1024, 1024],
        "rectifyAlpha": 0.0
    }
}
```

- cam0 的 R 为单位矩阵、T 为零向量（作为世界坐标系参考）
- cam1 的 R、T 为双目标定得到的相对位姿
- K 是已经按缩放比例调整过的内参（适配 1024×1024 输出分辨率）

### cameras.json（每帧）

```json
{
    "0": {
        "intrinsic": [[fx, 0, cx], [0, fy, cy], [0, 0, 1]],
        "extrinsic": [[r11, r12, r13, tx], [r21, r22, r23, ty], [r31, r32, r33, tz]]
    },
    "1": { ... },
    "Tf_x": <float>
}
```

- `intrinsic`：3×3 内参矩阵
- `extrinsic`：3×4 外参矩阵 [R|T]
- `Tf_x`：基线距离 × 焦距（用于立体匹配）

### 0_1.json（每帧的 cam0-cam1 对）

```json
{
    "intr0": [[...]], "intr1": [[...]],
    "extr0": [[...]], "extr1": [[...]],
    "Tf_x": <float>
}
```

---

## 配置文件说明

所有参数集中在 `config.yaml` 中：

```yaml
cameras:
  cam0:
    serial_number: "DA9728577"   # cam0 序列号（在 MVS 客户端中查看）
    ip: "192.168.10.12"          # cam0 IP 地址
    name: "cam0"
  cam1:
    serial_number: "DA9728544"   # cam1 序列号
    ip: "192.168.10.11"          # cam1 IP 地址
    name: "cam1"

host:
  ip: "192.168.10.10"            # 主机 IP

camera_params:
  exposure_time: 20000           # 曝光时间（微秒），建议 15000~30000
  gain: 0.0                      # 增益（0 表示不增益，减少噪声）
  packet_size: 8164              # GigE 网络包大小（由 SDK 自动优化）

board:
  type: "gridboard"              # 标定板类型（AprilTag GridBoard）
  markers_x: 6                   # 水平方向标记数
  markers_y: 6                   # 垂直方向标记数
  marker_length: 0.088           # 每个标记边长（米），必须与实际打印尺寸一致
  marker_separation: 0.0264      # 标记之间间距（米）
  dictionary: "DICT_APRILTAG_36h11"  # AprilTag 字典类型

calibration:
  num_images: 20                 # 建议标定图像数量
  output_dir: "calibration_data" # 标定数据存储目录

capture:
  output_dir: "captured_data"    # 录制数据存储目录
  image_format: "png"            # 标定图像格式
  preview_scale: 0.5             # 预览窗口缩放
```

### 如果更换了相机

1. 在 MVS 客户端中找到新相机的**序列号**
2. 修改 `config.yaml` 中对应的 `serial_number`
3. 重新运行 Step 0 测试，然后重新完成 Step 1~4 标定和录制

### 如果更换了标定板

修改 `board` 部分中的参数（尺寸、间距、布局），**务必确保与实物一致**。

---

## 常见问题

### Q1: `0x80000203` — 设备访问被拒绝

**原因**：另一个程序（通常是 MVS 客户端）正在占用相机。

**解决**：
1. 关闭海康 MVS 客户端
2. 如果仍然报错，打开任务管理器，结束所有 `python.exe` 进程（可能有之前未正常退出的）
3. 重试

### Q2: 找不到相机设备

**排查步骤**：
1. 确认网线连接正常，交换机指示灯亮起
2. `ping 192.168.10.11` 和 `ping 192.168.10.12` 是否通
3. 检查主机网卡 IP 是否设置为 `192.168.10.10`
4. 确认 `config.yaml` 中序列号正确（在 MVS 客户端查看）

### Q3: 帧率只有 13~14 fps，达不到 20 fps

**原因**：两台 500 万像素（2448×2048）相机以 BayerRG8 格式通过 1Gbps 网络传输，单帧约 5MB，两台共享时约 10MB/帧，1Gbps ≈ 125MB/s，理论极限约 12.5fps。

**缓解方案**：
- 升级到 2.5GbE 或 10GbE 网卡和交换机
- 减小录制尺寸：`--size 512`
- 如果不需要全传感器画面，可以在代码中启用 ROI 裁切减少数据量

### Q4: 标定重投影误差过大（> 1.0 px）

**排查**：
- 确保标定板打印尺寸精确（用尺量 tag 边长是否为 8.8cm）
- 拍摄时标定板要覆盖画面各区域和多种角度
- 每张图检测到的标记数应 ≥ 6 个
- 重新拍摄并标定

### Q5: 颜色不正确（偏红/偏绿）

本系统在录制时使用 SDK 进行 Bayer 到 BGR 的颜色转换，能自动保证正确颜色。如果在自定义脚本中进行原始 Bayer 解码，需使用 `camera_manager.py` 中的 `detect_bayer_code()` 方法检测正确的 OpenCV Bayer 模式。

### Q6: DLL 加载失败 / MvCameraControl.dll 找不到

**解决**：
1. 确认已安装海康 MVS 客户端软件
2. 检查 `C:\Program Files (x86)\Common Files\MVS\Runtime\Win64_x64\` 目录是否存在
3. 如果安装路径不同，修改 `camera_manager.py` 顶部的 `_runtime_dirs` 列表

### Q7: `conda activate multiview` 报错

如果在 PowerShell 中激活失败：

```bash
conda init powershell
```

然后重新打开终端，再执行 `conda activate multiview`。

或直接使用完整路径调用 Python：

```bash
& "C:\ProgramData\anaconda3\envs\multiview\python.exe" script_name.py
```
