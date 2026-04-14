cmake_minimum_required(VERSION 3.16)

project(infinite_sense_core VERSION 0.1.0)
set(CMAKE_MODULE_PATH ${CMAKE_CURRENT_SOURCE_DIR}/cmake CACHE INTERNAL "" FORCE)

find_package(ZeroMQ REQUIRED)

# Locate cppzmq header (zmq.hpp). If not installed, fetch from GitHub.
find_path(CPPZMQ_INCLUDE_DIR NAMES zmq.hpp
    HINTS ${ZeroMQ_INCLUDE_DIRS} ${ZeroMQ_INCLUDE_DIR}
    PATHS ${CMAKE_PREFIX_PATH}
    PATH_SUFFIXES include ../include)
if (NOT CPPZMQ_INCLUDE_DIR)
  include(FetchContent)
  FetchContent_Declare(
      cppzmq
      GIT_REPOSITORY https://github.com/zeromq/cppzmq.git
      GIT_TAG v4.10.0
      GIT_SHALLOW TRUE
  )
  FetchContent_GetProperties(cppzmq)
  if (NOT cppzmq_POPULATED)
    FetchContent_Populate(cppzmq)
    set(CPPZMQ_INCLUDE_DIR "${cppzmq_SOURCE_DIR}")
  endif ()
endif ()

# Detect cppzmq new API (set/get with sockopt)
include(CheckCXXSourceCompiles)
set(CMAKE_REQUIRED_INCLUDES ${ZeroMQ_INCLUDE_DIRS} ${CPPZMQ_INCLUDE_DIR})
set(CMAKE_REQUIRED_LIBRARIES ${ZeroMQ_LIBRARIES})
check_cxx_source_compiles("
  #include <zmq.hpp>
  int main() {
    zmq::context_t ctx;
    zmq::socket_t s(ctx, ZMQ_SUB);
    s.set(zmq::sockopt::subscribe, \"\");
    return 0;
  }
" ZMQ_HAS_NEW_API)
if(ZMQ_HAS_NEW_API)
  add_compile_definitions(USE_NEW_ZMQ_API=1)
else()
  add_compile_definitions(USE_NEW_ZMQ_API=0)
endif()
message(STATUS "ZeroMQ found (new API: ${ZMQ_HAS_NEW_API})")

set(PROJECT_INSTALL_DIR ${PROJECT_NAME})

if (CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  add_compile_options(-fPIC)
  add_compile_options($<$<CONFIG:Release>:-O3>)
endif ()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_subdirectory(third_party/serial)
add_subdirectory(third_party/udp)
add_library(${PROJECT_NAME} SHARED
  src/infinite_sense.cpp
  src/trigger.cpp
  src/usb.cpp
  src/image.cpp
  src/net.cpp
  src/messenger.cpp
  src/ptp.cpp
  src/sensor.cpp
)
if (WIN32)
  target_compile_definitions(${PROJECT_NAME} PRIVATE NOMINMAX)
  set_target_properties(${PROJECT_NAME} PROPERTIES WINDOWS_EXPORT_ALL_SYMBOLS ON)
endif ()
if (CMAKE_INSTALL_RPATH)
  target_link_directories(${PROJECT_NAME} PUBLIC ${CMAKE_INSTALL_RPATH})
endif ()

target_link_libraries(${PROJECT_NAME} PUBLIC
    ${ZeroMQ_LIBRARIES}
    serial
    udp
)

target_include_directories(${PROJECT_NAME} PUBLIC
    include
    ${CPPZMQ_INCLUDE_DIR}
)
if (ZeroMQ_INCLUDE_DIRS)
  target_include_directories(${PROJECT_NAME} PUBLIC ${ZeroMQ_INCLUDE_DIRS})
endif ()
if (UNIX AND NOT APPLE)
  set_target_properties(${PROJECT_NAME} PROPERTIES
      INSTALL_RPATH "$ORIGIN"
      BUILD_RPATH "$ORIGIN"
  )
endif ()
