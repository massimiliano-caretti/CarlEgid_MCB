---
name: lang-jvm
description: Java / Kotlin / JVM projects (JDK, Maven / Gradle, JUnit 5, Spring Boot, static analysis, performance)
triggers: \bjdk\b|maven|\bmvn\b|gradle|pom\.xml|junit|mockito|testng|spring|jakarta|hibernate|\bjpa\b|android|\bapk\b|spotbugs|checkstyle|\bpmd\b|google-java-format|ktlint|\bjdb\b|jdwp|\bjfr\b|heap|garbage collect|\bgc\b|jlink|jpackage|sdkman|classpath|nullpointer|stacktrace|stack trace
---
Procedure for Java / JVM work:
1. Build tool and JDK: use the wrapper (./mvnw, ./gradlew) when present; keep the declared Java release (the note);
   offline first (mvn -o, gradle --offline): downloading dependencies needs the user's OK. JDK versions: SDKMAN on
   Linux / macOS, the OS package or Temurin installer on Windows.
2. Verify with programs: lang_check action=build (offline test-compile), run_tests for JUnit (one test:
   `mvn -Dtest=Class#method test`, `gradle test --tests Class.method`), lang_check action=lint (PMD, ktlint),
   action=format_check (google-java-format, ktlint).
3. Tests: JUnit 5 (@Test, @ParameterizedTest, assertThrows), Mockito for collaborators only (no mocking of value
   objects), AssertJ when the project uses it; tests under src/test/java mirroring the package.
4. Spring Boot: constructor injection, configuration in application.yml / properties, @Transactional on service methods,
   slice tests (@WebMvcTest, @DataJpaTest) before @SpringBootTest; Jakarta EE: jakarta.* imports, not javax.*.
5. Kotlin: null safety (no `!!`), data classes, coroutines with structured concurrency; Android: Gradle module
   build files, AndroidManifest permissions, never block the main thread.
6. Debugging: read the full stack trace (Caused by: at the bottom); jdb / JDWP (`-agentlib:jdwp=transport=dt_socket,
   server=y,suspend=y,address=5005`) when stepping is needed.
7. Performance: measure first (JFR: `-XX:StartFlightRecording`, JMH for micro-benchmarks); heap and GC from the
   recording, not guessed; packaging with jlink / jpackage when asked.
8. Asked to search online: solution_search (Stack Overflow, GitHub, docs.oracle.com, Spring docs, Maven Central); verify any found
   solution with the tests, cite it, check the licence.
