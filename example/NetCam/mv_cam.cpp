/******************************************************************************
* MIT License (Modified - Non-Commercial)
*
* Copyright (c) 2025 Cao Yinong
*
* Permission is hereby granted, free of charge, to any person obtaining a copy
* of this software and associated documentation files (the "Software"), to deal
* in the Software WITHOUT RESTRICTION for NON-COMMERCIAL purposes only, subject
* to the following conditions:
*
* 1. The above copyright notice and this permission notice shall be included
*    in all copies or substantial portions of the Software.
*
* 2. COMMERCIAL USE PROHIBITION: This software shall NOT be used for any
*    commercial purposes without explicit written permission from Cao Yinong.
*
* THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
* IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
* FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT.
******************************************************************************/


#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#endif

#include "mv_cam.h"
#include "infinite_sense.h"
#include "MvCameraControl.h"
#include <algorithm>
#include <cctype>
#include <cstring>
#include <set>
#include <string>
#include <vector>
#include <iostream>
#include <chrono>
#include <atomic>
#include <mutex>
#include <limits>

using namespace infinite_sense;

#define LOG_INFO(msg) std::cout << "[INFO] " << msg << std::endl
#define LOG_ERROR(msg) std::cerr << "[ERROR] " << msg << std::endl
#define LOG_WARN(msg) std::cout << "[WARN] " << msg << std::endl

namespace {

std::string TrimUserId(const char* raw) {
  if (!raw) return {};
  std::string s(raw);
  while (!s.empty() && std::isspace(static_cast<unsigned char>(s.front()))) s.erase(s.begin());
  while (!s.empty() && std::isspace(static_cast<unsigned char>(s.back()))) s.pop_back();
  return s;
}

std::string NormalizeEnumSym(const std::string& sym) {
  std::string out;
  for (char c : sym) {
    if (c == ' ' || c == '_') continue;
    out += static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  }
  return out;
}

int ScoreTriggerSelectorSymbolic(const std::string& sym_norm) {
  if (sym_norm.find("framestart") != std::string::npos) return 300;
  if (sym_norm.find("acquisitionstart") != std::string::npos) return 200;
  if (sym_norm.find("linestart") != std::string::npos) return 100;
  return 0;
}

int ScoreTriggerActivationSymbolic(const std::string& sym_norm) {
  if (sym_norm.find("risingedge") != std::string::npos) return 200;
  if (sym_norm.find("rise") != std::string::npos) return 150;
  if (sym_norm.find("levelhigh") != std::string::npos) return 100;
  return 0;
}

bool SetTriggerSelectorFromDevice(void* handle, const char* cam_tag) {
  MVCC_ENUMVALUE_EX ev{};
  memset(&ev, 0, sizeof(ev));
  if (MV_CC_GetEnumValueEx(handle, "TriggerSelector", &ev) == MV_OK && ev.nSupportedNum > 0) {
    unsigned int n = std::min(ev.nSupportedNum, 256u);
    int best_val = -1;
    int best_score = -1;
    for (unsigned int i = 0; i < n; ++i) {
      MVCC_ENUMENTRY entry{};
      memset(&entry, 0, sizeof(entry));
      entry.nValue = ev.nSupportValue[i];
      if (MV_CC_GetEnumEntrySymbolic(handle, "TriggerSelector", &entry) != MV_OK) continue;
      int sc = ScoreTriggerSelectorSymbolic(NormalizeEnumSym(entry.chSymbolic));
      if (sc > best_score) {
        best_score = sc;
        best_val = static_cast<int>(ev.nSupportValue[i]);
      }
    }
    if (best_val >= 0 && best_score > 0) {
      if (MV_CC_SetEnumValue(handle, "TriggerSelector", static_cast<unsigned int>(best_val)) == MV_OK) {
        return true;
      }
    }
  }
  static const char* kTry[] = {"FrameStart", "AcquisitionStart", "LineStart"};
  for (const char* s : kTry) {
    if (MV_CC_SetEnumValueByString(handle, "TriggerSelector", s) == MV_OK) {
      return true;
    }
  }
  MVCC_ENUMVALUE_EX ev2{};
  memset(&ev2, 0, sizeof(ev2));
  if (MV_CC_GetEnumValueEx(handle, "TriggerSelector", &ev2) == MV_OK && ev2.nSupportedNum > 0) {
    const unsigned int n2 = std::min(ev2.nSupportedNum, 256u);
    for (unsigned int i = 0; i < n2; ++i) {
      if (MV_CC_SetEnumValue(handle, "TriggerSelector", ev2.nSupportValue[i]) == MV_OK) {
        return true;
      }
    }
  }
  LOG_ERROR(cam_tag << ": TriggerSelector could not be set");
  return false;
}

bool SetTriggerActivationFromDevice(void* handle, const char* cam_tag) {
  MVCC_ENUMVALUE_EX ev{};
  memset(&ev, 0, sizeof(ev));
  if (MV_CC_GetEnumValueEx(handle, "TriggerActivation", &ev) == MV_OK && ev.nSupportedNum > 0) {
    unsigned int n = std::min(ev.nSupportedNum, 256u);
    int best_val = -1;
    int best_score = -1;
    for (unsigned int i = 0; i < n; ++i) {
      MVCC_ENUMENTRY entry{};
      memset(&entry, 0, sizeof(entry));
      entry.nValue = ev.nSupportValue[i];
      if (MV_CC_GetEnumEntrySymbolic(handle, "TriggerActivation", &entry) != MV_OK) continue;
      int sc = ScoreTriggerActivationSymbolic(NormalizeEnumSym(entry.chSymbolic));
      if (sc > best_score) {
        best_score = sc;
        best_val = static_cast<int>(ev.nSupportValue[i]);
      }
    }
    if (best_val >= 0 && best_score > 0) {
      if (MV_CC_SetEnumValue(handle, "TriggerActivation", static_cast<unsigned int>(best_val)) == MV_OK) {
        return true;
      }
    }
  }
  static const char* kTry[] = {"RisingEdge", "Rising Edge", "LevelHigh"};
  for (const char* s : kTry) {
    if (MV_CC_SetEnumValueByString(handle, "TriggerActivation", s) == MV_OK) {
      return true;
    }
  }
  LOG_ERROR(cam_tag << ": TriggerActivation could not be set");
  return false;
}

bool ConfigureHardwareTriggerLine0(void* handle, const char* cam_tag) {
  if (!SetTriggerSelectorFromDevice(handle, cam_tag)) return false;
  if (MV_CC_SetEnumValue(handle, "TriggerMode", MV_TRIGGER_MODE_ON) != MV_OK) {
    LOG_ERROR(cam_tag << ": TriggerMode On failed");
    return false;
  }
  if (MV_CC_SetEnumValue(handle, "TriggerSource", MV_TRIGGER_SOURCE_LINE0) != MV_OK) {
    LOG_ERROR(cam_tag << ": TriggerSource Line0 failed");
    return false;
  }
  if (!SetTriggerActivationFromDevice(handle, cam_tag)) return false;
  if (MV_CC_SetTriggerDelay(handle, 0.0f) != MV_OK) {
    MV_CC_SetIntValue(handle, "TriggerDelay", 0);
  }
  return true;
}

void ConfigureGigeStreaming(void* handle, unsigned int gev_scpd, const char* cam_tag) {
  int pkt = MV_CC_GetOptimalPacketSize(handle);
  if (pkt > 0) {
    MV_CC_SetIntValue(handle, "GevSCPSPacketSize", static_cast<unsigned int>(pkt));
  }
  MV_GIGE_SetResend(handle, 1, 100, 50);
  MV_GIGE_SetResendMaxRetryTimes(handle, 50);
  MV_GIGE_SetResendTimeInterval(handle, 10);
  unsigned int scpd = gev_scpd == 0 ? 8000u : gev_scpd;
  if (MV_CC_SetIntValue(handle, "GevSCPD", scpd) != MV_OK) {
    LOG_WARN(cam_tag << ": GevSCPD set failed (non-fatal)");
  }
}

bool ReadDeviceUserId(MV_CC_DEVICE_INFO* p_dev_info, std::string* out_id) {
  void* th = nullptr;
  if (MV_CC_CreateHandle(&th, p_dev_info) != MV_OK) return false;
  if (MV_CC_OpenDevice(th) != MV_OK) {
    MV_CC_DestroyHandle(th);
    return false;
  }
  MVCC_STRINGVALUE sv{};
  memset(&sv, 0, sizeof(sv));
  int nr = MV_CC_GetDeviceUserID(th, &sv);
  MV_CC_CloseDevice(th);
  MV_CC_DestroyHandle(th);
  if (nr != MV_OK) return false;
  *out_id = TrimUserId(sv.chCurValue);
  return true;
}

bool BuildDeviceOrderByUserId(MV_CC_DEVICE_INFO_LIST& list, const std::vector<std::string>& want_order,
                              std::vector<unsigned int>* indices) {
  indices->clear();
  std::set<unsigned int> used;
  for (const std::string& want_raw : want_order) {
    std::string want = want_raw;
    while (!want.empty() && std::isspace(static_cast<unsigned char>(want.front()))) want.erase(want.begin());
    while (!want.empty() && std::isspace(static_cast<unsigned char>(want.back()))) want.pop_back();
    bool found = false;
    for (unsigned int j = 0; j < list.nDeviceNum; ++j) {
      if (used.count(j)) continue;
      if (list.pDeviceInfo[j] == nullptr) continue;
      std::string uid;
      if (!ReadDeviceUserId(list.pDeviceInfo[j], &uid)) continue;
      if (uid == want) {
        indices->push_back(j);
        used.insert(j);
        found = true;
        break;
      }
    }
    if (!found) {
      LOG_ERROR("No camera with Device UserID \"" << want << "\"");
      indices->clear();
      return false;
    }
  }
  return true;
}

uint64_t BuildGigeIpSortKey(const MV_CC_DEVICE_INFO* info, unsigned int fallback_index) {
  if (!info || info->nTLayerType != MV_GIGE_DEVICE) {
    return (static_cast<uint64_t>(1) << 63) | static_cast<uint64_t>(fallback_index);
  }
  const uint32_t raw_ip = info->SpecialInfo.stGigEInfo.nCurrentIp;
  const uint32_t ip1 = (raw_ip & 0xff000000) >> 24;
  const uint32_t ip2 = (raw_ip & 0x00ff0000) >> 16;
  const uint32_t ip3 = (raw_ip & 0x0000ff00) >> 8;
  const uint32_t ip4 = (raw_ip & 0x000000ff);
  const uint32_t ip_key = (ip1 << 24) | (ip2 << 16) | (ip3 << 8) | ip4;
  return static_cast<uint64_t>(ip_key);
}

void BuildDeviceOrderByIp(MV_CC_DEVICE_INFO_LIST& list, std::vector<unsigned int>* indices) {
  indices->clear();
  std::vector<std::pair<uint64_t, unsigned int>> keyed;
  keyed.reserve(list.nDeviceNum);
  for (unsigned int i = 0; i < list.nDeviceNum; ++i) {
    MV_CC_DEVICE_INFO* info = list.pDeviceInfo[i];
    const uint64_t key = BuildGigeIpSortKey(info, i);
    keyed.emplace_back(key, i);
  }
  std::sort(keyed.begin(), keyed.end(),
            [](const std::pair<uint64_t, unsigned int>& a,
               const std::pair<uint64_t, unsigned int>& b) {
              if (a.first != b.first) return a.first < b.first;
              return a.second < b.second;
            });
  for (const auto& kv : keyed) {
    indices->push_back(kv.second);
  }
}

}  // namespace



class RealtimeTriggerQuery {
 private:
  infinite_sense::Synchronizer* synchronizer_ = nullptr;
  std::thread monitor_thread_;
  std::atomic<bool> is_running_{false};

  
  std::atomic<uint64_t> current_trigger_{0};
  mutable std::mutex trigger_mutex_;

  uint64_t last_trigger_ = 0;

 public:
  RealtimeTriggerQuery() = default;
  ~RealtimeTriggerQuery() { Stop(); }

  void SetSynchronizer(infinite_sense::Synchronizer* sync) {
    synchronizer_ = sync;
  }

  void Start() {
    if (is_running_ || !synchronizer_) return;

    is_running_ = true;
    current_trigger_ = 0;
    last_trigger_ = 0;

    monitor_thread_ = std::thread([this]() {
      this->MonitorTriggers();
    });

    LOG_INFO("Realtime trigger query started (1ms poll)");
  }

  void Stop() {
    if (!is_running_) return;
    is_running_ = false;
    if (monitor_thread_.joinable()) {
      monitor_thread_.join();
    }
  }

  
  void MonitorTriggers() {
    static constexpr infinite_sense::TriggerDevice kDevices[] = {
        infinite_sense::CAM_1, infinite_sense::CAM_2,
        infinite_sense::CAM_3, infinite_sense::CAM_4,
        infinite_sense::IMU_1, infinite_sense::IMU_2,
    };

    while (is_running_) {
      uint64_t best_trigger = 0;
      for (auto dev : kDevices) {
        uint64_t t = 0;
        if (GET_LAST_TRIGGER_STATUS(dev, t) && t > 0 &&
            t != std::numeric_limits<uint64_t>::max()) {
          if (t > best_trigger) best_trigger = t;
        }
      }

      if (best_trigger > 0 && best_trigger != last_trigger_) {
        if (last_trigger_ > 0) {
          uint64_t interval = (best_trigger > last_trigger_)
                                  ? (best_trigger - last_trigger_)
                                  : (last_trigger_ - best_trigger);

          if (interval < 50000 || interval > 150000) {
            // Don't update last_trigger_ here; wait for camera-rate interval
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
            continue;
          }
        }

        current_trigger_.store(best_trigger, std::memory_order_release);
        last_trigger_ = best_trigger;
      }

      std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
  }

  
  uint64_t GetCurrentTrigger() const {
    return current_trigger_.load(std::memory_order_acquire);
  }
};

static RealtimeTriggerQuery g_trigger_query;




bool IsBayer(const MvGvspPixelType type) {
  switch (type) {
    case PixelType_Gvsp_BayerGR8:
    case PixelType_Gvsp_BayerRG8:
    case PixelType_Gvsp_BayerGB8:
    case PixelType_Gvsp_BayerBG8:
    case PixelType_Gvsp_BayerGB10:
    case PixelType_Gvsp_BayerGB10_Packed:
    case PixelType_Gvsp_BayerBG10:
    case PixelType_Gvsp_BayerBG10_Packed:
    case PixelType_Gvsp_BayerRG10:
    case PixelType_Gvsp_BayerRG10_Packed:
    case PixelType_Gvsp_BayerGR10:
    case PixelType_Gvsp_BayerGR10_Packed:
    case PixelType_Gvsp_BayerGB12:
    case PixelType_Gvsp_BayerGB12_Packed:
    case PixelType_Gvsp_BayerBG12:
    case PixelType_Gvsp_BayerBG12_Packed:
    case PixelType_Gvsp_BayerRG12:
    case PixelType_Gvsp_BayerRG12_Packed:
    case PixelType_Gvsp_BayerGR12:
    case PixelType_Gvsp_BayerGR12_Packed:
      return true;
    default:
      return false;
  }
}

bool PrintDeviceInfo(const MV_CC_DEVICE_INFO *info) {
  if (info == nullptr) return false;

  if (info->nTLayerType == MV_GIGE_DEVICE) {
    const unsigned int n_ip1 = ((info->SpecialInfo.stGigEInfo.nCurrentIp & 0xff000000) >> 24);
    const unsigned int n_ip2 = ((info->SpecialInfo.stGigEInfo.nCurrentIp & 0x00ff0000) >> 16);
    const unsigned int n_ip3 = ((info->SpecialInfo.stGigEInfo.nCurrentIp & 0x0000ff00) >> 8);
    const unsigned int n_ip4 = (info->SpecialInfo.stGigEInfo.nCurrentIp & 0x000000ff);
    LOG_INFO("Camera: " << info->SpecialInfo.stGigEInfo.chModelName
                        << " @ " << n_ip1 << "." << n_ip2 << "." << n_ip3 << "." << n_ip4);
  } else if (info->nTLayerType == MV_USB_DEVICE) {
    LOG_INFO("Camera: " << info->SpecialInfo.stUsb3VInfo.chModelName << " (USB)");
  } else {
    LOG_ERROR("Unsupported camera type");
    return false;
  }
  return true;
}

std::string GetDeviceIpString(const MV_CC_DEVICE_INFO* info) {
  if (!info || info->nTLayerType != MV_GIGE_DEVICE) return {};
  const unsigned int n_ip1 = ((info->SpecialInfo.stGigEInfo.nCurrentIp & 0xff000000) >> 24);
  const unsigned int n_ip2 = ((info->SpecialInfo.stGigEInfo.nCurrentIp & 0x00ff0000) >> 16);
  const unsigned int n_ip3 = ((info->SpecialInfo.stGigEInfo.nCurrentIp & 0x0000ff00) >> 8);
  const unsigned int n_ip4 = (info->SpecialInfo.stGigEInfo.nCurrentIp & 0x000000ff);
  return std::to_string(n_ip1) + "." + std::to_string(n_ip2) + "." +
         std::to_string(n_ip3) + "." + std::to_string(n_ip4);
}



MvCam::~MvCam() {
  Stop();
}

std::vector<std::string> MvCam::ScanCameraNames() {
  std::vector<std::string> names;
  MV_CC_DEVICE_INFO_LIST st_device_list{};
  memset(&st_device_list, 0, sizeof(MV_CC_DEVICE_INFO_LIST));

  int n_ret = MV_CC_EnumDevices(MV_GIGE_DEVICE | MV_USB_DEVICE, &st_device_list);
  if (MV_OK != n_ret) {
    LOG_ERROR("Enum devices failed [0x" << std::hex << n_ret << "]");
    return names;
  }

  if (st_device_list.nDeviceNum > 0) {
    std::vector<unsigned int> indices;
    BuildDeviceOrderByIp(st_device_list, &indices);
    for (size_t k = 0; k < indices.size(); ++k) {
      const unsigned int i = indices[k];
      MV_CC_DEVICE_INFO *p_device_info = st_device_list.pDeviceInfo[i];
      if (nullptr == p_device_info) continue;

      PrintDeviceInfo(p_device_info);

      void* temp_handle = nullptr;
      n_ret = MV_CC_CreateHandle(&temp_handle, p_device_info);
      if (MV_OK != n_ret) {
        names.push_back("cam_" + std::to_string(i + 1));
        continue;
      }

      n_ret = MV_CC_OpenDevice(temp_handle);
      if (MV_OK != n_ret) {
        MV_CC_DestroyHandle(temp_handle);
        names.push_back("cam_" + std::to_string(i + 1));
        continue;
      }

      MVCC_STRINGVALUE pst_value;
      memset(&pst_value, 0, sizeof(MVCC_STRINGVALUE));
      n_ret = MV_CC_GetDeviceUserID(temp_handle, &pst_value);

      std::string camera_name;
      if (n_ret == MV_OK && strlen(pst_value.chCurValue) > 0) {
        camera_name = std::string(pst_value.chCurValue);
      } else {
        camera_name = "cam_" + std::to_string(k + 1);
      }
      names.push_back(camera_name);

      MV_CC_CloseDevice(temp_handle);
      MV_CC_DestroyHandle(temp_handle);
    }
  }

  return names;
}

bool MvCam::Initialization() {
  MV_CC_DEVICE_INFO_LIST st_device_list{};
  memset(&st_device_list, 0, sizeof(MV_CC_DEVICE_INFO_LIST));

  int n_ret = MV_CC_EnumDevices(MV_GIGE_DEVICE | MV_USB_DEVICE, &st_device_list);
  if (MV_OK != n_ret || st_device_list.nDeviceNum == 0) {
    LOG_ERROR("No cameras found");
    return false;
  }

  std::vector<unsigned int> indices;
  if (!required_user_ids_.empty()) {
    if (!BuildDeviceOrderByUserId(st_device_list, required_user_ids_, &indices)) {
      return false;
    }
  } else {
    BuildDeviceOrderByIp(st_device_list, &indices);
  }

  if (expect_camera_count_ > 0 &&
      static_cast<int>(indices.size()) != expect_camera_count_) {
    LOG_ERROR("Camera count mismatch: expected " << expect_camera_count_ << ", have "
                                                 << indices.size() << " after filter");
    return false;
  }

  LOG_INFO("Initializing " << indices.size() << " cameras...");

  handles_.clear();
  rets_.clear();
  for (size_t k = 0; k < indices.size(); ++k) {
    handles_.push_back(nullptr);
    rets_.push_back(MV_OK);
  }

  {
    std::lock_guard<std::mutex> lock(names_mutex_);
    camera_names_.clear();
    camera_ips_.clear();
  }
  {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    frame_counters_.clear();
  }

  for (size_t k = 0; k < indices.size(); ++k) {
    const unsigned int dev_idx = indices[k];
    rets_[k] = MV_CC_CreateHandle(&handles_[k], st_device_list.pDeviceInfo[dev_idx]);
    if (MV_OK != rets_[k]) continue;

    rets_[k] = MV_CC_OpenDevice(handles_[k]);
    if (MV_OK != rets_[k]) continue;

    (void)MV_CC_SetEnumValueByString(handles_[k], "AcquisitionMode", "Continuous");

    MV_CC_DEVICE_INFO* pinfo = st_device_list.pDeviceInfo[dev_idx];
    if (pinfo != nullptr &&
        (pinfo->nTLayerType == MV_GIGE_DEVICE || pinfo->nTLayerType == 0x00000100)) {
      ConfigureGigeStreaming(handles_[k], gev_scpd_, ("idx" + std::to_string(k)).c_str());
    }

    const std::string cam_tag = "open[" + std::to_string(k) + "]";
    if (!ConfigureHardwareTriggerLine0(handles_[k], cam_tag.c_str())) {
      LOG_ERROR("Hardware trigger setup failed for camera index " << k);
      MV_CC_CloseDevice(handles_[k]);
      MV_CC_DestroyHandle(handles_[k]);
      handles_[k] = nullptr;
      rets_[k] = MV_E_SUPPORT;
      continue;
    }

    MVCC_STRINGVALUE pst_value;
    memset(&pst_value, 0, sizeof(MVCC_STRINGVALUE));
    n_ret = MV_CC_GetDeviceUserID(handles_[k], &pst_value);

    std::string camera_name = (n_ret == MV_OK && strlen(pst_value.chCurValue) > 0)
                                  ? TrimUserId(pst_value.chCurValue)
                                  : ("cam_" + std::to_string(k + 1));

    {
      std::lock_guard<std::mutex> lock(names_mutex_);
      camera_names_.push_back(camera_name);
      camera_ips_[camera_name] = GetDeviceIpString(pinfo);
    }
    {
      std::lock_guard<std::mutex> lock(stats_mutex_);
      frame_counters_[camera_name] = 0;
    }

    MV_CC_SetImageNodeNum(handles_[k], 1);

    if (MV_CC_SetEnumValueByString(handles_[k], "GainAuto", gain_auto_.c_str()) == MV_OK) {
      LOG_INFO(camera_name << ": GainAuto=" << gain_auto_);
    } else {
      LOG_ERROR(camera_name << ": GainAuto=" << gain_auto_ << " set failed");
    }

    if (gain_auto_ == "Off" && gain_db_ >= 0) {
      MVCC_FLOATVALUE gain_range;
      if (MV_CC_GetFloatValue(handles_[k], "Gain", &gain_range) == MV_OK) {
        float clamped = gain_db_;
        if (clamped < gain_range.fMin) clamped = gain_range.fMin;
        if (clamped > gain_range.fMax) clamped = gain_range.fMax;
        if (MV_CC_SetFloatValue(handles_[k], "Gain", clamped) == MV_OK) {
          LOG_INFO(camera_name << ": Gain=" << clamped << " dB");
        } else {
          LOG_ERROR(camera_name << ": Gain set failed");
        }
      } else {
        LOG_ERROR(camera_name << ": Gain range query failed");
      }
    }

    LOG_INFO(camera_name << " initialized");
  }

  for (size_t k = 0; k < handles_.size(); ++k) {
    if (handles_[k] == nullptr || rets_[k] != MV_OK) {
      LOG_ERROR("One or more cameras failed to open or configure; releasing handles");
      for (size_t j = 0; j < handles_.size(); ++j) {
        if (handles_[j] != nullptr) {
          MV_CC_CloseDevice(handles_[j]);
          MV_CC_DestroyHandle(handles_[j]);
          handles_[j] = nullptr;
        }
      }
      handles_.clear();
      rets_.clear();
      std::lock_guard<std::mutex> lk(names_mutex_);
      camera_names_.clear();
      camera_ips_.clear();
      return false;
    }
  }

  return true;
}

std::vector<std::string> MvCam::GetCameraNames() const {
  std::lock_guard<std::mutex> lock(names_mutex_);
  return camera_names_;
}

std::string MvCam::GetCameraIp(const std::string& cam_name) const {
  std::lock_guard<std::mutex> lock(names_mutex_);
  auto it = camera_ips_.find(cam_name);
  if (it == camera_ips_.end()) return {};
  return it->second;
}

void MvCam::Stop() {
  is_running_ = false;
  g_trigger_query.Stop();

  for (auto &cam_thread : cam_threads) {
    if (cam_thread.joinable()) {
      cam_thread.join();
    }
  }
  cam_threads.clear();

  for (size_t i = 0; i < handles_.size(); ++i) {
    if (handles_[i] != nullptr) {
      MV_CC_StopGrabbing(handles_[i]);
      MV_CC_CloseDevice(handles_[i]);
      MV_CC_DestroyHandle(handles_[i]);
      handles_[i] = nullptr;
    }
  }
}




void MvCam::Receive(void *handle, const std::string &name) {
  if (!handle) {
    LOG_ERROR(name << ": null handle");
    return;
  }

  MV_FRAME_OUT st_out_frame;
  infinite_sense::CamData cam_data;
  const unsigned int MAX_IMAGE_SIZE = 2048 * 1536 * 3 * 4;
  std::vector<unsigned char> convert_buffer(MAX_IMAGE_SIZE);
  unsigned long frame_counter = 0;

  
  MVCC_FLOATVALUE expose_time;
  uint64_t exposure_compensation_us = 2500;
  if (MV_CC_GetExposureTime(handle, &expose_time) == MV_OK) {
    exposure_compensation_us = static_cast<uint64_t>(expose_time.fCurValue / 2.0);
  }

  LOG_INFO(name << ": Starting (exposure comp: " << exposure_compensation_us << "us)");

  
  int n_ret = MV_CC_StartGrabbing(handle);
  if (MV_OK != n_ret) {
    LOG_ERROR(name << ": StartGrabbing failed [0x" << std::hex << n_ret << "]");
    return;
  }

  
  int cleared = 0;
  auto clear_start = std::chrono::steady_clock::now();
  while (std::chrono::duration_cast<std::chrono::milliseconds>(
             std::chrono::steady_clock::now() - clear_start).count() < 500) {
    memset(&st_out_frame, 0, sizeof(MV_FRAME_OUT));
    if (MV_CC_GetImageBuffer(handle, &st_out_frame, 10) == MV_OK) {
      MV_CC_FreeImageBuffer(handle, &st_out_frame);
      cleared++;
    } else {
      break;
    }
  }

  LOG_INFO(name << ": Cleared " << cleared << " frames, starting capture");

  
  
  
  while (is_running_) {
    try {
      memset(&st_out_frame, 0, sizeof(MV_FRAME_OUT));
      n_ret = MV_CC_GetImageBuffer(handle, &st_out_frame, 200);

      if (n_ret == MV_OK && st_out_frame.pBufAddr != nullptr) {
        if (!is_running_) {
          MV_CC_FreeImageBuffer(handle, &st_out_frame);
          break;
        }

        frame_counter++;

        uint64_t current_trigger = g_trigger_query.GetCurrentTrigger();

        uint64_t final_timestamp;
        if (current_trigger > 0) {
          final_timestamp = current_trigger + exposure_compensation_us;
        } else {
          final_timestamp = static_cast<uint64_t>(
              std::chrono::duration_cast<std::chrono::microseconds>(
                  std::chrono::steady_clock::now().time_since_epoch()).count());
        }
        cam_data.time_stamp_us = final_timestamp;

        
        if (frame_counter % 100 == 0) {
          LOG_INFO(name << ": Frame #" << frame_counter
                        << ", ts=" << final_timestamp);
        }

        
        bool image_processed = false;

        try {
          MvGvspPixelType pixel_type = st_out_frame.stFrameInfo.enPixelType;

          if (IsBayer(pixel_type)) {
            const unsigned int w = st_out_frame.stFrameInfo.nWidth;
            const unsigned int h = st_out_frame.stFrameInfo.nHeight;
            const unsigned int size = w * h * 3;

            if (convert_buffer.size() < size) {
              convert_buffer.resize(size);
            }

            MV_CC_PIXEL_CONVERT_PARAM st_convert_param;
            memset(&st_convert_param, 0, sizeof(MV_CC_PIXEL_CONVERT_PARAM));
            st_convert_param.nWidth = w;
            st_convert_param.nHeight = h;
            st_convert_param.pSrcData = st_out_frame.pBufAddr;
            st_convert_param.nSrcDataLen = st_out_frame.stFrameInfo.nFrameLen;
            st_convert_param.enSrcPixelType = pixel_type;
            st_convert_param.enDstPixelType = PixelType_Gvsp_BGR8_Packed;
            st_convert_param.pDstBuffer = convert_buffer.data();
            st_convert_param.nDstBufferSize = static_cast<unsigned int>(convert_buffer.size());

            n_ret = MV_CC_ConvertPixelType(handle, &st_convert_param);
            if (MV_OK == n_ret) {
              cam_data.name = name;
              cam_data.image = infinite_sense::GMat(h, w,
                                                    infinite_sense::GMatType<uint8_t, 3>::Type,
                                                    convert_buffer.data());
              image_processed = true;

              if (frame_counter == 1) {
                LOG_INFO(name << ": Bayer format, size=" << w << "x" << h);
              }
            }
          } else if (pixel_type == PixelType_Gvsp_BGR8_Packed ||
                     pixel_type == PixelType_Gvsp_RGB8_Packed) {
            cam_data.name = name;
            cam_data.image = infinite_sense::GMat(st_out_frame.stFrameInfo.nHeight,
                                                  st_out_frame.stFrameInfo.nWidth,
                                                  infinite_sense::GMatType<uint8_t, 3>::Type,
                                                  st_out_frame.pBufAddr);
            image_processed = true;

            if (frame_counter == 1) {
              LOG_INFO(name << ": BGR/RGB format, size="
                            << st_out_frame.stFrameInfo.nWidth << "x"
                            << st_out_frame.stFrameInfo.nHeight);
            }
          } else {
            if (frame_counter == 1) {
              LOG_ERROR(name << ": Unsupported pixel format 0x"
                             << std::hex << pixel_type << std::dec);
            }
          }
        } catch (const std::exception& e) {
          LOG_ERROR(name << ": Processing error: " << e.what());
        }

        
        if (image_processed && image_callback_) {
          try {
            image_callback_(name, cam_data);

            if (frame_counter == 1) {
              LOG_INFO(name << ": First frame delivered");
            }
          } catch (const std::exception& e) {
            LOG_ERROR(name << ": Callback error: " << e.what());
          }
        }

        {
          std::lock_guard<std::mutex> lock(stats_mutex_);
          frame_counters_[name] = frame_counter;
        }

        MV_CC_FreeImageBuffer(handle, &st_out_frame);
      } else {
        if (!is_running_) break;
        std::this_thread::yield();
      }
    } catch (const std::exception& e) {
      LOG_ERROR(name << ": Loop exception: " << e.what());
      if (!is_running_) break;
      std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
  }

  LOG_INFO(name << ": Stopped, processed " << frame_counter << " frames");
}

void MvCam::Start() {
  is_running_ = true;

  
  g_trigger_query.SetSynchronizer(synchronizer_);
  g_trigger_query.Start();

  std::vector<std::string> names;
  {
    std::lock_guard<std::mutex> lock(names_mutex_);
    names = camera_names_;
  }

  LOG_INFO("Starting " << handles_.size() << " cameras (realtime query mode)");

  for (size_t i = 0; i < handles_.size(); ++i) {
    void* handle = handles_[i];
    if (!handle) {
      LOG_ERROR("Camera " << i << " null handle");
      continue;
    }

    std::string name = (i < names.size()) ? names[i] : ("cam_" + std::to_string(i + 1));

    try {
      cam_threads.emplace_back([this, handle, name]() {
        this->Receive(handle, name);
      });
    } catch (const std::exception& e) {
      LOG_ERROR("Failed to start thread: " << e.what());
    }
  }

  LOG_INFO("All cameras started");
}
