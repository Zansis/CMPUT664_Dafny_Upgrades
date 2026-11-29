# CMPUT 664 — Dafny Repair Log

## 1. dafny-lang/libraries — ModInternals.dfy

File: src/NonlinearArithmetic/Internals/ModInternals.dfy
Commit: b486ff7faadbf306ed7e71386a2b0aeb1e38bd4d
Flags: --cores 1 --verification-time-limit 60 --disable-nonlinear-arithmetic

| Dafny | Change tested | Verified | Errors | Exit code | Evidence |
|---|---|---:|---:|---:|---|
| 4.9.0 | Original proof | — | 0 | — | Terminal output |
| 4.10.0 | Original proof | 39 | 4 | 4 | mod-4.10.0-before.log |
| 4.10.0 | Repaired the first assertion | 40 | 3 | 4 | mod-4.10.0-after-line97.log |
| 4.10.0 | Repaired all four assertions | 43 | 0 | 2 | Terminal output |

Repair: Kept the four assertions and added explicit multiplication lemma calls inside their proofs.
Result: All four assertions verified on 4.10.0. Warnings about forall parentheses in Mul.dfy still caused exit code 2.

## 2. dafny-lang/libraries — Power2.dfy

File: src/NonlinearArithmetic/Power2.dfy
Commit: b486ff7faadbf306ed7e71386a2b0aeb1e38bd4d
Flags: --cores 1 --verification-time-limit 60 --disable-nonlinear-arithmetic

| Dafny | Change tested | Verified | Errors | Exit code | Evidence |
|---|---|---:|---:|---:|---|
| 4.10.0 | Original proof | 9 | 0 | 2 | power2-4.10.0-before.log |
| 4.11.0 | Original proof | 8 | 1 | 4 | Terminal output |
| 4.11.0 | Added one lemma call for 2^64 | 8 | 2 | 4 | Terminal output |
| 4.11.0 | Added intermediate power calculations | 9 | 0 | 2 | power2-4.11.0-before.log (final run) |

Repair: Added intermediate powers and used LemmaPowAdds to prove the larger values in smaller steps.
Result: All postconditions verified on 4.11.0. Warnings still caused exit code 2.
Evidence note: The final run reused the 4.11.0 before-log filename.

## 3. Necried/RoaringBitmapsDafny — Utils.dfy

File: utils/Utils.dfy
Commit: 8d386b863353514e8d04263bd3dd9099b1f07469
Flags: --cores 1 --verification-time-limit 30

| Dafny | Change tested | Verified | Errors | Exit code | Evidence |
|---|---|---:|---:|---:|---|
| 4.10.0 | Split the tuple into typed top and bottom variables | 23 | 1 | 4 | Timestamped before log |
| 4.10.0 | Added explicit values for 2^16 and 2^32 | — | 0 | — | User-observed run |

Repair: Splitting the tuple showed that Dafny could not prove the quotient fit in nat16. The two assertions gave Dafny the numeric bounds needed for that proof.
Result: Zero verification errors reported on 4.10.0. The verified count and exit code still need to be copied from the final run. The repaired file has not yet been confirmed on 4.11.0.

### Utils.dfy — Dafny 4.11.0 final repair
Added proof hints for the 16-bit and 32-bit bounds in both chunk conversion functions.
Added a postcondition to Exp so Dafny could prove that both subset types contain zero.

Dafny program verifier finished with 24 verified, 0 errors
Exit code: 0
Evidence: roaring-utils-4.11.0-elem-from-chunks-20261125-130113.log
