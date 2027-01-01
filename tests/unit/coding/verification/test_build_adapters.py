"""
Build/test adapters for more ecosystems (engine/coding/verification/build_adapters.py):

  - parsers fed with captured sample outputs: surefire/gradle JUnit XML, TRX, ctest JUnit + text, PHPUnit, Deno,
    Bun and Swift XML, RSpec JSON, Dart JSON events, go -json in a go.work, mix / minitest / swift / bazel text
  - a REAL tiny CMake/ctest project through the run_tests tool (skipped when cmake/cc are missing or it is slow) and
    a real .NET project (skipped without dotnet and its cached packages)

Detection, commands, monorepos and test categories: test_build_adapters_detection.py; environment facts and the
multi-turn chat: test_build_adapters_environment.py; shared helpers: tests/support/fake_build_tools.py and the
only_fake_path fixture of conftest.py.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from engine.coding.verification import build_adapters as ba
from engine.coding.verification import frameworks as fw
from engine.coding.verification.frameworks import FAILED, PASSED, SKIPPED, ERROR, Framework

from tests.support.fake_build_tools import write


# --------------------------------------------------------------------------- #
# Parsers (captured sample outputs)
# --------------------------------------------------------------------------- #

SUREFIRE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" name="com.example.CalcTest" time="0.045" tests="3" errors="0" skipped="1" failures="1">
  <properties><property name="java.version" value="17.0.9"/></properties>
  <testcase name="adds" classname="com.example.CalcTest" time="0.003"/>
  <testcase name="subtracts()" classname="com.example.CalcTest" time="0.012">
    <failure message="expected: &lt;1&gt; but was: &lt;5&gt;" type="org.opentest4j.AssertionFailedError"><![CDATA[org.opentest4j.AssertionFailedError: expected: <1> but was: <5>
	at org.junit.jupiter.api.AssertionUtils.fail(AssertionUtils.java:55)
	at com.example.CalcTest.subtracts(CalcTest.java:18)
]]></failure>
    <system-out><![CDATA[computing 3 - 2
]]></system-out>
  </testcase>
  <testcase name="divides" classname="com.example.CalcTest" time="0"><skipped message="disabled"/></testcase>
</testsuite>
"""

TRX = """<?xml version="1.0" encoding="utf-8"?>
<TestRun id="1b0d" name="runner 2024-05-01 10:00:00" xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
  <Results>
    <UnitTestResult executionId="e1" testId="t1" testName="Calc.Tests.CalcTests.Adds" computerName="pc" duration="00:00:00.0040000" outcome="Passed" testType="13cdc9d9" testListId="8c84"/>
    <UnitTestResult executionId="e2" testId="t2" testName="Calc.Tests.CalcTests.Subtracts(a: 3, b: 2)" computerName="pc" duration="00:00:00.0100000" outcome="Failed" testType="13cdc9d9" testListId="8c84">
      <Output><ErrorInfo><Message>Assert.Equal() Failure: Values differ
Expected: 1
Actual:   5</Message><StackTrace>   at Calc.Tests.CalcTests.Subtracts(Int32 a, Int32 b) in /src/Calc.Tests/CalcTests.cs:line 21</StackTrace></ErrorInfo></Output>
    </UnitTestResult>
    <UnitTestResult executionId="e3" testId="t3" testName="Calc.Tests.CalcTests.Divides" computerName="pc" duration="00:00:00" outcome="NotExecuted" testType="13cdc9d9" testListId="8c84"/>
  </Results>
  <TestDefinitions>
    <UnitTest name="Calc.Tests.CalcTests.Adds" storage="/src/calc.tests.dll" id="t1"><Execution id="e1"/><TestMethod codeBase="/src/Calc.Tests.dll" adapterTypeName="executor://xunit/VsTestRunner2/netcoreapp" className="Calc.Tests.CalcTests" name="Adds"/></UnitTest>
    <UnitTest name="Calc.Tests.CalcTests.Subtracts(a: 3, b: 2)" storage="/src/calc.tests.dll" id="t2"><Execution id="e2"/><TestMethod codeBase="/src/Calc.Tests.dll" adapterTypeName="executor://xunit/VsTestRunner2/netcoreapp" className="Calc.Tests.CalcTests" name="Subtracts"/></UnitTest>
    <UnitTest name="Calc.Tests.CalcTests.Divides" storage="/src/calc.tests.dll" id="t3"><Execution id="e3"/><TestMethod codeBase="/src/Calc.Tests.dll" adapterTypeName="executor://xunit/VsTestRunner2/netcoreapp" className="Calc.Tests.CalcTests" name="Divides"/></UnitTest>
  </TestDefinitions>
  <ResultSummary outcome="Failed"><Counters total="3" executed="2" passed="1" failed="1"/></ResultSummary>
</TestRun>
"""

CTEST_JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="Linux-c++"
	tests="3"
	failures="1"
	disabled="1"
	skipped="0"
	hostname=""
	time="0"
	timestamp="2024-05-01T10:00:00"
	>
	<testcase name="adds" classname="adds" time="0.00211" status="run">
		<system-out>all good
</system-out>
	</testcase>
	<testcase name="subtracts" classname="subtracts" time="0.00186" status="fail">
		<failure message="Failed"/>
		<system-out>calc_test.c:12: expected 1 got 5
</system-out>
	</testcase>
	<testcase name="slow" classname="slow" time="0" status="disabled">
		<skipped message="Disabled"/>
	</testcase>
</testsuite>
"""

CTEST_TEXT = """Test project /tmp/build
    Start 1: adds
1/3 Test #1: adds .............................   Passed    0.00 sec
    Start 2: subtracts
2/3 Test #2: subtracts ........................***Failed    0.00 sec
    Start 3: slow
3/3 Test #3: slow .............................***Not Run (Disabled)   0.00 sec

67% tests passed, 1 tests failed out of 3
"""

PHPUNIT_JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="Unit" tests="3" assertions="3" errors="0" failures="1" skipped="0" time="0.01">
    <testsuite name="Tests\\CalcTest" file="{root}/tests/CalcTest.php" tests="3" assertions="3" errors="0" failures="1" skipped="0" time="0.01">
      <testcase name="testAdd" file="{root}/tests/CalcTest.php" line="9" class="Tests\\CalcTest" classname="Tests.CalcTest" assertions="1" time="0.001"/>
      <testsuite name="Tests\\CalcTest::testSub" tests="2" assertions="2" errors="0" failures="1" skipped="0" time="0.002">
        <testcase name="testSub with data set #0" file="{root}/tests/CalcTest.php" line="15" class="Tests\\CalcTest" classname="Tests.CalcTest" assertions="1" time="0.001"/>
        <testcase name="testSub with data set #1" file="{root}/tests/CalcTest.php" line="15" class="Tests\\CalcTest" classname="Tests.CalcTest" assertions="1" time="0.001">
          <failure type="PHPUnit\\Framework\\ExpectationFailedException">Tests\\CalcTest::testSub with data set #1 (5, 2, 4)
Failed asserting that 3 is identical to 4.

{root}/tests/CalcTest.php:17</failure>
        </testcase>
      </testsuite>
    </testsuite>
  </testsuite>
</testsuites>
"""

DENO_JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="deno test" tests="2" failures="1" errors="0" time="0.005">
    <testsuite name="./main_test.ts" tests="2" disabled="0" errors="0" failures="1">
        <testcase name="add" classname="./main_test.ts" time="0.001" line="3" col="6">
        </testcase>
        <testcase name="sub" classname="./main_test.ts" time="0.002" line="7" col="6">
            <failure message="Uncaught AssertionError: Values are not equal.">AssertionError: Values are not equal.
    [Diff] Actual / Expected
-   5
+   1
  at file:///proj/main_test.ts:8:3</failure>
        </testcase>
    </testsuite>
</testsuites>
"""

BUN_JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="bun test" tests="3" assertions="3" failures="1" skipped="1" time="0.01">
  <testsuite name="math.test.ts" file="math.test.ts" tests="3" assertions="3" failures="1" skipped="1" time="0.003" hostname="pc">
    <testsuite name="math" file="math.test.ts" line="3" tests="3" assertions="3" failures="1" skipped="1" time="0.002" hostname="pc">
      <testcase name="adds" classname="math" time="0.0001" file="math.test.ts" line="4" assertions="1" />
      <testcase name="subtracts" classname="math" time="0.0002" file="math.test.ts" line="7" assertions="1">
        <failure type="AssertionError" />
      </testcase>
      <testcase name="divides" classname="math" time="0" file="math.test.ts" line="10" assertions="0">
        <skipped />
      </testcase>
    </testsuite>
  </testsuite>
</testsuites>
"""

SWIFT_XUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="TestResults" errors="0" tests="2" failures="1" time="0.01">
    <testcase classname="CalcTests.CalcTests" name="testAdd" time="0.001">
    </testcase>
    <testcase classname="CalcTests.CalcTests" name="testSub" time="0.002">
      <failure message="failed"></failure>
    </testcase>
  </testsuite>
</testsuites>
"""

RSPEC_JSON = {
    "version": "3.13.0", "seed": 1234,
    "examples": [
        {"id": "./spec/calc_spec.rb[1:1]", "description": "adds", "full_description": "Calc adds",
         "status": "passed", "file_path": "./spec/calc_spec.rb", "line_number": 4, "run_time": 0.0005,
         "pending_message": None},
        {"id": "./spec/calc_spec.rb[1:2]", "description": "subtracts", "full_description": "Calc subtracts",
         "status": "failed", "file_path": "./spec/calc_spec.rb", "line_number": 8, "run_time": 0.01,
         "pending_message": None,
         "exception": {"class": "RSpec::Expectations::ExpectationNotMetError",
                       "message": "\nexpected: 1\n     got: 5\n\n(compared using ==)\n",
                       "backtrace": ["/gems/rspec-support-3.13.1/lib/rspec/support.rb:110:in `block in <module:Support>'",
                                     "./spec/calc_spec.rb:9:in `block (2 levels) in <top (required)>'"]}},
        {"id": "./spec/calc_spec.rb[1:3]", "description": "divides", "full_description": "Calc divides",
         "status": "pending", "file_path": "./spec/calc_spec.rb", "line_number": 12, "run_time": 0.0,
         "pending_message": "Not yet implemented"},
    ],
    "summary": {"duration": 0.02, "example_count": 3, "failure_count": 1, "pending_count": 1},
    "summary_line": "3 examples, 1 failure, 1 pending",
}

DART_EVENTS = [
    {"protocolVersion": "0.1.1", "runnerVersion": "1.25.2", "pid": 4242, "type": "start", "time": 0},
    {"suite": {"id": 0, "platform": "vm", "path": "test/calc_test.dart"}, "type": "suite", "time": 0},
    {"test": {"id": 1, "name": "loading test/calc_test.dart", "suiteID": 0, "groupIDs": [], "metadata": {"skip": False},
              "line": None, "column": None, "url": None}, "type": "testStart", "time": 1},
    {"testID": 1, "result": "success", "skipped": False, "hidden": True, "type": "testDone", "time": 150},
    {"group": {"id": 2, "suiteID": 0, "parentID": None, "name": "", "testCount": 3}, "type": "group", "time": 152},
    {"group": {"id": 3, "suiteID": 0, "parentID": 2, "name": "calc", "testCount": 3}, "type": "group", "time": 152},
    {"test": {"id": 4, "name": "calc adds", "suiteID": 0, "groupIDs": [2, 3], "line": 6, "column": 5,
              "url": "file:///proj/test/calc_test.dart"}, "type": "testStart", "time": 153},
    {"testID": 4, "result": "success", "skipped": False, "hidden": False, "type": "testDone", "time": 160},
    {"test": {"id": 5, "name": "calc subtracts", "suiteID": 0, "groupIDs": [2, 3], "line": 9, "column": 5,
              "url": "file:///proj/test/calc_test.dart"}, "type": "testStart", "time": 161},
    {"testID": 5, "error": "Expected: <1>\n  Actual: <5>\n", "stackTrace": "package:matcher  expect\ntest/calc_test.dart 10:7  main.<fn>.<fn>\n",
     "isFailure": True, "type": "error", "time": 170},
    {"testID": 5, "result": "failure", "skipped": False, "hidden": False, "type": "testDone", "time": 171},
    {"test": {"id": 6, "name": "calc divides", "suiteID": 0, "groupIDs": [2, 3], "line": 12, "column": 5},
     "type": "testStart", "time": 172},
    {"testID": 6, "result": "success", "skipped": True, "hidden": False, "type": "testDone", "time": 173},
    {"success": False, "type": "done", "time": 180},
]

GO_WORK_JSON = "\n".join(json.dumps(e) for e in [
    {"Time": "2024-05-01T10:00:00Z", "Action": "start", "Package": "example.com/api/handlers"},
    {"Time": "2024-05-01T10:00:00Z", "Action": "run", "Package": "example.com/api/handlers", "Test": "TestGet"},
    {"Time": "2024-05-01T10:00:00Z", "Action": "pass", "Package": "example.com/api/handlers", "Test": "TestGet", "Elapsed": 0},
    {"Time": "2024-05-01T10:00:00Z", "Action": "run", "Package": "example.com/lib", "Test": "TestSum"},
    {"Time": "2024-05-01T10:00:00Z", "Action": "output", "Package": "example.com/lib", "Test": "TestSum",
     "Output": "    sum_test.go:9: got 5 want 1\n"},
    {"Time": "2024-05-01T10:00:00Z", "Action": "fail", "Package": "example.com/lib", "Test": "TestSum", "Elapsed": 0},
    {"Time": "2024-05-01T10:00:00Z", "Action": "fail", "Package": "example.com/lib", "Elapsed": 0.01},
])

MIX_OUTPUT = """Running ExUnit with seed: 123, max_cases: 16

.

  1) test subtracts numbers (CalcTest)
     test/calc_test.exs:9
     Assertion with == failed
     code:  assert Calc.sub(3, 2) == 1
     left:  5
     right: 1
     stacktrace:
       test/calc_test.exs:10: (test)

.
Finished in 0.03 seconds (0.00s async, 0.03s sync)
3 tests, 1 failure, 1 skipped
"""

MINITEST_OUTPUT = """Run options: --seed 4242

# Running:

.FE

Finished in 0.001s, 3000.0 runs/s, 3000.0 assertions/s.

  1) Failure:
CalcTest#test_sub [test/calc_test.rb:9]:
Expected: 1
  Actual: 5

  2) Error:
CalcTest#test_div:
ZeroDivisionError: divided by 0
    test/calc_test.rb:13:in `/'

3 runs, 3 assertions, 1 failures, 1 errors, 0 skips
"""

SWIFT_TEXT = """Test Suite 'All tests' started at 2024-05-01 10:00:00.000
Test Case 'CalcTests.testAdd' started at 2024-05-01 10:00:00.001
Test Case 'CalcTests.testAdd' passed (0.001 seconds)
Test Case 'CalcTests.testSub' started at 2024-05-01 10:00:00.002
/proj/Tests/CalcTests/CalcTests.swift:12: error: CalcTests.testSub : XCTAssertEqual failed: ("5") is not equal to ("1") -
Test Case 'CalcTests.testSub' failed (0.002 seconds)
"""

BAZEL_OUTPUT = """INFO: Analyzed 3 targets (0 packages loaded, 0 targets configured).
INFO: Found 1 target and 2 test targets...
FAIL: //calc:calc_test (see /root/.cache/bazel/execroot/_main/bazel-out/k8-fastbuild/testlogs/calc/calc_test/test.log)
INFO: Build completed, 1 test FAILED, 3 total actions
//api:api_test                                                  (cached) PASSED in 0.4s
//calc:calc_test                                                         FAILED in 0.2s
  /root/.cache/bazel/execroot/_main/bazel-out/k8-fastbuild/testlogs/calc/calc_test/test.log

Executed 1 out of 2 tests: 1 test passes and 1 fails locally.
"""


def test_junit_family_parsers(tmp_path):
    report = tmp_path / "TEST-com.example.CalcTest.xml"
    report.write_text(SUREFIRE_XML)
    outcome = ba.parse_junit_files([report], tmp_path, style="class")
    assert outcome.statuses == {"com.example.CalcTest::adds": PASSED, "com.example.CalcTest::subtracts": FAILED,
                                "com.example.CalcTest::divides": SKIPPED}
    assert "expected: <1> but was: <5>" in outcome.failures["com.example.CalcTest::subtracts"]
    assert "computing 3 - 2" in outcome.failures["com.example.CalcTest::subtracts"]

    ctest = tmp_path / "ctest.xml"
    ctest.write_text(CTEST_JUNIT)
    outcome = ba.parse_junit_files([ctest], tmp_path, style="ctest")
    assert outcome.statuses == {"ctest::adds": PASSED, "ctest::subtracts": FAILED, "ctest::slow": SKIPPED}
    assert "expected 1 got 5" in outcome.failures["ctest::subtracts"]
    text = ba.parse_ctest_text(CTEST_TEXT)
    assert text.statuses == {"ctest::adds": PASSED, "ctest::subtracts": FAILED, "ctest::slow": SKIPPED}

    php = tmp_path / "phpunit.xml"
    php.write_text(PHPUNIT_JUNIT.replace("{root}", str(tmp_path)))
    outcome = ba.parse_junit_files([php], tmp_path, style="file")
    assert outcome.statuses == {"tests/CalcTest.php::testAdd": PASSED,
                                "tests/CalcTest.php::testSub with data set #0": PASSED,
                                "tests/CalcTest.php::testSub with data set #1": FAILED}
    assert "Failed asserting that 3 is identical to 4" in outcome.failures["tests/CalcTest.php::testSub with data set #1"]

    deno = tmp_path / "deno.xml"
    deno.write_text(DENO_JUNIT)
    outcome = ba.parse_junit_files([deno], tmp_path, style="file")
    assert outcome.statuses == {"main_test.ts::add": PASSED, "main_test.ts::sub": FAILED}
    assert "Values are not equal" in outcome.failures["main_test.ts::sub"]

    bun = tmp_path / "bun.xml"
    bun.write_text(BUN_JUNIT)
    outcome = ba.parse_junit_files([bun], tmp_path, style="file")
    assert outcome.statuses == {"math.test.ts::math > adds": PASSED, "math.test.ts::math > subtracts": FAILED,
                                "math.test.ts::math > divides": SKIPPED}

    swift = tmp_path / "swift.xml"
    swift.write_text(SWIFT_XUNIT)
    outcome = ba.parse_junit_files([swift], tmp_path, style="swift")
    assert outcome.statuses == {"CalcTests/testAdd": PASSED, "CalcTests/testSub": FAILED}


def test_trx_rspec_dart_go_and_text_parsers(tmp_path):
    trx = tmp_path / "run.trx"
    trx.write_text(TRX)
    outcome = ba.parse_trx(trx)
    assert outcome.statuses == {"Calc.Tests.CalcTests::Adds": PASSED,
                                "Calc.Tests.CalcTests::Subtracts(a: 3, b: 2)": FAILED,
                                "Calc.Tests.CalcTests::Divides": SKIPPED}
    failure = outcome.failures["Calc.Tests.CalcTests::Subtracts(a: 3, b: 2)"]
    assert "Values differ" in failure and "CalcTests.cs:line 21" in failure

    rspec = tmp_path / "rspec.json"
    rspec.write_text(json.dumps(RSPEC_JSON))
    outcome = ba.parse_rspec_json(rspec, tmp_path)
    assert outcome.statuses == {"spec/calc_spec.rb::Calc adds": PASSED, "spec/calc_spec.rb::Calc subtracts": FAILED,
                                "spec/calc_spec.rb::Calc divides": SKIPPED}
    failure = outcome.failures["spec/calc_spec.rb::Calc subtracts"]
    assert "expected: 1" in failure and "/gems/" not in failure

    dart = ba.parse_dart_json("\n".join(json.dumps(e) for e in DART_EVENTS), tmp_path)
    assert dart.statuses == {"test/calc_test.dart::calc adds": PASSED, "test/calc_test.dart::calc subtracts": FAILED,
                             "test/calc_test.dart::calc divides": SKIPPED}
    assert "Expected: <1>" in dart.failures["test/calc_test.dart::calc subtracts"]
    broken = ba.parse_dart_json("\n".join(json.dumps(e) for e in [
        DART_EVENTS[1], DART_EVENTS[2], {"testID": 1, "error": "Error: Expected ';' after this.", "stackTrace": "",
                                         "isFailure": False, "type": "error"},
        {"testID": 1, "result": "error", "skipped": False, "hidden": True, "type": "testDone"}]), tmp_path)
    assert broken.statuses == {"test/calc_test.dart::[load]": ERROR}

    go = fw.parse_go_json(GO_WORK_JSON, "", {"example.com/api": "api", "example.com/lib": "lib"})
    assert go.statuses == {"./api/handlers::TestGet": PASSED, "./lib::TestSum": FAILED}
    assert "got 5 want 1" in go.failures["./lib::TestSum"]

    mix = ba.parse_mix(MIX_OUTPUT)
    assert mix.statuses == {"test/calc_test.exs::test subtracts numbers": FAILED}
    assert "left:  5" in mix.failures["test/calc_test.exs::test subtracts numbers"]
    assert ba.adapter_counts(MIX_OUTPUT, "mix") == {"passed": 1, "failed": 1, "skipped": 1, "errors": 0}

    minitest = ba.parse_minitest(MINITEST_OUTPUT)
    assert minitest.statuses == {"CalcTest#test_sub": FAILED, "CalcTest#test_div": ERROR}
    assert "test/calc_test.rb:9" in minitest.failures["CalcTest#test_sub"]
    assert ba.adapter_counts(MINITEST_OUTPUT, "minitest") == {"passed": 1, "failed": 1, "errors": 1, "skipped": 0}

    swift = ba.parse_swift_text(SWIFT_TEXT)
    assert swift.statuses == {"CalcTests/testAdd": PASSED, "CalcTests/testSub": FAILED}
    assert "XCTAssertEqual failed" in swift.failures["CalcTests/testSub"]

    bazel = ba.parse_bazel(BAZEL_OUTPUT, tmp_path)
    assert bazel.statuses == {"//api:api_test": PASSED, "//calc:calc_test": FAILED}

    workspace = ba.parse_workspace_output(
        f"{ba.PACKAGE_MARK} begin packages/a\nok 1 adds\n{ba.PACKAGE_MARK} end packages/a 0\n"
        f"{ba.PACKAGE_MARK} begin packages/b\nnot ok 1 - fails\n  AssertionError: expected 1\n{ba.PACKAGE_MARK} end packages/b 1\n")
    assert workspace.statuses == {"packages/a::test": PASSED, "packages/b::test": FAILED}
    assert "AssertionError" in workspace.failures["packages/b::test"]


def test_parse_outcome_dispatch_and_summary(tmp_path):
    from engine.coding.strategies.test_runner import format_summary, summary_from_outcome

    artifacts = tmp_path / "art"
    root = write(tmp_path / "proj", {"pom.xml": "<project/>"})
    framework = Framework("maven", root, tool="mvn")
    planned = fw.plan_run(framework, root, artifacts)
    write(root, {"target/surefire-reports/TEST-com.example.CalcTest.xml": SUREFIRE_XML})
    outcome = fw.parse_outcome(framework, 1, "BUILD FAILURE", planned.report_file, root)
    assert outcome.ids(FAILED) == ["com.example.CalcTest::subtracts"]
    summary = summary_from_outcome("maven", outcome, 1, "BUILD FAILURE")
    assert (summary.passed, summary.failed, summary.skipped) == (1, 1, 1)
    text = format_summary(summary)
    assert "THERE ARE FAILURES" in text and "com.example.CalcTest::subtracts" in text and "but was: <5>" in text
    # a report older than the run is not read again (stale surefire reports of an earlier build)
    old = time.time() - 3600
    os.utime(root / "target/surefire-reports/TEST-com.example.CalcTest.xml", (old, old))
    again = fw.plan_run(framework, root, artifacts)
    stale = fw.parse_outcome(framework, 1, "compilation failure", again.report_file, root)
    assert list(stale.statuses) == ["[run]::maven"]
    # make: exit code only, one pseudo-test named after the command
    make = Framework("make", root, tool="make", command="make check")
    result = fw.parse_outcome(make, 2, "error: boom", None, root)
    assert result.statuses == {"make check": FAILED} and not make.per_test_ids


# --------------------------------------------------------------------------- #
# REAL CMake / ctest project through the run_tests tool
# --------------------------------------------------------------------------- #

CMAKE_PROJECT = {
    "CMakeLists.txt": "cmake_minimum_required(VERSION 3.10)\nproject(calc C)\nenable_testing()\n"
                      "add_executable(calc_test calc_test.c calc.c)\n"
                      "add_test(NAME adds COMMAND calc_test add)\nadd_test(NAME subtracts COMMAND calc_test sub)\n",
    "calc.h": "int add(int a, int b);\nint sub(int a, int b);\n",
    "calc.c": "#include \"calc.h\"\nint add(int a, int b) { return a + b; }\nint sub(int a, int b) { return a + b; }\n",
    "calc_test.c": "#include <stdio.h>\n#include <string.h>\n#include \"calc.h\"\n"
                   "int main(int argc, char **argv) {\n"
                   "  if (argc > 1 && strcmp(argv[1], \"add\") == 0) return add(2, 3) == 5 ? 0 : 1;\n"
                   "  if (sub(3, 2) != 1) { printf(\"calc_test.c: sub(3, 2) expected 1 got %d\\n\", sub(3, 2)); return 1; }\n"
                   "  return 0;\n}\n",
}


@pytest.mark.skipif(not (shutil.which("cmake") and shutil.which("ctest") and shutil.which("cc")),
                    reason="cmake / ctest / a C compiler are not installed")
def test_real_ctest_project_through_run_tests(services, tmp_path):
    from engine.tools.framework.base import ToolContext
    from engine.tools.code.tests import RunTestsTool

    async def emit(event):
        pass

    fw._detection_cache.clear()
    services.settings.agent.sandbox = "off"
    root = write(tmp_path / "cproj", CMAKE_PROJECT)
    conversation = services.conversations.create_conversation()
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          project_root=root)
    started = time.monotonic()
    result = asyncio.run(RunTestsTool().run({}, context))
    if time.monotonic() - started > 60:
        pytest.skip("the CMake build took more than 60 s on this machine")
    record = result.test_record
    assert not result.ok and "Tests (ctest): THERE ARE FAILURES - 1 passed, 1 failed" in result.output, result.output
    assert record.passed == ["ctest::adds"] and record.failed == ["ctest::subtracts"]
    assert "expected 1 got 5" in result.output
    # a selection by name, after the fix (the private build tree is reused)
    write(root, {"calc.c": CMAKE_PROJECT["calc.c"].replace("return a + b; }\n", "return a - b; }\n", 2)
          .replace("int add(int a, int b) { return a - b; }", "int add(int a, int b) { return a + b; }")})
    again = asyncio.run(RunTestsTool().run({"target": "subtracts"}, context))
    assert again.ok and again.test_record.passed == ["ctest::subtracts"], again.output


NUGET = Path.home() / ".nuget" / "packages"
DOTNET_PACKAGES = ("microsoft.net.test.sdk", "xunit", "xunit.runner.visualstudio")


def _cached_version(package: str) -> str:
    versions = sorted((p.name for p in (NUGET / package).iterdir() if p.is_dir()), key=lambda v: [
        int(x) if x.isdigit() else 0 for x in v.split(".")]) if (NUGET / package).is_dir() else []
    return versions[-1] if versions else ""


@pytest.mark.skipif(not shutil.which("dotnet") or not all(_cached_version(p) for p in DOTNET_PACKAGES),
                    reason="dotnet test needs the test SDK / xunit NuGet packages: not in the offline cache here")
def test_real_dotnet_project(services, tmp_path):
    from engine.tools.framework.base import ToolContext
    from engine.tools.code.tests import RunTestsTool

    async def emit(event):
        pass

    fw._detection_cache.clear()
    services.settings.agent.sandbox = "off"
    references = "".join(f'<PackageReference Include="{name}" Version="{_cached_version(name.lower())}" />'
                         for name in ("Microsoft.NET.Test.Sdk", "xunit", "xunit.runner.visualstudio"))
    root = write(tmp_path / "dn", {
        "Calc.Tests/Calc.Tests.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0'
                                        '</TargetFramework><IsTestProject>true</IsTestProject></PropertyGroup>'
                                        f'<ItemGroup>{references}</ItemGroup></Project>',
        "Calc.Tests/CalcTests.cs": "using Xunit;\nnamespace Calc.Tests;\npublic class CalcTests {\n"
                                   "  [Fact] public void Adds() => Assert.Equal(5, 2 + 3);\n"
                                   "  [Fact] public void Subtracts() => Assert.Equal(1, 3 + 2);\n}\n"})
    context = ToolContext(conversation_id="dn", model_name="m", services=services, emit=emit, project_root=root)
    started = time.monotonic()
    result = asyncio.run(RunTestsTool().run({}, context))
    if time.monotonic() - started > 60 or "restore" in result.output.lower() and not result.test_record.failed:
        pytest.skip("the .NET build did not complete offline in 60 s")
    assert result.test_record.failed == ["Calc.Tests.CalcTests::Subtracts"], result.output
    assert result.test_record.passed == ["Calc.Tests.CalcTests::Adds"]
