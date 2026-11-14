# One-order scoring speed

Measured with a stopwatch (time.perf_counter) on fixed-seed TEST orders. COLD is the first call including loading the model files (the operating system may already hold the files in memory). Target: warm 95th percentile under 1.0 second. Timings differ a little from run to run and from computer to computer.

| checkpoint | orders timed | cold (s) | warm median (s) | warm 95th percentile (s) | warm max (s) | p95 under target |
|---|---|---|---|---|---|---|
| A | 200 | 0.092 | 0.0664 | 0.0832 | 0.1001 | yes |
| B | 200 | 0.085 | 0.0678 | 0.0761 | 0.0858 | yes |
