"""
The Java / JVM language pack (Java, Kotlin, Scala, Groovy): Maven (pom.xml), Gradle (build.gradle / .kts) and sbt
projects. The note says the build tool and its wrapper, the Java release, Spring Boot / Jakarta / Android / Kotlin,
the test libraries (JUnit 5 / 4, Mockito, TestNG); the pack's tools compile offline (mvn -o / gradle --offline), lint
(PMD, ktlint) and check the formatting (google-java-format, ktlint).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text

LIBRARIES = (("spring-boot", "Spring Boot"), ("jakarta.", "Jakarta EE"), ("quarkus", "Quarkus"),
             ("micronaut", "Micronaut"), ("com.android.application", "Android app"),
             ("com.android.library", "Android library"), ("kotlin", "Kotlin"), ("lombok", "Lombok"),
             ("hibernate", "Hibernate"), ("junit-jupiter", "JUnit 5"), ("junit:junit", "JUnit 4"),
             ("<artifactId>junit</artifactId>", "JUnit 4"), ("mockito", "Mockito"), ("testng", "TestNG"),
             ("assertj", "AssertJ"), ("spotbugs", "SpotBugs"), ("checkstyle", "Checkstyle"), ("jacoco", "JaCoCo"),
             ("flyway", "Flyway"), ("liquibase", "Liquibase"))


def _java_release(text: str) -> str:
    for pattern in (r"<maven\.compiler\.release>([^<]+)<", r"<release>([^<]+)</release>", r"<java\.version>([^<]+)<",
                    r"<maven\.compiler\.source>([^<]+)<", r"JavaLanguageVersion\.of\((\d+)\)",
                    r"sourceCompatibility\s*=\s*(?:JavaVersion\.VERSION_)?['\"]?([\d_.]+)", r"jvmToolchain\((\d+)\)"):
        match = re.search(pattern, text)
        if match:
            return match.group(1).replace("_", ".")
    return ""


def facts(root: Path) -> list[str]:
    parts = []
    text = ""
    if (root / "pom.xml").exists():
        text = read_text(root / "pom.xml")
        body = re.sub(r"<parent>.*?</parent>", "", text, flags=re.DOTALL)
        group = re.search(r"<groupId>([^<]+)</groupId>", body)
        artifact = re.search(r"<artifactId>([^<]+)</artifactId>", body)
        modules = re.findall(r"<module>([^<]+)</module>", text)
        parts.append("Maven" + (" (wrapper ./mvnw)" if (root / "mvnw").exists() else "")
                     + (f" {group.group(1)}:{artifact.group(1)}" if group and artifact else "")
                     + (f", modules {joined(modules, 6)}" if modules else ""))
    gradle = next((name for name in ("build.gradle.kts", "build.gradle") if (root / name).exists()), "")
    if gradle:
        text += read_text(root / gradle) + read_text(root / "settings.gradle.kts") + read_text(root / "settings.gradle")
        includes = re.findall(r"include\s*\(?\s*['\"]:?([\w:-]+)['\"]", text)
        parts.append(f"Gradle ({'Kotlin' if gradle.endswith('kts') else 'Groovy'} DSL"
                     + (", wrapper ./gradlew" if (root / "gradlew").exists() else ", no wrapper") + ")"
                     + (f", subprojects {joined(includes, 6)}" if includes else ""))
    if (root / "build.sbt").exists():
        text += read_text(root / "build.sbt")
        parts.append("sbt (Scala)")
    release = _java_release(text)
    if release:
        parts.append(f"Java release {release}")
    found = ["; ".join(parts) + "."] if parts else []
    libraries = [label for key, label in LIBRARIES if key in text]
    if any((root / sub / "AndroidManifest.xml").exists() for sub in ("src/main", "app/src/main")):
        libraries.append("Android manifest")
    if libraries:
        found.append(f"uses: {joined(dict.fromkeys(libraries), 10)}.")
    return found


RULES = (
    "Build and test with the project's wrapper (./mvnw, ./gradlew) when present, offline first (-o / --offline); "
    "keep the declared Java release; JUnit 5 tests under src/test; never edit generated sources.",
)

SEARCH = SearchSpec("java", "java", ("docs.oracle.com", "docs.spring.io", "kotlinlang.org", "docs.gradle.org"),
                    "maven")

PACK = make_pack("jvm", "Java / JVM", facts, RULES, search=SEARCH)
