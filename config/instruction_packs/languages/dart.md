---
name: lang-dart
description: Dart and Flutter projects (pub, analyzer, tests, widgets)
triggers: pubspec|\bpub\b|widget|stateful|stateless|riverpod|provider|\bbloc\b|null safety|hot reload
---
Procedure for Dart / Flutter work:
1. `dart pub get` / `flutter pub get` download (user's OK first); keep the SDK constraint of pubspec.yaml.
2. Verify with programs: lang_check action=lint (dart analyze / flutter analyze), action=format_check (dart format);
   tests with `dart test` / `flutter test` (one test: `--plain-name "name"`).
3. Sound null safety: no `!` to silence the analyzer; late only when initialisation is guaranteed.
4. Flutter: small widgets, const constructors, state management the project already uses (Provider, Riverpod, Bloc);
   no heavy work in build(); dispose controllers.
5. Asked to search online: solution_search (dart.dev, docs.flutter.dev, pub.dev, Stack Overflow, GitHub); verify with the tests.
