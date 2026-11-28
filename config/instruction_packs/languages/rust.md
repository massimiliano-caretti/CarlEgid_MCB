---
name: lang-rust
description: Rust crates (cargo, Clippy, rustfmt, borrow checker, error handling, unsafe)
triggers: cargo|crate|clippy|rustfmt|borrow|lifetime|ownership|\btrait\b|\bimpl\b|unwrap|result<|option<|\basync\b.{0,20}tokio|tokio|serde|unsafe|\bmacro|rustup|cargo-audit|no_std
---
Procedure for Rust work:
1. cargo is the interface: lang_check action=build (cargo check --offline), action=lint (Clippy), action=format_check
   (cargo fmt --check); run_tests for `cargo test` (one test: `cargo test name`); new crates with `cargo add` only after
   the user's OK.
2. Borrow-checker errors: read the full compiler message and its suggestion; prefer restructuring ownership (borrow
   shorter, clone only small data, split structs) to adding Rc<RefCell<>> everywhere.
3. Errors: Result with `?`; thiserror for library error types, anyhow for applications when the project uses them;
   no unwrap() / expect() on paths that can fail outside tests and main.
4. unsafe only when unavoidable, the smallest block, with a `// SAFETY:` comment saying why it is sound.
5. Async: one runtime (the project's, usually tokio); no blocking calls inside async code (spawn_blocking).
6. Tests: unit tests in `#[cfg(test)] mod tests`, integration tests in tests/; doc tests for public examples.
7. Asked to search online: solution_search (docs.rs, doc.rust-lang.org, GitHub issues, users.rust-lang.org / Stack Overflow); verify
   with cargo test, cite it.
