# Evaluation Feedback Template

Use this format for evaluation feedback that will be fed back to the Generator.

---

## Evaluation Report — Sprint {N}, Round {M}

**Score: {0.XX}**
**Result: {PASSED / FAILED}**

### Summary

{2-3 sentence high-level assessment of the implementation quality.}

### Criterion Results

| # | Criterion | Status | Finding | Severity |
|---|-----------|--------|---------|----------|
| 1 | {criterion text} | PASS/FAIL/PARTIAL | {specific finding with file:line} | critical/major/minor |
| 2 | {criterion text} | PASS/FAIL/PARTIAL | {specific finding} | critical/major/minor |

### Priority Fixes

{Ordered list of specific fixes the Generator should make, from most critical to least:}

1. **[CRITICAL]** {file:line} — {description of the bug} → {specific fix suggestion}
2. **[MAJOR]** {file:line} — {description} → {fix}
3. **[MINOR]** {file:line} — {description} → {fix}

### What Works

{Brief list of things that are correctly implemented}

- {feature/component}: {what's good about it}

### Dimension Scores

- Correctness (40%): {0.XX}
- Completeness (30%): {0.XX}
- Code Quality (15%): {0.XX}
- Integration (15%): {0.XX}
