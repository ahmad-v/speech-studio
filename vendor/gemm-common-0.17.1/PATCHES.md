# Local patch provenance

This directory is the crates.io `gemm-common` 0.17.1 source from upstream
revision `8f52cc1ae3569000d753369a7e61c97bc1f4ae2a`, MIT licensed. The four
AArch64 half-precision assembly helpers `vmulq_f16`, `vaddq_f16`, `vfmaq_f16`,
and `vfmaq_laneq_f16` now declare `#[target_feature(enable = "neon,fp16")]`.
Their inline assembly requires those optional instructions, but the upstream
functions lacked the annotations needed for stable Rust's assembler feature
validation. Runtime dispatch retains its existing NEON+FP16 feature checks and
fallback, so this does not assume FP16 support for all ARM64 CPUs or change
global target flags. Preserve this note and the upstream `LICENSE` when
redistributing the patched source or dependent binaries.
