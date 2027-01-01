# Limit Checker

An engineering agent for [Physical-Engineering's Last Exam](https://www.kaggle.com/competitions/physical-engineerings-last-exam), on Gemini Helium.

**The idea:** most lost points come from one missed hard limit, not from weak engineering. So the agent keeps a list of a task's hard limits, and plain code proves each one on the saved files before the task can end.

## How a task runs

1. **Map:** a program lists the project's files, the ones with the most requirements in them, and the ones that look replaced or cancelled. This costs no tokens.
2. **Solve:** the model works with a shell, file tools, page pictures and the task's own apps. It records every hard limit with its source.
3. **Prove:** each limit gets a small program that opens the saved deliverable, recalculates the value and passes or fails.
4. **Gate:** `finish` opens every file and runs every check again. Failures go back to the model.
5. **Second engineer:** a fresh conversation reads the sources and the files without seeing the list, and reports confirmed problems.
6. **Undo:** if a later edit breaks a limit, the last version that passed is put back.

## Files

| File | What it does |
| --- | --- |
| `harness.py` | The limit list, the gate, the second engineer and the undo |
| `container/limitkit.py` | Engineering helpers and file checks that run inside the task container |
| `core.py`, `taskbridge.py` | Google's sample agent loop and protocol client, unchanged (Apache-2.0) |
| `tests/` | Free tests with a pretend model |
| `.github/workflows/` | Free tests on every push, and practice tasks on request |

## Scores

None yet. Practice results will be listed here with the model, judge, cost and number of runs.

## Licence and credit

Apache-2.0. `core.py` is `sample_submissions/custom-openai/serve.py` and `taskbridge.py` is `sample_submissions/taskbridge.py` from [google-research/ple](https://github.com/google-research/ple).
