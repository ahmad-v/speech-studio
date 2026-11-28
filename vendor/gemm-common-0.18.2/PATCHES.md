# Local patch provenance

This directory is the crates.io `gemm-common` 0.18.2 source (upstream Git
revision `a9d8ed36e51ba039ffe8cb2512925202612e19fd`, MIT licensed). The four
AArch64 half-precision assembly helpers `vmulq_f16`, `vaddq_f16`, `vfmaq_f16`,
and `vfmaq_laneq_f16` now declare `#[target_feature(enable = "neon,fp16")]`.
Their inline assembly already requires those optional instructions, but the
upstream functions lacked the annotations needed for stable Rust's assembler
feature validation.

The surrounding `gemm-f16` dispatch selects these kernels only after runtime
feature detection reports both NEON and FP16 support; targets without FP16 keep
using the existing NEON/scalar fallback. No global target CPU or feature flags
are enabled by this patch. Preserve this note and the upstream `LICENSE` when
redistributing the patched source or dependent binaries.
