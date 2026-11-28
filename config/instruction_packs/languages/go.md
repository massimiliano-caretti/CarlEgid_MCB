---
name: lang-go
description: Go modules (go test, vet, golangci-lint, gofmt, Delve, concurrency)
triggers: go\.mod|go test|go vet|golangci|gofmt|goroutine|channel|\bctx\b|context\.context|\bdelve\b|\bdlv\b|race|govulncheck|go generate|interface\{\}|generics
---
Procedure for Go work:
1. Modules: the go directive of go.mod is the language version; `go mod tidy` / `go get` download (user's OK first).
2. Verify with programs: lang_check action=build (go build ./...), action=lint (golangci-lint, else go vet),
   action=format_check (gofmt -l); run_tests for `go test ./...` (one test: `go test ./pkg -run TestName`); data races:
   `go test -race`.
3. Errors: return them, wrap with context (`fmt.Errorf("load %s: %w", name, err)`), check with errors.Is / errors.As;
   no panic for expected failures.
4. Tests: table-driven with t.Run subtests, t.Helper in helpers, testdata/ for fixtures, no sleeps (use channels /
   contexts).
5. Concurrency: every goroutine has an owner and an exit (context cancellation, closed channel); protect shared state
   with a mutex or confine it; sync.WaitGroup / errgroup to wait.
6. Interfaces small and defined where they are used; accept interfaces, return concrete types.
7. Debugging: Delve (`dlv test ./pkg -- -test.run TestName`) when installed.
8. Asked to search online: solution_search (pkg.go.dev, go.dev, GitHub issues, Stack Overflow); verify with go test, cite the source.
