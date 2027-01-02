# Specifications, registers and compliance matrices
Use when: writing or checking a specification, a requirements register, a compliance matrix, a submittal review or a procurement document.

Order of work
1. Settle the order of precedence and list the source documents with revision and date.
2. Go through the sources from first page to last, and give each sentence with shall, must, minimum, maximum, not less than or only its own row. Tables, notes, drawings and addenda count too.
3. For each row: id, requirement in the source's words, document, clause, value, unit, what it applies to, how it is shown to be met, status.
4. Compare the offered or designed value with the required one in the same unit and at the same conditions.
5. Where two sources differ, show both, say which governs and why, and raise the question if the contract does not settle it.
6. Write requirements that can be tested: one per sentence, a number with a tolerance, the standard with its edition, and how it is verified.

Helpers
limits() gives the recorded limits for writing a register. {box}/rules.txt is a first pass, not the whole list: it misses tables and drawings.

Traps
- A requirement met in the design but not listed is marked as missed. Completeness counts.
- Several requirements put in one row, so that half of it is lost.
- "Or equal" accepted without comparing each listed property.
- A standard quoted from memory, or in another edition than the project's.
- A catalogue value at other conditions: temperature, altitude, voltage, duty.
- An addendum that changes one line of a table and leaves the rest in force.
- Brand names or sizes that shut out products the task wants allowed.

Check before finish
Count the rule sentences in each governing document against the rows that cite it, and explain each difference. Every row has a source, a value and a status, and no two rows disagree.
