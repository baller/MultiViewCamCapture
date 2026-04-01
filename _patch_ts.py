from pathlib import Path

root = Path(".")

# 1) utils.py
u = (root / "utils.py").read_text(encoding="utf-8")
if "def get_ptp_params" not in u:
    u = u.replace(
        "    )\n\n\ndef ensure_dirs(*dirs):",
        "    )\n\n\ndef get_ptp_params(cfg: dict) -> tuple:\n"
        "    \"\"\"IEEE 1588 from camera_params: (gev_ieee1588, gev_ieee1588_slave).\"\"\"\n"
        "    cp = cfg.get(\"camera_params\") or {}\n"
        "    return (\n"
        "        bool(cp.get(\"gev_ieee1588\", False)),\n"
        "        bool(cp.get(\"gev_ieee1588_slave\", True)),\n"
        "    )\n\n\ndef ensure_dirs(*dirs):",
    )
    (root / "utils.py").write_text(u, encoding="utf-8")
    print("ok utils")
else:
    print("skip utils")

# 2) camera_manager.py
cm = (root / "camera_manager.py").read_text(encoding="utf-8")
old_sig = """    def open(self, device_list: MV_CC_DEVICE_INFO_LIST,
             exposure_time: float = 30000, gain: float = 0.0,
             gev_scpd: int = 8000, image_node_num: int = 5):"""
new_sig = """    def open(self, device_list: MV_CC_DEVICE_INFO_LIST,
             exposure_time: float = 30000, gain: float = 0.0,
             gev_scpd: int = 8000, image_node_num: int = 5,
             gev_ieee1588: bool = False, gev_ieee1588_slave: bool = True):"""
if new_sig not in cm:
    cm = cm.replace(old_sig, new_sig)

old_tail = """        self.cam.MV_CC_SetFloatValue("Gain", float(gain))

    def set_frame_rate(self, fps: float):"""
new_tail = """        self.cam.MV_CC_SetFloatValue("Gain", float(gain))

        if (self._device_info.nTLayerType in (MV_GIGE_DEVICE, 0x00000100)
                and gev_ieee1588):
            self._apply_gige_ieee1588(gev_ieee1588_slave)

    def _apply_gige_ieee1588(self, as_slave: bool):
        ret = self.cam.MV_CC_SetBoolValue("GevIEEE1588", True)
        if ret != 0:
            print(f"[{self.name}] WARN: GevIEEE1588=True failed [0x{ret:08x}]")
        else:
            print(f"[{self.name}] GevIEEE1588 enabled")
        if as_slave:
            ret = self.cam.MV_CC_SetBoolValue("GevIEEE1588Slave", True)
            if ret != 0:
                print(f"[{self.name}] WARN: GevIEEE1588Slave=True failed [0x{ret:08x}]")
            else:
                print(f"[{self.name}] GevIEEE1588Slave enabled")

    def set_frame_rate(self, fps: float):"""
if "_apply_gige_ieee1588" not in cm:
    cm = cm.replace(old_tail, new_tail)

old_dm = """    def __init__(self, cam0_sn: str, cam1_sn: str,
                 exposure_time: float = 30000, gain: float = 0.0,
                 gev_scpd: int = 8000, image_node_num: int = 5):
        self.cam0 = HikCamera("cam0", cam0_sn)
        self.cam1 = HikCamera("cam1", cam1_sn)
        self.exposure_time = exposure_time
        self.gain = gain
        self.gev_scpd = gev_scpd
        self.image_node_num = image_node_num
        self._device_list = None"""
new_dm = """    def __init__(self, cam0_sn: str, cam1_sn: str,
                 exposure_time: float = 30000, gain: float = 0.0,
                 gev_scpd: int = 8000, image_node_num: int = 5,
                 gev_ieee1588: bool = False, gev_ieee1588_slave: bool = True):
        self.cam0 = HikCamera("cam0", cam0_sn)
        self.cam1 = HikCamera("cam1", cam1_sn)
        self.exposure_time = exposure_time
        self.gain = gain
        self.gev_scpd = gev_scpd
        self.image_node_num = image_node_num
        self.gev_ieee1588 = gev_ieee1588
        self.gev_ieee1588_slave = gev_ieee1588_slave
        self._device_list = None"""
if "self.gev_ieee1588" not in cm:
    cm = cm.replace(old_dm, new_dm)

old_open_call = """        self.cam0.open(
            self._device_list, self.exposure_time, self.gain,
            self.gev_scpd, self.image_node_num,
        )
        self.cam1.open(
            self._device_list, self.exposure_time, self.gain,
            self.gev_scpd, self.image_node_num,
        )"""
new_open_call = """        self.cam0.open(
            self._device_list, self.exposure_time, self.gain,
            self.gev_scpd, self.image_node_num,
            self.gev_ieee1588, self.gev_ieee1588_slave,
        )
        self.cam1.open(
            self._device_list, self.exposure_time, self.gain,
            self.gev_scpd, self.image_node_num,
            self.gev_ieee1588, self.gev_ieee1588_slave,
        )"""
if "self.gev_ieee1588_slave" not in cm or "gev_ieee1588_slave," not in cm.split("self.cam0.open")[1][:400]:
    cm = cm.replace(old_open_call, new_open_call)

(root / "camera_manager.py").write_text(cm, encoding="utf-8")
print("ok camera_manager")
