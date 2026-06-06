/******************************************************************************
 * Four-camera synchronized capture with JPEG persistence.
 *
 * Usage:
 *   net_cam.exe --sync-ip 192.168.18.15 --sync-port 8888 \
 *               --output captures --exposure-us 30000
 *
 * Connects to the synchronization board via UDP, opens 4 Hikvision GigE
 * cameras with hardware trigger on Line0, and saves BGR images as JPEG.
 *
 * Directory layout:
 *   <output>/run_YYYYMMDD_HHMMSS/cam_name/frame_NNNNNN.jpg
 *
 * Press Ctrl+C to stop; statistics are printed on exit.
 ******************************************************************************/

#include "mv_cam.h"
#include "infinite_sense.h"
#include <opencv2/core.hpp>
#include <opencv2/imgcodecs.hpp>

#include <atomic>
#include <chrono>
#include <csignal>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace fs = std::filesystem;

static std::atomic<bool> g_running{true};

static void SignalHandler(int) { g_running = false; }

struct Args {
  std::string sync_ip   = "192.168.18.15";
  int         sync_port = 8888;
  std::string output    = "captures";
  int         exposure_us = 30000;
  int         jpeg_quality = 95;
  std::string gain_auto = "Continuous";
  float       gain      = -1.0f;  // <0 means not set (use gain_auto)
};

static bool ParseArgs(int argc, char* argv[], Args& args) {
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    auto next = [&]() -> const char* {
      return (i + 1 < argc) ? argv[++i] : nullptr;
    };
    if (arg == "--sync-ip") {
      const char* v = next();
      if (!v) { std::cerr << "--sync-ip requires a value\n"; return false; }
      args.sync_ip = v;
    } else if (arg == "--sync-port") {
      const char* v = next();
      if (!v) { std::cerr << "--sync-port requires a value\n"; return false; }
      args.sync_port = std::stoi(v);
    } else if (arg == "--output") {
      const char* v = next();
      if (!v) { std::cerr << "--output requires a value\n"; return false; }
      args.output = v;
    } else if (arg == "--exposure-us") {
      const char* v = next();
      if (!v) { std::cerr << "--exposure-us requires a value\n"; return false; }
      args.exposure_us = std::stoi(v);
    } else if (arg == "--jpeg-quality") {
      const char* v = next();
      if (!v) { std::cerr << "--jpeg-quality requires a value\n"; return false; }
      args.jpeg_quality = std::stoi(v);
    } else if (arg == "--gain-auto") {
      const char* v = next();
      if (!v) { std::cerr << "--gain-auto requires a value\n"; return false; }
      args.gain_auto = v;
      if (args.gain_auto != "Off" && args.gain_auto != "Once" && args.gain_auto != "Continuous") {
        std::cerr << "--gain-auto must be Off, Once, or Continuous\n";
        return false;
      }
    } else if (arg == "--gain") {
      const char* v = next();
      if (!v) { std::cerr << "--gain requires a value\n"; return false; }
      args.gain = std::stof(v);
    } else if (arg == "--help" || arg == "-h") {
      std::cout << "Usage: net_cam [options]\n"
                << "  --sync-ip IP        Sync board IP (default: 192.168.18.15)\n"
                << "  --sync-port PORT    Sync board port (default: 8888)\n"
                << "  --output DIR        Output directory (default: captures)\n"
                << "  --exposure-us US    Exposure time in microseconds (default: 30000)\n"
                << "  --jpeg-quality Q    JPEG quality 1-100 (default: 95)\n"
                << "  --gain-auto MODE    Auto gain: Off|Once|Continuous (default: Continuous)\n"
                << "  --gain VALUE        Fixed gain value (dB); implies --gain-auto Off\n";
      return false;
    } else {
      std::cerr << "Unknown argument: " << arg << "\n";
      return false;
    }
  }
  return true;
}

static std::string MakeRunDir(const std::string& base) {
  auto now = std::chrono::system_clock::now();
  std::time_t t = std::chrono::system_clock::to_time_t(now);
  std::tm tm_buf{};
#ifdef _WIN32
  localtime_s(&tm_buf, &t);
#else
  localtime_r(&t, &tm_buf);
#endif
  std::ostringstream oss;
  oss << base << "/run_"
      << std::put_time(&tm_buf, "%Y%m%d_%H%M%S");
  return oss.str();
}

struct PerCamState {
  std::string dir;
  unsigned long count = 0;
  uint64_t last_ts = 0;
};

int main(int argc, char* argv[]) {
  Args args;
  if (!ParseArgs(argc, argv, args)) return 1;

  std::signal(SIGINT, SignalHandler);
  std::signal(SIGTERM, SignalHandler);
#ifdef _WIN32
  std::signal(SIGBREAK, SignalHandler);
#endif

  int sdk_ret = MV_CC_Initialize();
  if (sdk_ret != MV_OK) {
    std::cerr << "[ERROR] MV_CC_Initialize failed: 0x"
              << std::hex << sdk_ret << std::dec << "\n";
    return 1;
  }

  std::string run_dir = MakeRunDir(args.output);
  fs::create_directories(run_dir);
  std::cout << "[INFO] Output directory: " << run_dir << "\n";

  infinite_sense::Synchronizer synchronizer;
  synchronizer.SetNetLink(args.sync_ip, static_cast<unsigned int>(args.sync_port));
  std::cout << "[INFO] Sync board: " << args.sync_ip << ":" << args.sync_port << "\n";

  auto mv_cam = std::make_shared<MvCam>();
  mv_cam->SetExpectCameraCount(4);
  if (args.gain >= 0) {
    mv_cam->SetGainAuto("Off");
    mv_cam->SetGain(args.gain);
  } else {
    mv_cam->SetGainAuto(args.gain_auto);
  }
  mv_cam->SetSynchronizer(&synchronizer);

  auto camera_names = mv_cam->ScanCameraNames();
  if (camera_names.size() < 4) {
    std::cerr << "[ERROR] Expected 4 cameras, found " << camera_names.size() << "\n";
    MV_CC_Finalize();
    return 1;
  }

  const std::vector<infinite_sense::TriggerDevice> trigger_slots = {
      infinite_sense::CAM_1, infinite_sense::CAM_2,
      infinite_sense::CAM_3, infinite_sense::CAM_4,
  };

  std::map<std::string, infinite_sense::TriggerDevice> cam_configs;
  for (size_t i = 0; i < camera_names.size() && i < trigger_slots.size(); ++i) {
    cam_configs[camera_names[i]] = trigger_slots[i];
  }
  mv_cam->SetParams(cam_configs);
  synchronizer.UseSensor(mv_cam);

  std::mutex state_mutex;
  std::map<std::string, PerCamState> cam_states;
  for (auto& name : camera_names) {
    auto& st = cam_states[name];
    st.dir = run_dir + "/" + name;
    fs::create_directories(st.dir);
  }

  std::vector<int> jpeg_params = {cv::IMWRITE_JPEG_QUALITY, args.jpeg_quality};

  std::ofstream meta_file(run_dir + "/meta.jsonl", std::ios::app);

  mv_cam->SetImageCallback(
      [&](const std::string& cam_name, const infinite_sense::CamData& cam_data) {
        if (!g_running) return;

        const int h = cam_data.image.rows;
        const int w = cam_data.image.cols;
        if (h <= 0 || w <= 0 || cam_data.image.data == nullptr) return;

        cv::Mat bgr(h, w, CV_8UC3, cam_data.image.data);

        unsigned long seq = 0;
        std::string dir;
        {
          std::lock_guard<std::mutex> lk(state_mutex);
          auto& st = cam_states[cam_name];
          st.count++;
          st.last_ts = cam_data.time_stamp_us;
          seq = st.count;
          dir = st.dir;
        }

        std::ostringstream fname;
        fname << dir << "/frame_" << std::setw(6) << std::setfill('0') << seq << ".jpg";
        cv::imwrite(fname.str(), bgr, jpeg_params);

        {
          std::lock_guard<std::mutex> lk(state_mutex);
          const std::string cam_ip = mv_cam->GetCameraIp(cam_name);
          meta_file << "{\"cam\":\"" << cam_name
                    << "\",\"ip\":\"" << cam_ip
                    << "\",\"frame\":" << seq
                    << ",\"timestamp_us\":" << cam_data.time_stamp_us
                    << "}\n";
          meta_file.flush();
        }

        if (seq == 1) {
          std::cout << "[INFO] " << cam_name << ": first frame saved ("
                    << w << "x" << h << ")\n";
        }
        if (seq % 100 == 0) {
          std::cout << "[INFO] " << cam_name << ": " << seq << " frames saved\n";
        }
      });

  std::cout << "[INFO] Starting synchronization and capture...\n";
  synchronizer.Start();

  while (g_running) {
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
  }

  std::cout << "\n[INFO] Stopping...\n";
  synchronizer.Stop();

  meta_file.close();

  std::cout << "\n========== Capture Summary ==========\n";
  {
    std::lock_guard<std::mutex> lk(state_mutex);
    unsigned long total = 0;
    for (auto& [name, st] : cam_states) {
      std::cout << "  " << name << ": " << st.count << " frames";
      if (st.last_ts > 0) {
        std::cout << "  (last ts: " << st.last_ts << " us)";
      }
      std::cout << "\n";
      total += st.count;
    }
    std::cout << "  Total: " << total << " frames\n";
  }
  std::cout << "  Output: " << run_dir << "\n";
  std::cout << "=====================================\n";

  MV_CC_Finalize();
  return 0;
}
