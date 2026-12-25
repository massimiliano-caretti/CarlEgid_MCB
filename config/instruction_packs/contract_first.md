---
name: contract_first
description: Contract first for non-trivial functions (inputs, outputs, invariants, edge cases), then code and tests
coding: true
triggers: edge cases?|corner cases?|casi limite|caso limite|cas limites?|grenzfäll|randfäll|casos? (límite|extremos?|limite)|граничн\w* случа|边界(情况|条件)|エッジケース|境界(値|条件)|robust|robust[oae]|robuste?|робаст|健壮|堅牢|design by contract|contract[- ]first|contratto della funzione|precondition|precondizion|postcondition|invariant|invariante|validate (the )?input|valida(re)? (l'|gli |i )?input|handle (all|every|invalid)|gestisci (tutti|ogni)|unit tests? for|bulletproof
---
Procedure for a non-trivial function (write it in this order):
1. Contract, as a docstring / comment above the function, BEFORE the body:
   - inputs with types and allowed ranges; output and its type; errors raised (which exception, when);
   - preconditions (what the caller guarantees) and invariants (what stays true: sorted, no duplicates, sum kept...);
   - edge cases and the decided behaviour for each: empty input, one element, duplicates, None / missing values,
     zero and negative numbers, huge values / long inputs, unicode and whitespace, wrong types.
2. Code that follows the contract: check the preconditions at the boundary (raise ValueError / TypeError with a clear
   message), not deep inside; no silent fallbacks that hide bad input.
3. Tests: one test per edge case of the contract plus the normal cases (pytest.mark.parametrize / a table of cases),
   and one test per documented error. Run them; when one fails, decide whether the code or the contract is wrong.
4. Keep the contract short (it costs reading time): only the facts a caller needs.
