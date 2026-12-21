# P-20 plan — Arabic number words in the grounding rule

Status: in progress (2026-12-21). Builds on P-19 PR-B ([p19-plan.md](p19-plan.md), the numbers
rule). Closes F-133 (Medium). Synthetic data only; local development only. Branch
`feat/p20-number-words` from `main`; no dependency, no migration, no API change.

## Problem

The chat drops a sentence when a number in it appears in no tool result or cited passage
(`CitationStream._grounded`, `numbers_in`). Only digits were compared: «خمسون ألف ريال» or
«عقدان» passed unchecked, so an invented amount or count written in words reached the user.

## Rule

`numbers_in` reads number words as numbers, on both sides of the comparison (the answer, and the
tool results and passages it is compared with). A sentence whose number, digits or words, is in
none of them is dropped like any other ungrounded number. Nothing else changes: the `done` count,
the no-information fallback and the SSE events stay as they are.

## Normalization (`src/lease_rag/chat/number_words.py`, pure, no I/O)

1. Letters: diacritics and tatweel removed; أ إ آ → ا; ى → ي; ة → ه (on a copy used only to find
   numbers).
2. Words, masculine and feminine, nominative and oblique, with the accusative alif:
   - units 1–9 (واحد/واحدة, اثنان/اثنين/اثنتان/اثنتين, ثلاث/ثلاثة … تسع/تسعة);
   - 10 (عشر/عشرة) and teens: a unit followed by عشر/عشرة (أحد عشر, اثنا عشر, ثلاثة عشر);
     «أحد/إحدى» counts only before عشر/عشرة (alone it means "one of", not a number);
   - tens 20–90 (عشرون/عشرين … تسعون/تسعين);
   - hundreds: مئة/مائة, مئتان/مائتان/مئتين/مائتين, ثلاثمئة … تسعمائة, and «ثلاث مئة»;
   - scales: ألف/ألفا/آلاف, ألفان/ألفين, مليون/مليونا/ملايين, مليونان/مليونين;
   - duals of counted nouns read as 2: عقدان/عقدين, سنتان/سنتين, شهران/شهرين,
     دفعتان/دفعتين, وحدتان/وحدتين, ريالان/ريالين.
3. Combinations joined by «و» (attached or spaced): «مئة وعشرون ألفاً» → 120000,
   «ثلاثة آلاف وخمسمائة» → 3500, «واحد وعشرون» → 21. Standard accumulation: units, tens and
   hundreds add; a scale multiplies what came before it (or 1) and closes that part.
4. Digits with a scale word («48 ألف», «٤٨ ألف», «1.2 مليون») keep the existing digit rule; the
   word reader leaves a scale word that follows digits to it.
5. Prefixes ب ل ك before the first word of a number («بخمسين ألف») are read.

## Tests

- Unit (`tests/unit/test_number_words.py`): the forms above; «خمسون ألف» = 50000;
  «مئة وعشرون ألفاً» = 120000; أحد عشر = 11; اثنا عشر = 12; ثلاثمائة = 300; «ثلاث مئة» = 300;
  feminine/masculine and case forms; «48 ألف» = 48000; «أحد العقود» is not a number.
- Grounding (`tests/unit/test_chat_tools.py`, CitationStream): invented «خمسون ألف ريال» is dropped;
  «عقدان» passes with a count of 2 and is dropped with a count of 3; «مئة وعشرون ألفاً» passes
  with a tool result of 120000.
- Live eval rerun (`tests/db/test_chat_agent_eval_live.py`) when the provider quota allows.

## Limits

Ordinals (الأول، الثاني …) are not numbers here; fractions in words (نصف، ربع) are not read.
Recorded in HANDOFF if they matter in the eval.
