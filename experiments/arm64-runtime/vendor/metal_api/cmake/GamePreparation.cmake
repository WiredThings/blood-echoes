# SPDX-License-Identifier: GPL-2.0-or-later
# Compile-time source closure only. The consumers retain their existing private
# runtime input/directory admission; this parameter is never a game/data root.
function(bb_link_detached_module_compiler target)
    target_sources(${target} PRIVATE
        $<TARGET_OBJECTS:bb-gpu-gcn-compiler>
        $<TARGET_OBJECTS:bb-gpu-typed-wire>
        $<TARGET_OBJECTS:bb-gpu-module-support>)
    if(BB_BUILD_DETACHED_PSO_COMPILER)
        target_sources(${target} PRIVATE $<TARGET_OBJECTS:bb-gpu-preparation-support>)
    endif()
    target_link_libraries(${target} PRIVATE bb-game-preparation-headers
        fmt::fmt PkgConfig::XXHASH sirit
        "-framework Metal" "-framework Foundation" "-framework CoreFoundation")
    target_compile_definitions(${target} PRIVATE BB_MODULE_STATIC_COMPILER=1)
    target_link_options(${target} PRIVATE -Wl,-undefined,error)
endfunction()

function(bb_add_game_preparation_targets)
    if(NOT APPLE OR NOT (CMAKE_OSX_ARCHITECTURES STREQUAL "arm64" OR
       (NOT CMAKE_OSX_ARCHITECTURES AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(arm64|aarch64)$")))
        message(FATAL_ERROR "Game preparation helpers require a native arm64 macOS build")
    endif()
    if(NOT BB_DEV_FETCH_CAPTURE)
        message(FATAL_ERROR "Game preparation requires the same renderer's owned capture producer")
    endif()
    if(NOT IS_ABSOLUTE "${BB_GAME_PREPARATION_SOURCE_ROOT}" OR
       NOT IS_DIRECTORY "${BB_GAME_PREPARATION_SOURCE_ROOT}")
        message(FATAL_ERROR "Set BB_GAME_PREPARATION_SOURCE_ROOT to the ARM runtime source tree")
    endif()
    file(REAL_PATH "${BB_GAME_PREPARATION_SOURCE_ROOT}" bb_runtime_source)
    file(REAL_PATH "${CMAKE_CURRENT_SOURCE_DIR}" bb_renderer_source)
    file(REAL_PATH "${bb_runtime_source}/vendor/metal_api" bb_runtime_renderer)
    if(NOT bb_runtime_renderer STREQUAL bb_renderer_source)
        message(FATAL_ERROR "Preparation source root must contain this exact renderer source tree")
    endif()
    foreach(relative IN ITEMS
            src/game_pso_preparer.mm src/game_module_preparer.mm
            src/game_pso_host_services.cpp src/preparation_json.h
            src/preparation_runtime_paths.h src/bundled_runtime_admission.h src/gpu_runtime_state.h
            src/fetch_compile_producer.h src/runtime_exit_codes.h
            vendor/bb_runtime/src/runtime_read_arm.h
            vendor/bb_runtime/src/runtime_restart_protocol.h tests/metadata_layout.cpp)
        if(NOT EXISTS "${bb_runtime_source}/${relative}" OR
           IS_DIRECTORY "${bb_runtime_source}/${relative}")
            message(FATAL_ERROR "Incomplete game preparation source closure: ${relative}")
        endif()
    endforeach()

    # These are the same canonical renderer headers, not a copy or an overlay.
    # Keep the logging shim before upstream common/logging and derive dependency
    # headers from their current CMake targets, not Homebrew/prepared paths.
    add_library(bb-game-preparation-headers INTERFACE)
    target_include_directories(bb-game-preparation-headers INTERFACE
        "${bb_runtime_source}/src" "${bb_runtime_source}/vendor/bb_runtime/src"
        "${bb_renderer_source}" "${bb_renderer_source}/shim"
        "${bb_renderer_source}/shadps4" "${SHADER_INCLUDE}"
        "${bb_renderer_source}/third_party/gcn/include"
        "${bb_renderer_source}/third_party/half/include"
        "$<TARGET_PROPERTY:fmt::fmt,INTERFACE_INCLUDE_DIRECTORIES>"
        "$<TARGET_PROPERTY:sirit,INTERFACE_INCLUDE_DIRECTORIES>")
    target_compile_definitions(bb-game-preparation-headers INTERFACE
        BOOST_ASIO_STANDALONE BB_DEV_FETCH_CAPTURE=1
        "$<TARGET_PROPERTY:fmt::fmt,INTERFACE_COMPILE_DEFINITIONS>")
    target_compile_features(bb-game-preparation-headers INTERFACE cxx_std_23)
    target_compile_options(bb-game-preparation-headers INTERFACE
        -include "${bb_renderer_source}/shim/bbport_platform.h"
        -fno-omit-frame-pointer)
    # Header-only usage requirements. In particular this interface must not
    # introduce a renderer/third-party DSO into the metadata emitter.
    target_link_libraries(bb-game-preparation-headers INTERFACE
        Vulkan::Headers Boost::headers magic_enum::magic_enum tsl::robin_map
        GPUOpen::VulkanMemoryAllocator)

    # The production host-only service implementation explicitly fences guest
    # operations. No runtime, fake VM success, alternate compiler or override TU.
    add_library(game-preparation-host-services OBJECT
        "${bb_runtime_source}/src/game_pso_host_services.cpp")
    target_link_libraries(game-preparation-host-services PRIVATE bb-game-preparation-headers)
    target_compile_options(game-preparation-host-services PRIVATE -UNDEBUG)
    option(BB_BUILD_DETACHED_PSO_COMPILER "Build the production PSO worker without the renderer DSO" OFF)
    set(pso_main "${bb_runtime_source}/src/game_pso_preparer.mm")
    if(BB_BUILD_DETACHED_PSO_COMPILER)
        if(CMAKE_VERSION VERSION_LESS 3.27)
            message(FATAL_ERROR "The detached PSO worker requires CMake 3.27 or later")
        endif()
        # Keep the original renderer's public compile usage without inheriting its link.
        add_library(game-pso-preparer-main OBJECT "${pso_main}")
        set_target_properties(game-pso-preparer-main PROPERTIES POSITION_INDEPENDENT_CODE OFF)
        target_compile_options(game-pso-preparer-main PRIVATE -fPIE -UNDEBUG -fobjc-arc)
        target_link_libraries(game-pso-preparer-main PRIVATE bb-game-preparation-headers
            "$<COMPILE_ONLY:bbgpu>")
        set(pso_main $<TARGET_OBJECTS:game-pso-preparer-main>)
    endif()
    foreach(name IN ITEMS game-pso-preparer game-module-preparer)
        if(name STREQUAL "game-pso-preparer")
            set(main "${pso_main}")
        else()
            set(main "${bb_runtime_source}/src/game_module_preparer.mm")
        endif()
        add_executable(${name} "${main}" $<TARGET_OBJECTS:game-preparation-host-services>)
        target_compile_options(${name} PRIVATE -UNDEBUG -fobjc-arc)
        if(name STREQUAL "game-pso-preparer" AND BB_BUILD_DETACHED_PSO_COMPILER)
            set_target_properties(${name} PROPERTIES LINKER_LANGUAGE OBJCXX)
        elseif(name STREQUAL "game-module-preparer" AND BB_BUILD_DETACHED_MODULE_COMPILER)
            bb_link_detached_module_compiler(${name})
        else()
            target_link_libraries(${name} PRIVATE bb-game-preparation-headers bbgpu
                "-framework Metal" "-framework Foundation")
            # libbbgpu's runtime imports resolve to the fenced host services.
            target_link_options(${name} PRIVATE -Wl,-export_dynamic)
            set_target_properties(${name} PROPERTIES BUILD_RPATH "$<TARGET_FILE_DIR:bbgpu>")
        endif()
    endforeach()
    target_compile_definitions(game-module-preparer PRIVATE BB_WITH_OWNED_COMPANION_CONSUMER=1)

    # Partition the real renderer objects reached by the module worker's
    # non-system imports. Keep their compiler flags and their renderer linkage.
    # Capture and code-admission support retain their current full semantics.
    set(admission_source "${bb_renderer_source}/../../src/bundled_runtime_admission.mm")
    set(module_capture
        "${BB_FETCH_CAPTURE_SRC}/fetch_companion_store.cpp"
        "${BB_FETCH_CAPTURE_SRC}/fetch_compile_canonical.cpp"
        "${BB_FETCH_CAPTURE_SRC}/fetch_compile_observer.cpp"
        "${BB_FETCH_CAPTURE_SRC}/fetch_compile_producer.cpp"
        "${BB_FETCH_CAPTURE_SRC}/fetch_register_store.cpp")
    set(preparation_support
        shadps4/common/io_file.cpp
        shadps4/common/number_utils.cpp
        shadps4/common/path_util.cpp
        "${bb_renderer_source}/shadps4/video_core/amdgpu/pixel_format.cpp"
        "${bb_renderer_source}/shadps4/video_core/renderer_vulkan/liverpool_to_vk.cpp"
        "${bb_renderer_source}/shim/common/assert.cpp"
        shim/common/logging/log.cpp)
    # Keep the original object ownership and order for every default build.
    set(module_support "${admission_source}" ${module_capture} ${preparation_support})
    if(BB_BUILD_DETACHED_PSO_COMPILER)
        set(preparation_support "${admission_source}" ${preparation_support})
        set(module_support ${module_capture})
        set(core "${bb_renderer_source}/shadps4/video_core")
        set(metal "${core}/renderer_metal")
        # Exact renderer factory closure of the normal PSO worker. The new
        # display-format leaf supplies the original value without Presenter.
        set(pso_factories
            shadps4/common/thread.cpp
            "${core}/cache_storage.cpp"
            "${core}/frame_capture.cpp"
            "${metal}/mtl_device.mm"
            "${metal}/mtl_geometry_passthrough.mm"
            "${metal}/mtl_presentation_format.mm"
            "${metal}/mtl_pso_cache.mm"
            "${metal}/mtl_render_list.mm"
            "${metal}/mtl_runtime_kernels.mm"
            "${metal}/mtl_scheduler.mm"
            "${metal}/mtl_shader.mm"
            shadps4/video_core/renderer_metal/mtl_spirv_geometry.cpp
            shadps4/video_core/renderer_metal/mtl_spirv_pervertex.cpp
            shadps4/video_core/renderer_metal/mtl_spirv_rectlist.cpp
            "${metal}/mtl_tessellation.mm"
            "${metal}/vk_to_mtl.mm"
            "${core}/renderer_vulkan/vk_pipeline_blend.cpp")
    else()
        unset(preparation_support)
    endif()
    get_target_property(renderer_sources bbgpu SOURCES)
    foreach(source IN LISTS module_support preparation_support pso_factories)
        list(FIND renderer_sources "${source}" source_index)
        if(source_index EQUAL -1)
            message(FATAL_ERROR "Preparation object is missing from the normal renderer: ${source}")
        endif()
        if(BB_BUILD_DETACHED_PSO_COMPILER)
            list(REMOVE_AT renderer_sources ${source_index})
            if(source IN_LIST renderer_sources)
                message(FATAL_ERROR "Preparation source has multiple owners in the normal renderer: ${source}")
            endif()
        endif()
    endforeach()
    if(NOT BB_BUILD_DETACHED_PSO_COMPILER)
        list(REMOVE_ITEM renderer_sources ${module_support})
    endif()
    set_property(TARGET bbgpu PROPERTY SOURCES "${renderer_sources}")
    bb_renderer_object_target(bb-gpu-module-support ${module_support})
    if(BB_BUILD_DETACHED_PSO_COMPILER)
        bb_renderer_object_target(bb-gpu-preparation-support ${preparation_support})
        bb_renderer_object_target(bb-gpu-pso-factories ${pso_factories})
        # These sources used to compile directly on the shared renderer.
        target_compile_definitions(bb-gpu-pso-factories PRIVATE bbgpu_EXPORTS)
        add_dependencies(bb-gpu-pso-factories host_shaders host_shaders_msl)

        target_sources(game-pso-preparer PRIVATE
            $<TARGET_OBJECTS:bb-gpu-preparation-support>
            $<TARGET_OBJECTS:bb-gpu-pso-inputs>
            $<TARGET_OBJECTS:bb-gpu-pso-factories>
            $<TARGET_OBJECTS:bb-gpu-typed-wire>)
        target_link_libraries(game-pso-preparer PRIVATE
            fmt::fmt miniz::miniz PkgConfig::XXHASH sirit
            "-framework Metal" "-framework Foundation" "-framework CoreFoundation" "-framework QuartzCore"
            "${SPIRV_CROSS_MSL_LIBRARY}" "${SPIRV_CROSS_GLSL_LIBRARY}" "${SPIRV_CROSS_CORE_LIBRARY}")
        target_link_options(game-pso-preparer PRIVATE -Wl,-undefined,error -Wl,-export_dynamic)
    endif()

    # Opt-in development check of the same static object closure. This target
    # reports diagnostic capability and is never an admitted production role.
    add_executable(game-module-link-closure EXCLUDE_FROM_ALL
        "${bb_runtime_source}/src/game_module_preparer.mm"
        $<TARGET_OBJECTS:game-preparation-host-services>)
    bb_link_detached_module_compiler(game-module-link-closure)
    target_compile_definitions(game-module-link-closure PRIVATE
        BB_WITH_OWNED_COMPANION_CONSUMER=1 BB_MODULE_DIAGNOSTIC=1)
    target_compile_options(game-module-link-closure PRIVATE -UNDEBUG -fobjc-arc)

    # Explicit diagnostic only: rejected bytes never become a ready module.
    # Keep the default production graph and packaged target list unchanged.
    option(BB_BUILD_MODULE_DIAGNOSTIC "Build the rejected module byte diagnostic" OFF)
    if(BB_BUILD_MODULE_DIAGNOSTIC)
        add_executable(game-module-diagnostic EXCLUDE_FROM_ALL
            "${bb_runtime_source}/src/game_module_preparer.mm"
            $<TARGET_OBJECTS:game-preparation-host-services>)
        target_link_libraries(game-module-diagnostic PRIVATE bb-game-preparation-headers bbgpu
            "-framework Metal" "-framework Foundation")
        target_compile_definitions(game-module-diagnostic PRIVATE
            BB_WITH_OWNED_COMPANION_CONSUMER=1 BB_MODULE_DIAGNOSTIC=1)
        target_compile_options(game-module-diagnostic PRIVATE -UNDEBUG -fobjc-arc)
        target_link_options(game-module-diagnostic PRIVATE -Wl,-export_dynamic)
        set_target_properties(game-module-diagnostic PROPERTIES BUILD_RPATH "$<TARGET_FILE_DIR:bbgpu>")
    endif()

    # Standalone development test, never included in the packaged components.
    # Builds through the same normal CMake graph rather than replayed commands.
    add_executable(shader-owned-snapshot-test
        "${bb_runtime_source}/tests/metal/test_shader_owned_snapshot.mm")
    target_link_libraries(shader-owned-snapshot-test PRIVATE bb-game-preparation-headers bbgpu
        "-framework Metal" "-framework Foundation")
    target_compile_options(shader-owned-snapshot-test PRIVATE -UNDEBUG -fobjc-arc)
    target_link_options(shader-owned-snapshot-test PRIVATE -Wl,-export_dynamic)
    set_target_properties(shader-owned-snapshot-test PROPERTIES BUILD_RPATH "$<TARGET_FILE_DIR:bbgpu>")

    # Same parser domain as build_metadata_layout.py: every current u32/u64/bool
    # Profile member, preserving declaration order. Reconfigure if it changes.
    set(profile "${bb_renderer_source}/shadps4/shader_recompiler/profile.h")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${profile}")
    file(STRINGS "${profile}" fields REGEX
        "^[ \t]*(u32|u64|bool)[ \t]+[A-Za-z_][A-Za-z_0-9]*[ \t]*(\\{[^{}]*\\})?;")
    set(names "")
    set(contents "")
    foreach(field IN LISTS fields)
        string(REGEX MATCH "^[ \t]*(u32|u64|bool)[ \t]+([A-Za-z_][A-Za-z_0-9]*)" match "${field}")
        set(name "${CMAKE_MATCH_2}")
        if(NOT name OR name IN_LIST names)
            message(FATAL_ERROR "Invalid/duplicate canonical Profile member")
        endif()
        list(APPEND names "${name}")
        string(APPEND contents "PROFILE_FIELD(${name})\n")
    endforeach()
    list(LENGTH names field_count)
    if(field_count LESS 41)
        message(FATAL_ERROR "Incomplete canonical Profile member declarations")
    endif()
    set(layout_include "${CMAKE_CURRENT_BINARY_DIR}/game-preparation")
    file(GENERATE OUTPUT "${layout_include}/profile_fields.inc" CONTENT "${contents}")
    add_executable(metadata-layout "${bb_runtime_source}/tests/metadata_layout.cpp")
    target_link_libraries(metadata-layout PRIVATE bb-game-preparation-headers)
    target_include_directories(metadata-layout PRIVATE "${layout_include}")
    target_compile_definitions(metadata-layout PRIVATE NDEBUG)
    target_compile_options(metadata-layout PRIVATE -Wno-invalid-offsetof)
    # Deliberately no bbgpu or host-services link here: this only emits ABI
    # metadata and synthetic writer fixtures; it must not load a renderer.
endfunction()
