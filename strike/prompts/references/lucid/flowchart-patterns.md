# Flowchart Patterns for Lucid

## Pattern: Request Flow / Happy Path

Best for: showing a single request journey through a system.

```
Key conventions:
- Strict left-to-right or top-to-bottom — NO bidirectional spaghetti
- Start with a trigger (user action, cron, event)
- End with a result (response, stored data, notification)
- Number each step: "1. Submit", "2. Validate", "3. Process"
- Max 8-10 steps per flow — split into sub-flows if longer
- Decision diamonds should have exactly 2 outputs: Yes/No or Success/Failure

Structure:
  [Trigger] → [Step 1] → [Step 2] → [Decision?] → Yes → [Step 3] → [Result]
                                         ↓
                                        No → [Error handling] → [End]
```

## Pattern: Multi-Phase Flow

Best for: showing a process with distinct phases (submit → process → complete).

```
Key conventions:
- Use swimlanes/containers for each phase
- Each phase has 3-5 steps max
- Show phase transitions as bold arrows between containers
- Label phase transitions with what triggers the next phase

Example:
  Phase 1: "Job Submission"
    [Create Job] → [Write State: QUEUED] → [Send to Queue]
  
  Phase 2: "Processing"
    [Poll Queue] → [Deserialize] → [Solve] → [Write Result]
  
  Phase 3: "Completion"
    [Check Status] → [Read Result] → [Save to DB]
```

## Pattern: Error / Retry Flow

Best for: showing failure handling, retries, and recovery.

```
Key conventions:
- Main happy path flows left-to-right
- Error paths branch downward
- Use red/orange for error paths
- Show retry loops as curved arrows back
- Include: max retries, timeout values, DLQ destination
- End every error path somewhere (DLQ, alert, manual review)
```

## Pattern: Polling / Async Status Check

Best for: showing async request + polling pattern.

```
Key conventions:
- Split into two parallel flows:
  Flow A (top): Submit → Queue → Process → Write Result
  Flow B (bottom): Poll Status → Read State → Return → [Loop or Complete]
- Show the shared state store (S3, DB) in the middle connecting both flows
- Use a timer/clock icon for polling interval
```

## Anti-Patterns to Avoid

| Anti-Pattern | Why It's Bad | Fix |
|-------------|-------------|-----|
| Bidirectional arrows everywhere | Unreadable spaghetti | Pick ONE direction per flow |
| 20+ steps in one flowchart | Too complex to follow | Split into phases/sub-flows |
| Mixing architecture + flow | Two different concerns | Separate diagrams |
| Labels like "TimefoldWorkOrderSchedulingService.createSchedulingJob()" | Way too long | "Create Job" |
| Decision diamond with 4+ outputs | Confusing | Chain decisions: binary only |
| Unlabeled arrows | Reader can't follow | Always label with action/data |
