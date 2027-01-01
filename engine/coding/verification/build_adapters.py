"""
Build/test adapters for the ecosystems beyond pytest / unittest / node / jest / vitest / go / cargo (frameworks.py).

  framework    detected by                                  results from                     test id
  bazel        MODULE.bazel / WORKSPACE(.bazel)             summary lines (+ test.xml)       //pkg:target
  jsworkspace  pnpm-workspace.yaml, package.json workspaces  exit code of each package        packages/a::test
               (+ nx.json / turbo.json / lerna.json)        (one command per package)
  deno         deno.json(c) / deno.lock                     --junit-path XML                 main_test.ts::name
  bun          bun.lock(b) / bunfig.toml                    --reporter=junit XML             a.test.ts::describe > name
  maven        pom.xml                                      surefire/failsafe TEST-*.xml     com.x.CalcTest::adds
  gradle       build.gradle(.kts) / settings.gradle(.kts)   build/test-results/**/TEST-*.xml com.x.CalcTest::adds
  dotnet       *.csproj/*.fsproj/*.vbproj with a test SDK   --logger trx (TRX)               Ns.CalcTests::Adds
  swift        Package.swift                                --xunit-output XML / text        CalcTests/testAdd
  dart         pubspec.yaml (flutter: flutter sdk)          --reporter json / --machine      test/a_test.dart::group name
  mix          mix.exs                                      text (failures + counts)         test/a_test.exs::test name
  phpunit      phpunit.xml(.dist) / composer + tests        --log-junit XML                  tests/CalcTest.php::testAdd
  rspec        .rspec / spec/**/*_spec.rb                   --format json                    spec/a_spec.rb::Calc adds
  minitest     Rakefile + test/**/*_test.rb                 text (failures + counts)         CalcTest#test_sub
  ctest        CMakeLists.txt with enable_testing/add_test  --output-junit XML / text        ctest::name
  make         Makefile with a test / check target          exit code only                   make test
  container    devcontainer / compose test service / a      never run: reported              -
               test script that calls docker

Rules: nothing is ever installed (a wrapper such as ./gradlew or ./mvnw is used only when its distribution is
already downloaded), a missing tool is reported with what would be needed, containers are never started (the
configured container test command is only read and reported).

Test categories (unit / integration / e2e) come from directory and file names, pytest markers, jest projects and
gradle source sets: the verification runs unit + impact first, integration / e2e only at "thorough" or when the
change touches them (filter_slow_tests).

Layout: the code lives in engine/coding/verification/adapters/ (common, discovery, detection, commands,
results, selection); this module re-exports every name, so callers and tests keep importing build_adapters.
"""

from __future__ import annotations

from engine.coding.verification.adapters.common import (  # noqa: F401
    PASSED,
    FAILED,
    ERROR,
    SKIPPED,
    MAX_FAILURE_CHARS,
    MAX_SCAN_FILES,
    PACKAGE_MARK,
    ADAPTER_FRAMEWORKS,
    ADAPTER_ID_FRAMEWORKS,
    ADAPTER_SELECTABLE,
    PACKAGE_FRAMEWORKS,
    UNIT,
    INTEGRATION,
    E2E,
    INTEGRATION_DIRS,
    E2E_DIRS,
    INTEGRATION_NAME,
    E2E_NAME,
    PYTEST_SLOW_MARK,
    JS_TEST_NAME,
    JS_SUFFIXES,
    ContainerInfo,
    Detection,
    _version_cache,
    tool_output,
    _read,
    _json,
    strip_json_comments,
    scan_files,
    _first_existing,
    _wrapper_ready,
    wrapper_script,
    _js_package,
    _make_target,
    _make_recipe,
)
from engine.coding.verification.adapters.discovery import (  # noqa: F401
    DOCKER_COMMAND,
    detect_container,
    _expand_globs,
    js_workspace_patterns,
    js_workspace_packages,
    python_workspace_members,
    cargo_workspace_members,
    go_work_modules,
    go_module_paths,
    workspace_packages,
    package_of,
    js_package_manager,
    _local_or_path,
)
from engine.coding.verification.adapters.detection import (  # noqa: F401
    detect_jsworkspace,
    detect_adapter_js,
    detect_bazel,
    _has_test_sdk,
    dotnet_test_projects,
    detect_late,
    python_notes,
    maven_modules,
    gradle_subprojects,
    cmake_build_dir,
    ctest_supports_junit,
)
from engine.coding.verification.adapters.commands import (  # noqa: F401
    _tool_command,
    _manifest,
    _manifest_files,
    class_of_test_file,
    _alternation,
    _id_name,
    plan_adapter,
    workspace_package_command,
)
from engine.coding.verification.adapters.results import (  # noqa: F401
    parse_adapter,
    merge_outcome,
    _relative_file,
    _local,
    _case_status,
    _failure_text,
    junit_case_id,
    parse_junit_files,
    TRX_OUTCOMES,
    parse_trx,
    CTEST_LINE,
    parse_ctest_text,
    parse_rspec_json,
    parse_dart_json,
    MIX_FAILURE,
    MIX_TRACE,
    MIX_FILE,
    parse_mix,
    MINITEST_FAILURE,
    MINITEST_VERBOSE,
    parse_minitest,
    SWIFT_XCTEST,
    SWIFT_TESTING,
    SWIFT_ERROR,
    parse_swift_text,
    BAZEL_LINE,
    parse_bazel,
    parse_workspace_output,
    adapter_counts,
)
from engine.coding.verification.adapters.selection import (  # noqa: F401
    is_adapter_test_file,
    adapter_count_test_files,
    SOURCE_SUFFIXES,
    FULL_SUITE_NAMES,
    _test_names_for,
    _module_of,
    _dotnet_project_for,
    adapter_selection,
    test_category,
    configured_categories,
    filter_slow_tests,
)
