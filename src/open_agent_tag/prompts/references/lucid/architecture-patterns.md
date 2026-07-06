# Architecture Diagram Patterns for Lucid

## Pattern: Service Architecture

Best for: showing microservices, their data stores, and communication paths.

```
Specification approach:
- Each service = rectangle with service name
- Each data store = cylinder (DB) or barrel (queue/bucket)
- Group by deployment boundary (cluster, VPC, region)
- Show sync connections as solid arrows
- Show async connections as dashed arrows
- Label arrows with protocol/method, not full descriptions

Example specification:
Title: "Order Service Architecture"
Layout: left-to-right

Nodes:
- client: "Client" (rectangle)
- gateway: "API Gateway" (rectangle)
- order-svc: "Order Service" (rectangle)
- payment-svc: "Payment Service" (rectangle)
- order-db: "Orders DB" (cylinder)
- queue: "Event Queue" (barrel)
- notif-svc: "Notification Service" (rectangle)

Groups:
- "Backend Services": order-svc, payment-svc, notif-svc
- "Data Layer": order-db, queue

Connections:
- client -> gateway: "HTTPS"
- gateway -> order-svc: "REST"
- order-svc -> order-db: "SQL"
- order-svc -> queue: "publish"
- queue -> notif-svc: "consume"
- order-svc -> payment-svc: "gRPC"
```

## Pattern: AWS Infrastructure

Best for: showing cloud resources and their relationships.

```
Key conventions:
- Use official AWS service names: "SQS Queue", "S3 Bucket", "ECS Cluster"
- Group by: VPC > Subnet > Service
- Color coding: compute=blue, storage=green, networking=orange
- Show IAM/security boundaries as dashed containers
- Include key config: instance type, queue name, bucket name as subtitles
```

## Pattern: Event-Driven / Async Flow

Best for: showing message-based architectures (SQS, Kafka, etc.)

```
Key conventions:
- Producers on the left, queues in the middle, consumers on the right
- Show DLQ as a separate node connected to the main queue
- Label messages with their type/schema, not full payload
- Show retry/failure paths as dashed red arrows
- Include key config: visibility timeout, max retries as annotations
```

## Pattern: Temporal / Workflow Orchestration

Best for: showing workflow engines driving service interactions.

```
Key conventions:
- Temporal/workflow engine at the top or left (it's the orchestrator)
- Activities as rectangles connected from the workflow
- Show the activity → service → data store chain for each step
- Number activities in execution order
- Group activities by phase: "Submit Phase", "Processing Phase", "Completion Phase"
```
