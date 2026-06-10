# Context Handoff Template

This template structures the context passed between agents at transition points.

---

## Handoff: {From Agent} → {To Agent}

**Timestamp:** {ISO timestamp}
**State:** {current harness state}
**Sprint:** {current sprint number} of {total sprints}
**Round:** {current round number}

### What Was Done

{Summary of the previous agent's work}

- {Action 1}
- {Action 2}

### Current State

**Files Created/Modified:**
- {file1.py} — {description}
- {file2.py} — {description}

**Test Results:** {passed/failed/not run}

### What Needs To Happen Next

{Specific instructions for the next agent}

1. {Priority action 1}
2. {Priority action 2}

### Known Issues

- {Issue 1}
- {Issue 2}

### Evaluator Feedback (if applicable)

{Feedback from the most recent evaluation round}

**Score:** {0.XX}
**Key Findings:**
- {Finding 1}
- {Finding 2}
