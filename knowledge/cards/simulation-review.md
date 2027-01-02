# Simulation set-up, mesh and convergence
Use when: judging or preparing a numerical model, such as CFD, fire, structural, thermal or power-flow, or reading its logs and results.

Order of work
1. Say what decision the model serves and which output decides it: a peak, a time, an average, a margin.
2. Check the input against the design basis: geometry, units, material, loads, boundaries, start state, duration, and version of the program.
3. Resolution: compare cell size with the length that matters (flame, jet, boundary layer, crack, wave). Work the ratio out for each zone, with the smallest important feature.
4. Convergence: residuals, balances of mass and energy, and the output itself no longer changing. All three, over the time that matters. Read the log for warnings, limiters, clipped values, time-step cuts and restarts.
5. Independence: at least three meshes or steps when a claim is made, with the same everything else. Use the deciding output, not one that changes little.
6. Validation: a hand calculation, a test or a known case in the same range.
7. Say what the results support, what they do not, and the smallest extra run that would settle it, with its cost in time.

Helpers
fire_diameter, puffing_hz, reynolds, friction, beam_udl, air_enthalpy, interpolate.

Traps
- A run that ended is not a run that converged. Nor is a smooth picture.
- Residuals that fall, while the balance does not close or the output still drifts.
- A rule of thumb used outside its range, or the ratio taken for another source size than the one modelled.
- Averages taken over the start-up period.
- Results compared at different times, heights or units.
- Inputs changed between runs besides the one under study.
- A conservative claim where the assumption is in truth not on the safe side.

Check before finish
Recompute every ratio from the input file and the log, with the line quoted. Name the run, its date and its input file for each result.
