# Vendor data integrity policy

T2 failed because `plat_gf61.ko` and `gt_gf61.ko` were zero bytes. r10 preserves the stable-base mechanism and packages the known-good five-file baseline and verifies size + SHA-256 during installation and immediately before radio startup. Use `slb-vendor-check` at any time. Re-running the current r10 installer repairs only mismatched files after backing them up.
