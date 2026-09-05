cmake_minimum_required (VERSION 3.28)

# Versioning: derive from git describe when available, fall back to 0.0.0.
include (cmake/Version.cmake)
grimvault_detect_version (GRIMVAULT_VERSION GRIMVAULT_DISPLAY_VERSION)

project (grimvault
   VERSION     ${GRIMVAULT_VERSION}
   LANGUAGES   CXX
   DESCRIPTION "GrimVault native client"
)

if (NOT WIN32)
   message (FATAL_ERROR "GrimVault is Windows-only. Configure with the windows-msvc preset.")
endif ()

set (CMAKE_CXX_STANDARD          23)
set (CMAKE_CXX_STANDARD_REQUIRED ON)
set (CMAKE_CXX_EXTENSIONS         OFF)

list (APPEND CMAKE_MODULE_PATH "${CMAKE_SOURCE_DIR}/cmake")

include (Modules)
include (EmbedSql)
include (Env)
include (AppcastUrl)
include (OnnxRuntime)

# ---- Global compile flags ----

add_compile_definitions (
   NOMINMAX
   WIN32_LEAN_AND_MEAN
   WINRT_LEAN_AND_MEAN
   UNICODE
   _UNICODE
   WINVER=0x0A00
   _WIN32_WINNT=0x0A00
)

if (MSVC)
   add_compile_options (/W4 /permissive- /Zc:__cplusplus /bigobj /await /EHsc /utf-8)
   add_link_options (/GUARD:CF /CETCOMPAT)
endif ()

# ---- Dependencies (vcpkg manifest) ----

find_package (Qt6 6.6 REQUIRED COMPONENTS
   Core Gui Widgets Quick QuickWidgets Qml Network Charts Sql Concurrent
)

# LinguistTools comes from the vcpkg `qttools` port (not `qtbase`). Treat as
# optional so dev builds don't require the heavier qttools compile; translations
# get baked only when it's available.
find_package (Qt6LinguistTools CONFIG QUIET)
if (Qt6LinguistTools_FOUND)
   set (GRIMVAULT_HAS_LINGUIST_TOOLS ON)
   message (STATUS "Qt6LinguistTools found: translations will be built")
else ()
   set (GRIMVAULT_HAS_LINGUIST_TOOLS OFF)
   message (STATUS "Qt6LinguistTools not found: skipping .ts -> .qm step (add `qttools` to vcpkg.json to enable)")
endif ()

qt_standard_project_setup (REQUIRES 6.6)

find_package (SQLiteCpp  CONFIG REQUIRED)
find_package (SQLite3           REQUIRED)
find_package (spdlog     CONFIG REQUIRED)
find_package (fmt        CONFIG REQUIRED)
find_package (nlohmann_json CONFIG REQUIRED)

find_package (OpenCV     CONFIG REQUIRED)

# WinSparkle is installed by vcpkg without a CMake config file. Hand-wire
# its import library and runtime DLL so TARGET_RUNTIME_DLLS can stage both
# release and debug packages correctly.
find_path    (WINSPARKLE_INCLUDE_DIR winsparkle/winsparkle.h REQUIRED)
find_library (WINSPARKLE_LIBRARY     NAMES WinSparkle         REQUIRED)
get_filename_component (WINSPARKLE_LIBRARY_DIR "${WINSPARKLE_LIBRARY}" DIRECTORY)
get_filename_component (WINSPARKLE_PREFIX      "${WINSPARKLE_LIBRARY_DIR}" DIRECTORY)
find_file (WINSPARKLE_RUNTIME
   NAMES WinSparkle.dll
   HINTS "${WINSPARKLE_PREFIX}/bin"
   NO_DEFAULT_PATH
   REQUIRED
)
add_library  (winsparkle::winsparkle SHARED IMPORTED)
set_target_properties (winsparkle::winsparkle PROPERTIES
   IMPORTED_IMPLIB               "${WINSPARKLE_LIBRARY}"
   IMPORTED_LOCATION             "${WINSPARKLE_RUNTIME}"
   INTERFACE_INCLUDE_DIRECTORIES "${WINSPARKLE_INCLUDE_DIR}"
)

find_package (CURL       CONFIG REQUIRED)
find_package (OpenSSL           REQUIRED)

# ---- Generated version header ----

grimvault_write_version_header (
   "${CMAKE_BINARY_DIR}/generated/gv/core/version.h"
   "${GRIMVAULT_VERSION}"
   "${GRIMVAULT_DISPLAY_VERSION}"
)

grimvault_write_appcast_header (
   "${CMAKE_BINARY_DIR}/generated/gv/update/appcast_url.h"
)

grimvault_write_env_header (
   "${CMAKE_BINARY_DIR}/generated/gv/core/env.h"
)

# ---- Module subdirectories ----

grimvault_add_module (core)
target_link_libraries (gv_core PUBLIC
   CURL::libcurl
   fmt::fmt
   spdlog::spdlog
   PRIVATE
   nlohmann_json::nlohmann_json
)

grimvault_add_module (db)
target_link_libraries (gv_db PUBLIC
   gv::core
   SQLiteCpp
   $<TARGET_NAME_IF_EXISTS:SQLite3::SQLite3>
   $<TARGET_NAME_IF_EXISTS:SQLite::SQLite3>
   nlohmann_json::nlohmann_json
)
grimvault_embed_sql (gv_db
   "${CMAKE_SOURCE_DIR}/db/migrations"
   "${CMAKE_BINARY_DIR}/generated/db_embed/migrations"
)
target_include_directories (gv_db PRIVATE
   "${CMAKE_BINARY_DIR}/generated/db_embed"
)

grimvault_add_module (capture)
target_link_libraries (gv_capture
   PUBLIC
      gv::core
   PRIVATE
      d3d11
      dxgi
      dxguid
      dwmapi
      windowsapp
      Gdi32
      User32
      Shcore
)
find_path (STB_INCLUDE_DIR stb_image.h REQUIRED)
target_include_directories (gv_capture PRIVATE "${STB_INCLUDE_DIR}")

grimvault_add_module (vision)
target_link_libraries (gv_vision PUBLIC
   gv::core
   gv::capture
   opencv_core
   opencv_dnn
   opencv_imgproc
   PRIVATE
   onnxruntime::onnxruntime
   directml::directml
)

grimvault_add_module (ocr)
target_link_libraries (gv_ocr PUBLIC
   gv::core
   gv::capture
   gv::vision
   opencv_core
   opencv_dnn
   opencv_imgcodecs
   opencv_imgproc
   nlohmann_json::nlohmann_json
   PRIVATE
   onnxruntime::onnxruntime
   directml::directml
)

grimvault_add_module (update)
set_target_properties (gv_update PROPERTIES AUTOMOC ON)
target_link_libraries (gv_update
   PUBLIC
      gv::core
      Qt6::Core
   PRIVATE
      winsparkle::winsparkle
)

grimvault_add_module (auth)
set_target_properties (gv_auth PROPERTIES AUTORCC ON)
target_sources (gv_auth PRIVATE
   "${CMAKE_SOURCE_DIR}/src/auth/auth.qrc"
)
target_link_libraries (gv_auth
   PUBLIC
      gv::core
      nlohmann_json::nlohmann_json
      Qt6::Core
   PRIVATE
      OpenSSL::Crypto
      Qt6::Gui
)
if (WIN32)
   target_link_libraries (gv_auth PRIVATE Ws2_32 Advapi32)
endif ()

grimvault_add_module (api)
target_link_libraries (gv_api
   PUBLIC
      gv::core
      gv::auth
      gv::db
      nlohmann_json::nlohmann_json
   PRIVATE
      CURL::libcurl
      OpenSSL::Crypto
)

grimvault_add_module (collection)
target_link_libraries (gv_collection PUBLIC
   gv::core
   gv::api
)

grimvault_add_module (cli)
target_link_libraries (gv_cli
   PUBLIC
      gv::core
      gv::auth
      gv::api
      gv::db
      Qt6::Core
   PRIVATE
      nlohmann_json::nlohmann_json
)

grimvault_add_module (app)
set_target_properties (gv_app PROPERTIES AUTOMOC ON)
target_link_libraries (gv_app
   PUBLIC
      gv::core
      gv::db
      gv::ocr
      gv::api
      gv::collection
      gv::ui
      Qt6::Core
   PRIVATE
      gv::auth
      gv::capture
      gv::cli
      gv::update
      gv::vision
      nlohmann_json::nlohmann_json
      opencv_imgcodecs
      Qt6::Gui
      Qt6::Widgets
)

grimvault_add_module (ui)
set_target_properties (gv_ui PROPERTIES
   AUTOMOC ON
   AUTOUIC ON
   AUTORCC ON
)
target_sources (gv_ui PRIVATE
   "${CMAKE_SOURCE_DIR}/qml/qml.qrc"
)
target_link_libraries (gv_ui PUBLIC
   gv::core
   gv::api
   nlohmann_json::nlohmann_json
   Qt6::Core
   Qt6::Gui
   Qt6::Widgets
   Qt6::Quick
   Qt6::Qml
)
if (WIN32)
   # gv/ui/screen.cpp: GetDpiForMonitor (Shcore), SetWindowPos (User32).
   # gv/ui/webview_host.cpp: WebView2 loader.
   find_package (unofficial-webview2 CONFIG REQUIRED)
   find_package (wil                 CONFIG REQUIRED)
   target_link_libraries (gv_ui PRIVATE
      unofficial::webview2::webview2
      WIL::WIL
      Shcore
      User32
   )
endif ()

# ---- Application entry ----

add_executable (grimvault_crash_handler
   src/crash_helper/main.cpp
)
target_include_directories (grimvault_crash_handler PRIVATE
   "${CMAKE_SOURCE_DIR}/include"
   "${CMAKE_BINARY_DIR}/generated"
)
target_link_libraries (grimvault_crash_handler PRIVATE
   gv::core
   nlohmann_json::nlohmann_json
   Dbghelp
)
set_target_properties (grimvault_crash_handler PROPERTIES
   CXX_STANDARD 23
   CXX_STANDARD_REQUIRED ON
   OUTPUT_NAME grimvault_crash_handler
)

qt_add_executable (grimvault WIN32
   src/main.cpp
)

# Embed our app.manifest. Adding it as a target source is the canonical
# CMake path: CMake detects the .manifest extension and routes it through
# the linker as an additional manifest input, deduping against the default
# manifest resource it also generates. Our manifest is asInvoker (drops the
# old requireAdministrator) and adds DPI awareness + Win10/11 supportedOS
# on top of the linker defaults.
if (MSVC)
   target_sources (grimvault PRIVATE "${CMAKE_SOURCE_DIR}/app.manifest")
endif ()

# Exe shell icon + VERSIONINFO (Explorer, taskbar, Task Manager). The .ico
# is committed; regenerate from Icon-450x450-Padded.png via
# tools/build/png_to_ico.py if the art changes.
if (WIN32)
   set (GRIMVAULT_ICON_ICO "${CMAKE_SOURCE_DIR}/assets/images/Icon-324x356.ico")
   configure_file (
      "${CMAKE_SOURCE_DIR}/grimvault.rc.in"
      "${CMAKE_BINARY_DIR}/generated/grimvault.rc"
      @ONLY
   )
   target_sources (grimvault PRIVATE "${CMAKE_BINARY_DIR}/generated/grimvault.rc")
endif ()

target_include_directories (grimvault PRIVATE
   "${CMAKE_SOURCE_DIR}/include"
   "${CMAKE_BINARY_DIR}/generated"
)

target_link_libraries (grimvault PRIVATE
   gv::core
   gv::auth
   gv::db
   gv::capture
   gv::vision
   gv::ocr
   gv::api
   gv::cli
   gv::update
   gv::ui
   gv::app
   Qt6::Core
   Qt6::Gui
   Qt6::Widgets
   Shcore
   User32
   Advapi32
   Dbghelp
)

# ---- Translations ----
#
# Build .qm files from translations/*.ts. They're registered as Qt resources
# so QTranslator can load them at runtime by locale code.
# Only run when Qt6LinguistTools is available (vcpkg `qttools` port).
if (GRIMVAULT_HAS_LINGUIST_TOOLS)
   qt_add_translations (grimvault
      TS_FILES
         "${CMAKE_SOURCE_DIR}/translations/grimvault_en.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_de.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_es.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_fr.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_ja.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_ko.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_pt-BR.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_ru.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_zh-Hans.ts"
         "${CMAKE_SOURCE_DIR}/translations/grimvault_zh-Hant.ts"
      RESOURCE_PREFIX "/i18n"
   )
endif ()

set_target_properties (grimvault PROPERTIES
   AUTOMOC ON
)
add_dependencies (grimvault grimvault_crash_handler)

set_target_properties (grimvault PROPERTIES
   WIN32_EXECUTABLE TRUE
   OUTPUT_NAME      grimvault
)

# ---- Runtime staging ----
add_custom_command (TARGET grimvault POST_BUILD
   COMMAND "${CMAKE_COMMAND}" -E copy_if_different
           "$<TARGET_RUNTIME_DLLS:grimvault>"
           "$<TARGET_FILE_DIR:grimvault>"
   VERBATIM
   COMMAND_EXPAND_LISTS
)
add_custom_command (TARGET grimvault POST_BUILD
   COMMAND "${CMAKE_COMMAND}" -E copy_if_different
           "${GRIMVAULT_ONNXRUNTIME_PROVIDERS_RUNTIME}"
           "$<TARGET_FILE_DIR:grimvault>"
   VERBATIM
)

# vcpkg's applocal.ps1 stages Qt6Core(d).dll and co., but not Qt plugins
# (platforms/, imageformats/, etc.). Without the platforms plugin Qt fails
# to start. Copy them ourselves from vcpkg's installed Qt6/plugins tree.
grimvault_stage_qt_plugins (grimvault)

# Models (tooltip.onnx, paddle/) resolve from the exe dir unless
# GRIMVAULT_DEV_RESOURCES overrides, so stage them next to the binary the
# same way the installed layout does. Without this, running the build
# outside dev-run.ps1 starts with a dead tooltip detector.
add_custom_command (TARGET grimvault POST_BUILD
   COMMAND "${CMAKE_COMMAND}" -E copy_directory_if_different
           "${CMAKE_SOURCE_DIR}/models"
           "$<TARGET_FILE_DIR:grimvault>/models"
   COMMENT "Staging models for grimvault"
   VERBATIM
)

# Augment page + vendored ddb-tooltips dist, served to WebView2 via the
# grimvault.assets virtual host. Track the source files independently of the
# executable: a CSS/JS-only SDK update must restage on an incremental build
# even when no C++ object needs relinking.
file (GLOB_RECURSE GRIMVAULT_WEB_ASSETS CONFIGURE_DEPENDS
   "${CMAKE_SOURCE_DIR}/web/*"
)
add_custom_target (grimvault_stage_web ALL
   COMMAND "${CMAKE_COMMAND}" -E copy_directory_if_different
           "${CMAKE_SOURCE_DIR}/web"
           "$<TARGET_FILE_DIR:grimvault>/web"
   DEPENDS ${GRIMVAULT_WEB_ASSETS}
   COMMENT "Staging web assets for grimvault"
   VERBATIM
)
add_dependencies (grimvault grimvault_stage_web)

# ---- Tests ----

if (BUILD_TESTING)
   enable_testing ()
   add_subdirectory (tests)
endif ()

# ---- Install + Package ----

include (cmake/Install.cmake)
