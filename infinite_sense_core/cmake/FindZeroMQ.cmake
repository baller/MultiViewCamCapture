# vcpkg / libzmq CMake config (Windows-friendly)
find_package(libzmq CONFIG QUIET)
if (TARGET libzmq::libzmq)
    set(ZeroMQ_FOUND TRUE)
    set(ZeroMQ_LIBRARIES libzmq::libzmq)
    get_target_property(ZeroMQ_INCLUDE_DIRS libzmq::libzmq INTERFACE_INCLUDE_DIRECTORIES)
    if (NOT ZeroMQ_INCLUDE_DIRS)
        set(ZeroMQ_INCLUDE_DIRS "")
    endif ()
    include(FindPackageHandleStandardArgs)
    find_package_handle_standard_args(ZeroMQ DEFAULT_MSG ZeroMQ_LIBRARIES)
    return ()
endif ()

set(PKG_CONFIG_USE_CMAKE_PREFIX_PATH ON)
find_package(PkgConfig)
if (PkgConfig_FOUND)
    pkg_check_modules(PC_LIBZMQ QUIET libzmq)
endif ()

set(ZeroMQ_VERSION ${PC_LIBZMQ_VERSION})

find_path(ZeroMQ_INCLUDE_DIR zmq.h
        PATHS ${ZeroMQ_DIR}/include
        ${ZeroMQ_ROOT}/include
        ${PC_LIBZMQ_INCLUDE_DIRS})

find_library(ZeroMQ_LIBRARY
        NAMES zmq libzmq libzmq-v143-mt-4_3_5 libzmq-v142-mt-4_3_5 libzmq-v141-mt-4_3_5
        PATHS ${ZeroMQ_DIR}/lib
        ${ZeroMQ_DIR}/lib/Release
        ${ZeroMQ_DIR}/lib/Debug
        ${ZeroMQ_ROOT}/lib
        ${PC_LIBZMQ_LIBDIR}
        ${PC_LIBZMQ_LIBRARY_DIRS})

if (ZeroMQ_LIBRARY AND ZeroMQ_INCLUDE_DIR)
    set(ZeroMQ_FOUND ON)
endif ()

set(ZeroMQ_LIBRARIES ${ZeroMQ_LIBRARY})
set(ZeroMQ_INCLUDE_DIRS ${ZeroMQ_INCLUDE_DIR})

include(FindPackageHandleStandardArgs)
find_package_handle_standard_args(ZeroMQ DEFAULT_MSG ZeroMQ_LIBRARIES ZeroMQ_INCLUDE_DIRS)
