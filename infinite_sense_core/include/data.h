#pragma once
#include "infinite_sense.h"
#include <string>

namespace infinite_sense {

inline uint64_t JsonToUint64(const nlohmann::json &v) {
  if (v.is_number()) return v.get<uint64_t>();
  if (v.is_string()) return std::stoull(v.get<std::string>());
  return 0;
}

inline void ProcessTriggerData(const nlohmann::json &data) {
  if (data["f"] != "t") {
    return;
  }
  const uint64_t time_stamp = JsonToUint64(data["t"]);
  uint16_t status = 0;
  if (data.contains("s")) {
    if (data["s"].is_number()) status = data["s"].get<uint16_t>();
    else if (data["s"].is_string()) status = static_cast<uint16_t>(std::stoul(data["s"].get<std::string>()));
  }
  SET_LAST_TRIGGER_STATUS(time_stamp, status);
};

inline void ProcessIMUData(const nlohmann::json &data) {
  if (data["f"] != "imu") {
    return;
  }
  ImuData imu{};
  imu.time_stamp_us = JsonToUint64(data["t"]);
  imu.a[0] = data["d"][0];
  imu.a[1] = data["d"][1];
  imu.a[2] = data["d"][2];
  imu.g[0] = data["d"][3];
  imu.g[1] = data["d"][4];
  imu.g[2] = data["d"][5];
  imu.temperature = data["d"][6];
  if (data.contains("q")) {
    imu.q[0] = data["q"][0];
    imu.q[1] = data["q"][1];
    imu.q[2] = data["q"][2];
    imu.q[3] = data["q"][3];
  }
  Messenger::GetInstance().PubStruct("imu_1", &imu, sizeof(imu));
};

inline void ProcessGPSData(const nlohmann::json &data) {
  if (data["f"] == "GNGGA"||data["f"] == "GNRMC") {
    GPSData gps{};
    gps.data = data["d"];
    gps.trigger_time_us = JsonToUint64(data["pps"]);
    gps.time_stamp_us = JsonToUint64(data["t"]);
    Messenger::GetInstance().PubStruct("gps", &gps, sizeof(gps));
  }
};

inline void ProcessLOGData(const nlohmann::json &data) {
  if (data["f"] != "log") {
    return;
  }
  int level = INFO;
  try {
    if (const auto it = data.find("l"); it != data.end() && it->is_number_integer()) {
      const int v = it->get<int>();
      if (v >= 0 && v <= 3) {
        static constexpr int k_glog_to_message_logger[] = {INFO, WARNING, ERROR, FATAL};
        level = k_glog_to_message_logger[v];
      } else if (v >= FATAL && v <= INFO) {
        level = v;
      }
    }
  } catch (...) {
    level = INFO;
  }
  std::string msg;
  try {
    if (const auto it = data.find("msg"); it != data.end() && it->is_string()) {
      msg = it->get<std::string>();
    }
  } catch (...) {
  }
  LOG(level) << msg;
}

}  // namespace infinite_sense