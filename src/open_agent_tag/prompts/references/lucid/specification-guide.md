# Lucid Diagram Specification Guide

## Golden Rules

1. **Flat layout** — Keep everything on one plane. Avoid deeply nested swimlanes. One container max (e.g., "ECS Cluster") to show deployment boundary.
2. **Short labels** — 3-5 words max per shape. Put details in annotations/notes, not labels.
3. **Numbered flow** — Number steps sequentially on the arrows: "1) Trigger", "2) Build", "3) Send".
4. **Shape meaning** — Use diamonds for key routing/processing nodes (services, queues). Use rectangles for data objects, triggers, and stores.
5. **Annotations for context** — Add floating notes for non-obvious design decisions: "SQS provides durability + backpressure", "No direct HTTP between services".
6. **Limit nodes** — Max 10-12 main shapes. Show data objects (request payloads, state files) as small separate shapes connected to their producers.

## How to Specify a Diagram for Lucid

When calling `lucid_create_diagram_from_specification`, describe the diagram like this:

### Good Specification (produces clean output):

```
Create an architecture and flow diagram titled "ECS-to-ECS Solver Flow: Resident ↔ Timefold (SQS + S3)"

Layout: left-to-right, flat (no nested swimlanes)

Container: "ECS Cluster (private subnet)" — wraps resident-service, SQS queue, and timefold-solver-service

Main components (left to right):
- Temporal Server (blue rectangle, far left, outside the container)
- resident-service (ECS Task) (diamond shape, inside container)
- Amazon SQS Queue: solver-jobs (diamond shape, inside container) — annotate "Visibility timeout 3 min"
- timefold-solver-service (ECS Task) (diamond shape, inside container)
- Amazon S3: backend-solver-jobs/solver-jobs/{jobId}/state.json (diamond shape, right side)
- state.json (small blue rectangle, connected to S3 with "contains")

Data objects (small blue rectangles):
- SolveRequest (below resident-service) — connected with "produces"
- jobId (below SolveRequest) — connected with "produces" 
- Postgres Existing DB (below, far left) — connected from resident-service with "9) Persist solution"

Flow (numbered on arrows):
1) Temporal Server → resident-service: "1) Trigger ScheduleWorkOrderActivities()"
2) resident-service → S3: "3) Put QUEUED state.json"
3) resident-service → SQS: "4) Send message (jobId, tenantId, solveRequest)"
4) SQS → timefold-solver-service: "5) Long-poll receive"
5) timefold-solver-service → S3: "6) Update SOLVING_ACTIVE + score (state.json)"
6) timefold-solver-service → S3: "7) Write final COMPLETED/FAILED + solution (state.json), Delete SQS message"
7) resident-service → S3: "8) Poll every ~5s, Get status/solution"
8) resident-service → Temporal Server: "9) Complete Temporal activity"

Failure path:
- SQS → Amazon SQS DLQ solver-jobs-dlq: "DLQ after 3 receives"

Annotations (floating text notes):
- Near SQS: "SQS provides durability + backpressure"
- Near top: "No direct HTTP/gRPC between services"
- Near bottom: "S3 is shared state store"
```

### Bad Specification (produces messy output):

```
Create a comprehensive architecture diagram with 4 swimlanes showing:
- Flow 1: Job Submission with all internal method calls
- Flow 2: Solver Picks Up and Solves  
- Flow 3: Status Polling
- Flow 4: Retrieve Solution
Include all class names like TimefoldWorkOrderSchedulingService and SolverJobClient...
```

Why this is bad:
- 4 swimlanes = most will be empty or cramped
- Full class names = labels overflow
- Mixing 4 separate flows = spaghetti arrows
- No numbered sequence = reader can't follow the order

## Splitting vs Single Diagram

**Use ONE diagram when:**
- The system has 6-10 components
- There's one primary flow with minor branches
- Everything fits left-to-right without overlapping

**Split into multiple diagrams when:**
- There are 3+ completely independent flows (e.g., read path vs write path vs admin path)
- The system has 15+ components
- There's a separate state machine that deserves its own view

When splitting, create each as a separate `lucid_create_diagram_from_specification` call.

## Shape Conventions

| Shape | Use For | Examples |
|-------|---------|---------|
| Diamond | Key services, queues, processing nodes | resident-service, SQS Queue, S3 Bucket |
| Rectangle (blue) | Data objects, triggers, stores | Temporal Server, Postgres DB, SolveRequest, state.json |
| Small rectangle | Payload/schema objects | jobId, SolveRequest |
| Container (border only) | Deployment boundary | ECS Cluster, VPC, Private Subnet |

## Arrow Label Conventions

| Good | Bad |
|------|-----|
| "1) Trigger" | "Step 1: The Temporal workflow triggers the ScheduleWorkOrderActivities" |
| "Send message" | "SolverJobClient sends an SQS message containing jobId and solveRequest" |
| "Poll every ~5s" | "The resident-service polls S3 every approximately 5 seconds to check status" |
| "DLQ after 3 receives" | "After 3 failed receive attempts the message goes to dead letter queue" |
