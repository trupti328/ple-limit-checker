# Limit Checker

An engineering agent for [Physical-Engineering's Last Exam](https://www.kaggle.com/competitions/physical-engineerings-last-exam), on Gemini Helium.

**The idea:** most lost points come from one missed hard limit, not from weak engineering. So the agent keeps a list of a task's hard limits, and plain code proves each one on the saved files before the task can end.

## How a task runs

1. **Open every file.** A program saves the text of every page, marks drawings and scans that need eyes, lists each document's number, revision and date, and pulls out the sentences that set rules. This costs no tokens.
2. **Decide which papers count.** The model reads the request and that list, and settles which document governs.
3. **List every limit, with its source.** Each limit names its document, clause and value, with a short quote. A program confirms that the quote is really there.
4. **Save a complete first version early,** then calculate with tested helpers and search the allowed options with code.
5. **Prove.** Check programs open the saved files, recompute the values, and pass or fail each limit. Each program is then run again with the deliverables hidden: a check that still passes proves nothing, and is refused. A limit that no program can test has to point to words that a program finds in the deliverable.
6. **Gate.** `finish` opens every file, archives included, and runs every check again. A limit that fails twice has to be worked out another way.
7. **Second look.** After the last improvement, a fresh conversation reads the sources and the final files. It sees none of the list except the limits with no program behind them. It has its own dollar limit, and a look that ends early counts as no verdict, never as no problems.
8. **Undo, and say so.** If a later edit breaks a limit, the last version that passed is put back. Any limit still not shown to be met is named in the final message.

## What keeps the cost down

Full thinking effort goes to the plan and to repairs, a lower one to routine steps. Long results are shortened and kept in a file. Each task has a money limit, and paid practice runs go one at a time and stop before the total in `budget.json`. The marking model's calls count toward it too. Each of these is an environment setting in `submission.yaml`, so its effect can be measured.

## Files

| File | What it does |
| --- | --- |
| `harness.py` | The limit list, the gate, the second engineer and the undo |
| `container/limitkit.py` | Engineering helpers and file checks that run inside the task container |
| `core.py`, `taskbridge.py` | Google's sample agent loop and protocol client, unchanged (Apache-2.0) |
| `tests/` | Free tests with a pretend model |
| `.github/workflows/` | Free tests on every push, and practice tasks on request |

## What is not here

The contest's practice data may not be published. So this repository holds no task files or run logs, and a practice run shows only its scores and the harness's own counters. Nothing else leaves the runner. `tools/check_export.py` compares what a run would hand in with the task's own files. `tools/check_public.py` fails the build if practice data is ever committed.

## Scores

None yet. Practice results will be listed here with the model, judge, cost and number of runs.

## Licence and credit

Apache-2.0. `core.py` is `sample_submissions/custom-openai/serve.py` and `taskbridge.py` is `sample_submissions/taskbridge.py` from [google-research/ple](https://github.com/google-research/ple). Everything else was written for this entry, with the help of an AI coding assistant.
