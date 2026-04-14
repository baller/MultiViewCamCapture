cmake_minimum_required(VERSION 3.16)

project(net_cam VERSION 1.0)
message(STATUS "System Processor: ${CMAKE_SYSTEM_PROCESSOR}")

# ---- Platform-specific MVS SDK library location ----
if (WIN32)
    # Windows: use system-installed MVS SDK or user-provided path
    if (DEFINED MVCAM_SDK_PATH)
        set(MVCAM_LIB_DIR "${MVCAM_SDK_PATH}")
    elseif (DEFINED ENV{MVCAM_SDK_PATH})
        set(MVCAM_LIB_DIR "$ENV{MVCAM_SDK_PATH}")
    else ()
        # Default MVS install paths on Windows
        set(_MVS_CANDIDATES
            "C:/Program Files (x86)/Common Files/MVS/Runtime/Win64_x64"
            "C:/Program Files/Common Files/MVS/Runtime/Win64_x64"
            "C:/Program Files (x86)/MVS/Development/Libraries/win64"
        )
        foreach(_dir ${_MVS_CANDIDATES})
            if (EXISTS "${_dir}/MvCameraControl.lib")
                set(MVCAM_LIB_DIR "${_dir}")
                break()
            endif ()
        endforeach()
    endif ()
    if (NOT MVCAM_LIB_DIR)
        message(FATAL_ERROR
            "MVS SDK not found. Set -DMVCAM_SDK_PATH=<path> to the directory containing MvCameraControl.lib")
    endif ()
elseif (CMAKE_SYSTEM_PROCESSOR MATCHES "arm" OR CMAKE_SYSTEM_PROCESSOR MATCHES "aarch64")
    set(MVCAM_LIB_DIR ${CMAKE_CURRENT_SOURCE_DIR}/mvcam/lib/aarch64)
elseif (CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64" OR CMAKE_SYSTEM_PROCESSOR MATCHES "amd64" OR CMAKE_SYSTEM_PROCESSOR MATCHES "AMD64")
    set(MVCAM_LIB_DIR ${CMAKE_CURRENT_SOURCE_DIR}/mvcam/lib/x86/64)
else ()
    message(WARNING "Unknown architecture: ${CMAKE_SYSTEM_PROCESSOR}")
endif ()
message(STATUS "MVCAM_LIB_DIR: ${MVCAM_LIB_DIR}")

find_package(Threads REQUIRED)
find_package(OpenCV REQUIRED COMPONENTS core imgcodecs)
message(STATUS "OpenCV version: ${OpenCV_VERSION}")
message(STATUS "OpenCV include: ${OpenCV_INCLUDE_DIRS}")

# ---- Main target: four-camera capture ----
add_executable(${PROJECT_NAME}
    main.cpp
    mv_cam.cpp
    mv_cam.h
)

target_include_directories(${PROJECT_NAME} PRIVATE
    mvcam/include
    ${OpenCV_INCLUDE_DIRS}
)

target_link_directories(${PROJECT_NAME} PRIVATE ${MVCAM_LIB_DIR})

target_link_libraries(${PROJECT_NAME} PRIVATE
    infinite_sense_core
    MvCameraControl
    Threads::Threads
    ${OpenCV_LIBRARIES}
)

if (NOT WIN32)
    set_target_properties(${PROJECT_NAME} PROPERTIES INSTALL_RPATH "$ORIGIN")
endif ()

# ---- Optional: ROS2 node ----
find_package(rclcpp QUIET)
if (NOT rclcpp_FOUND)
    message(STATUS "rclcpp not found. ROS2 demo will not be built")
else ()
    message(STATUS "rclcpp found. ROS2 demo will be built")
    find_package(ament_cmake REQUIRED)
    find_package(std_msgs REQUIRED)
    find_package(sensor_msgs REQUIRED)
    find_package(image_transport REQUIRED)
    find_package(cv_bridge REQUIRED)
    add_executable(${PROJECT_NAME}_ros2
        main_ros2.cpp
        mv_cam.cpp
        mv_cam.h
    )
    target_link_directories(${PROJECT_NAME}_ros2 PRIVATE ${MVCAM_LIB_DIR})
    target_include_directories(${PROJECT_NAME}_ros2 PUBLIC mvcam/include ${OpenCV_INCLUDE_DIRS})
    target_link_libraries(${PROJECT_NAME}_ros2
        infinite_sense_core
        ${OpenCV_LIBRARIES}
        MvCameraControl
    )
    set(CMAKE_BUILD_WITH_INSTALL_RPATH TRUE)
    set(CMAKE_INSTALL_RPATH ${MVS_LIBRARIES})
    ament_target_dependencies(${PROJECT_NAME}_ros2
        rclcpp
        std_msgs
        sensor_msgs
        image_transport
        OpenCV
        cv_bridge
    )
    install(TARGETS ${PROJECT_NAME}_ros2
        DESTINATION lib/${PROJECT_NAME}
    )
    install(TARGETS infinite_sense_core
        DESTINATION lib/${PROJECT_NAME}
    )
    ament_package()
endif ()

# ---- Optional: ROS1 node ----
find_package(catkin QUIET)
if (NOT catkin_FOUND)
    message(STATUS "catkin not found, ROS1 demo will not be built")
else ()
    message(STATUS "catkin found. ROS1 demo will be built")
    find_package(catkin REQUIRED COMPONENTS
        roscpp
        sensor_msgs
        cv_bridge
        image_transport
        geometry_msgs
    )
    file(GLOB_RECURSE SOURCE_FILES
        main_ros.cpp
        mv_cam.cpp
        mv_cam.h
    )
    add_executable(${PROJECT_NAME}_ros ${SOURCE_FILES})
    target_link_directories(${PROJECT_NAME}_ros PRIVATE ${MVCAM_LIB_DIR})
    target_link_libraries(${PROJECT_NAME}_ros
        infinite_sense_core
        MvCameraControl
        Threads::Threads
        ${catkin_LIBRARIES}
    )
    target_include_directories(${PROJECT_NAME}_ros PRIVATE
        ${catkin_INCLUDE_DIRS} mvcam/include
    )
    target_compile_definitions(${PROJECT_NAME}_ros PUBLIC -DROS_PLATFORM)
endif ()
