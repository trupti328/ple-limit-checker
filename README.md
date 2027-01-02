# Limit Checker

An engineering agent for [Physical-Engineering's Last Exam](https://www.kaggle.com/competitions/physical-engineerings-last-exam), on Gemini Helium.

**The idea:** most lost points come from one missed hard limit, not from weak engineering. So the agent keeps a list of a task's hard limits, and plain code proves each one on the saved files before the task can end.

## How a task runs

1. **Open every file.** A program saves the text of every page, marks drawings and scans that need eyes, lists each document's number, revision and date, and pulls out the sentences that set rules. Documents and rules that share rare words with the question come first, and documents in several versions are listed side by side. This costs no tokens.
2. **Start from a map, not a manual.** The model gets one page: how work is judged, the steps, where things are, and a list of cards. A card is one page on a kind of engineering work, with the order to work in, the usual traps, the helpers and the checks. It opens the one or two that fit, then settles which document governs. What public codes ask is on reference pages, because a model recalls a code roughly and the test machine has no web. A program searches the documents for the words that call for a page, and names it to the solver and to the second engineer.
3. **List every limit, with its source.** Each limit names its document, clause and value, with a short quote. A program confirms that the quote is really there.
4. **Save a complete first version early,** then calculate with tested helpers and search the allowed options with code.
5. **Prove.** Check programs open the saved files, recompute the values, and pass or fail each limit. Each program is then run again with the deliverables hidden: a check that still passes proves nothing, and is refused. A limit that no program can test has to point to words that a program finds in the deliverable.
6. **Gate.** `finish` opens every file, archives included, and runs every check again. A limit that fails twice has to be worked out another way.
7. **Second look, answer hidden.** After the last improvement, a fresh conversation first works out the key results from the sources alone. Only then does it get the files and the summary, and it compares the two. Of the list it sees only the limits with no program behind them. It puts four questions to the files first, because these can overturn an answer: does each borrowed value belong to this item, is the result called not determined where nothing ties it, what did each earlier approval cover, and what does the adopted code ask besides the project's documents. On a written answer it has to settle each of the four with proof, a question that fails goes back as a problem that decides the answer, and at most three matters of detail go with it. A written answer also gets 20 smaller questions, such as whether the decision comes first and each figure stands beside its limit. The solver has to answer the same four before this look. The look has its own dollar limit, and one that ends early counts as no verdict, never as no problems.
8. **Undo, and say so.** If a later edit breaks a limit, the last version that passed is put back. Any limit still not shown to be met is named in the final message.

9. **Survive a fault.** When the model service stays down, the agent waits up to half an hour. If that does not help, it hands in the last saved work and says that it was cut short.

## What keeps the cost down

A stuck model repeats itself, and each repeat costs money. So the harness counts turns in a row that bring no new call and no new result: it warns after a few, and then ends the work on the best version there is. Running a program again after an edit does not count.

Full thinking effort goes to the plan and to repairs, a lower one to routine steps. Long results are shortened and kept in a file. Each task has a money limit, and paid practice runs go one at a time and stop before the total in `budget.json`. The marking model's calls count toward it too. Each of these is an environment setting in `submission.yaml`, so its effect can be measured.

## Files

| File | What it does |
| --- | --- |
| `harness.py` | The limit list, the gate, the second engineer and the undo |
| `tools/plan_run.py` | Practice only: the same harness on a personal subscription through its official Agent SDK. The entry never loads it |
| `knowledge/` | The map, the cards, the questions for written answers, and reference pages on what public codes ask (each names its edition and source): general engineering only, nothing from any task |
| `container/limitkit.py` | Engineering helpers and file checks that run inside the task container |
| `core.py`, `taskbridge.py` | Google's sample agent loop and protocol client, unchanged (Apache-2.0) |
| `tests/` | Free tests with a pretend model |
| `.github/workflows/` | Free tests on every push, and practice tasks on request |

## What is not here

The contest's practice data may not be published. So this repository holds no task files or run logs, and a practice run shows only its scores and the harness's own counters. The run's files leave the runner only in locked form, and only the entrant has the key (`tools/lock_results.py`). `tools/check_export.py` compares what a run would hand in with the task's own files, and clears only files whose content is this agent's own work. `tools/check_public.py` fails the build if practice data is ever committed.

## Scores

None yet. Practice results will be listed here with the model, judge, cost and number of runs.

## Licence and credit

Apache-2.0. `core.py` is `sample_submissions/custom-openai/serve.py` and `taskbridge.py` is `sample_submissions/taskbridge.py` from [google-research/ple](https://github.com/google-research/ple). Everything else was written for this entry, with the help of an AI coding assistant.
