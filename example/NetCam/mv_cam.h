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

#pragma once
#include "MvCameraControl.h"
#include "infinite_sense.h"  
#include <vector>
#include <string>
#include <mutex>
#include <map>
#include <thread>
#include <functional>
#include <atomic>


class MvCam final : public infinite_sense::Sensor {  
 public:
  using ImageCallback = std::function<void(const std::string&, const infinite_sense::CamData&)>;

  ~MvCam() override;

  bool Initialization() override;
  void Stop() override;
  void Start() override;

  
  std::vector<std::string> ScanCameraNames();

  
  std::vector<std::string> GetCameraNames() const;
  std::string GetCameraIp(const std::string& cam_name) const;

  
  void SetImageCallback(ImageCallback callback) {
    image_callback_ = callback;
  }

  
  void SetParams(const std::map<std::string, infinite_sense::TriggerDevice>& params) {
    params_ = params;
  }

  
  void SetSynchronizer(infinite_sense::Synchronizer* sync) {
    synchronizer_ = sync;
  }

  /// If > 0, Initialization() fails unless exactly this many cameras are enumerated (after optional UserID filter).
  void SetExpectCameraCount(int n) { expect_camera_count_ = n; }

  /// Auto gain mode: "Off", "Once", or "Continuous".
  void SetGainAuto(const std::string& mode) { gain_auto_ = mode; }

  /// Fixed gain value in dB. Only applied when gain_auto_ == "Off" and value >= 0.
  void SetGain(float db) { gain_db_ = db; }

  /// Inter-packet delay for GigE (GenICam ticks, ~8 ns each). Default 8000; raise when four cameras share one link.
  void SetGevScpd(unsigned int ticks) { gev_scpd_ = ticks; }

  /// If non-empty, open only these devices in list order (match Device UserID). Probes each candidate briefly.
  void SetRequiredCameraUserIds(std::vector<std::string> ids) {
    required_user_ids_ = std::move(ids);
  }

  std::map<std::string, unsigned long> frame_counters_;
  mutable std::mutex stats_mutex_;

 private:
  
  void Receive(void* handle, const std::string& name) override;

  std::vector<int> rets_;
  std::vector<void*> handles_;
  std::vector<std::thread> cam_threads;

  
  mutable std::vector<std::string> camera_names_;
  mutable std::map<std::string, std::string> camera_ips_;
  mutable std::mutex names_mutex_;

  
  ImageCallback image_callback_;

  
  std::map<std::string, infinite_sense::TriggerDevice> params_;

  
  infinite_sense::Synchronizer* synchronizer_ = nullptr;

  std::atomic<bool> is_running_{false};

  int expect_camera_count_{0};
  unsigned int gev_scpd_{8000};
  std::string gain_auto_{"Continuous"};
  float gain_db_{-1.0f};
  std::vector<std::string> required_user_ids_;
};
