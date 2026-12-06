# Event catalog

Events describe facts that have already happened. Services publish them
through RabbitMQ so other services can react without sharing databases.

A gRPC call asks another service to do something or return information.
An event announces a completed change.

## Common event envelope

Every event contains:

- event_id: unique identifier for deduplication
- event_type: event name, such as member.updated
- schema_version: version of the event payload format; initially 1
- occurred_at: UTC timestamp of the change
- producer: service that published the event
- correlation_id: connects the originating request, events and agent runs
- actor_member_id: initiating member or bot, when applicable
  May be absent for system actions
- aggregate_id: ID of the entity whose change produced the event
- aggregate_version: increasing version of that entity
- payload: event-specific data

schema_version describes the message format
aggregate_version describes the version of the changed entity

## Delivery and processing rules

- Services save domain changes and an outbox entry in one database
  transaction. An outbox publisher sends committed events to RabbitMQ.
- Delivery is at least once: consumers may receive duplicates.
- Each consumer records processed event_ids and handles duplicates safely.
- Consumers acknowledge messages only after successful processing.
- Temporary failures are retried with backoff.
- Repeated failures go to a dead-letter queue for investigation and replay.
- Each consuming service has its own durable queue so every intended
  consumer receives the event.
- Do not assume events always arrive in order.
- Member caches apply only snapshots with a newer member_version.
- Other consumers use entity versions and operation IDs to avoid
  repeating side effects or applying stale state.
- Passwords, OTPs, access tokens and PATs never appear in event payloads.
- Sensitive events are routed only to authorized consumers.
- Event processing and failures are logged with the correlation_id.

## Identity events

### member.created

- Producer: Identity.
- Trigger: A usable member account has been established.
- Consumers: Tracker and Chat.
- Payload:
  - member_id
  - display_name
  - avatar_url
  - active
  - member_version
- Consumer behavior:
  - Create the local member display-cache entry.
  - Do not automatically grant project membership or channel access.

### member.updated

- Producer: Identity.
- Trigger: Shared member information changes, including reactivation.
- Consumers: Tracker and Chat.
- Payload:
  - member_id
  - display_name
  - avatar_url
  - active
  - member_version
- Consumer behavior:
  - Update the local cache if member_version is newer.
  - Use the full snapshot so consumers do not need to apply partial patches.
  - Reactivation does not automatically restore removed project roles.

### member.deactivated

- Producer: Identity.
- Trigger: An authorized Admin deactivates a member.
- Consumers: Tracker, Chat and AI/MCP.
- Payload:
  - member_id
  - display_name
  - avatar_url
  - active: false
  - member_version
  - deactivated_at
- Consumer behavior:
  - Tracker updates its cache, flags open assignments for reassignment
    and notifies project Mentors.
  - Chat updates its cache and prevents further participation by the
    deactivated member once the event is applied.
  - AI/MCP invalidates any cached authorization for the member.
  - Preserve historical messages, comments and activity.
  - Never automatically select a replacement assignee.
- Consistency:
  - Propagation is asynchronous.
  - Services also enforce token expiry and their authorization rules.

### member.roles_updated

- Producer: Identity.
- Trigger: Platform-wide Admin access is granted or revoked.
- Consumers: API Gateway, Tracker, Chat and AI/MCP.
- Payload:
  - member_id
  - has_admin_access
  - authorization_version
- Consumer behavior:
  - Invalidate cached role decisions.
  - Reject older role updates using authorization_version.
  - Do not grant project Mentor/Developer membership from this event.
- Note:
  - Project-specific role grants are handled by
    project.membership_changed.
  - Issued tokens do not change automatically; privileged operations
    must account for role revocation rather than trusting stale claims.

## Project events

### project.created

- Producer: Tracker.
- Trigger: An Admin creates a project.
- Consumers: Chat.
- Payload:
  - project_id
  - project_key
  - name
  - lead_member_id
  - status
  - project_version
- Consumer behavior:
  - Ensure a project channel exists.
  - Channel creation is idempotent and does not itself grant access.
  - Resolve access using current Tracker memberships.

### project.updated

- Producer: Tracker.
- Trigger: Project details, lead or status change.
- Consumers: Chat and AI/Agents.
- Payload:
  - project_id
  - project_key
  - name
  - lead_member_id
  - status
  - changed_fields
  - project_version
- Consumer behavior:
  - Chat updates the project room's display information.
  - Archived project rooms become read-only in this initial design.
  - AI/Agents skips scheduled work for archived projects.
  - Reactivation restores activity subject to current permissions.

### project.membership_changed

- Producer: Tracker.
- Trigger: A member's project roles are added, changed or removed.
- Consumers: Chat, Identity and AI/MCP.
- Payload:
  - project_id
  - member_id
  - roles: Mentor, Developer, both, or an empty list for removal
  - membership_version
- Consumer behavior:
  - Chat updates access to project rooms and related task threads.
  - Identity updates any project-role projection used for token issuance
    or mentor eligibility.
  - AI/MCP invalidates cached project-permission decisions.
- Rules:
  - Tracker remains the authoritative owner of project membership.
  - An empty roles list represents removal; retain its version so an
    older event cannot accidentally restore membership.
  - Tracker flags affected open assignments when Developer access
    is removed. A human chooses any replacement assignee.

## Task events

### task.created

- Producer: Tracker.
- Trigger: A task is successfully created.
- Consumers: AI/Agents and Chat.
- Payload:
  - task_id
  - task_key
  - project_id
  - created_by_member_id
  - task_version
- Consumer behavior:
  - AI/Agents fetches the task through authorized gRPC calls.
  - The triage agent suggests type, priority and labels in an
    internal comment.
  - The triage agent never assigns a developer.
  - Chat ensures a task thread exists, immediately or lazily when opened.
- Rules:
  - Run triage once per task-created event.
  - Use stable request IDs for downstream writes to avoid duplicate comments.

### task.updated

- Producer: Tracker.
- Trigger: Task fields, checklist items or dependencies change.
- Consumers: Chat and relevant AI/Agents consumers.
- Payload:
  - task_id
  - task_key
  - project_id
  - changed_fields
  - task_version
- Consumer behavior:
  - Chat refreshes linked task summaries when needed.
  - Agents fetch current permitted details before acting.
- Rules:
  - Do not include internal comment text or unrestricted task content.
  - A generic update does not trigger another triage run.
  - An agent must not repeatedly react to its own changes.
  - Assignment, review submission and approval use their dedicated events.

### task.handed_off

- Producer: Tracker.
- Trigger: A human Mentor or Admin assigns or reassigns a task.
- Consumers: Tracker's in-app notification worker and Chat.
- Payload:
  - handoff_id
  - task_id
  - task_key
  - project_id
  - assigned_by_member_id
  - previous_assignee_member_id: optional
  - assigned_to_member_id
  - task_version
- Consumer behavior:
  - The notification worker alerts the assigned developer.
  - Chat refreshes linked task information.
  - Handoff details are fetched through authorized Tracker calls.
- Rules:
  - The handoff note and timeline entry are already stored by Tracker.
  - Do not create a second handoff when consuming this event.
  - Deduplicate notifications using event_id and recipient.
  - The assigned member was selected by a human, not an agent.

### task.comment_added

- Producer: Tracker.
- Trigger: A comment is added to a task.
- Consumers: Tracker's in-app notification worker.
- Payload:
  - comment_id
  - task_id
  - task_key
  - project_id
  - author_member_id
  - visibility: public or internal
  - mentioned_member_ids
- Consumer behavior:
  - Notify permitted mentioned members and relevant participants.
  - Check current access before delivering notification content.
- Rules:
  - Do not publish the comment body in the event.
  - Internal comments must not be exposed through notifications,
    project chat or standup summaries.
  - Public means visible to authorized task viewers, not everyone.

### task.submitted_for_review

- Producer: Tracker.
- Trigger: An authorized user submits a task for review.
- Consumer: GitHub integration worker.
- Payload:
  - submission_id
  - task_id
  - task_key
  - project_id
  - pull_request_id
  - github_repo
  - pr_number
  - head_sha
  - submitted_by_member_id
  - task_version
- Consumer behavior:
  - Recheck that the submission is still current.
  - Use the GitHub App to mark the PR ready for review.
  - Ensure the GitHub Actions review workflow is triggered once
    for the submission and commit.
  - Record failures and retry temporary integration errors.
- Rules:
  - Handle a PR that is already ready without assuming another
    ready-for-review event will be emitted.
  - CI and Claude review execute in GitHub Actions.
  - Claude reviews the diff against Forge's acceptance criteria.
  - Claude cannot approve or merge.

### task.pull_request_linked

- Producer: Tracker.
- Trigger: A verified GitHub integration links a PR to a task.
- Consumers: Tracker's notification worker and Chat.
- Payload:
  - task_id
  - task_key
  - project_id
  - pull_request_id
  - github_repo
  - pr_number
  - url
  - head_sha
- Consumer behavior:
  - Notify permitted task participants where appropriate.
  - Refresh linked task summaries.
- Rules:
  - Tracker already recorded the PR link in its timeline.
  - Do not recreate the timeline entry in the consumer.

### task.review_result_recorded

- Producer: Tracker.
- Trigger: Verified GitHub results are saved through RecordReviewResult.
- Consumers: Tracker's notification worker.
- Payload:
  - result_id
  - task_id
  - task_key
  - project_id
  - pull_request_id
  - head_sha
  - kind: CI or Claude review
  - status
  - url
- Consumer behavior:
  - Notify the assignee and reviewer.
  - Link them to the task's stored result and timeline.
- Rules:
  - Results belong to a particular commit SHA.
  - A result for an older commit must not replace the current result.
  - Receiving a passing result never automatically approves the task.

### task.approved

- Producer: Tracker.
- Trigger: A human Mentor or Admin approves a reviewed task.
- Consumers: Tracker's notification worker, Chat and optionally
  the GitHub integration worker.
- Payload:
  - approval_id
  - task_id
  - task_key
  - project_id
  - approved_by_member_id
  - pull_request_id
  - approved_head_sha
  - status: Done
  - task_version
- Consumer behavior:
  - Notify the assignee.
  - Chat refreshes linked task status.
  - If configured, the GitHub integration records a PR approval
    corresponding to the human decision.
- Rules:
  - Verify the approved commit before any GitHub action.
  - Do not automatically merge the PR.
  - Bots cannot originate human approval.

## Events versus WebSocket messages

Chat delivers new messages, typing indicators, presence and unread-count
updates to authorized clients through WebSockets.

These are not automatically RabbitMQ domain events. The initial design
does not require chat.message_sent or typing events on RabbitMQ.

Chat persists a message before broadcasting it. Reconnecting clients
can retrieve missed messages from channel history.

## Scheduled agents

Standup and nudge agents are triggered by a scheduler rather than by
an invented domain event.

- Standup reads authorized project activity for a defined time window
  and posts a summary to the project channel.
- Nudge finds stale, overdue or blocked tasks and sends an appropriate
  reminder or comment.
- Each scheduled run has a stable run identifier to prevent duplicates.
- Agents use scoped bot identities.
- Agent runs and tool calls are audited through RecordAgentRun.
- Agents never select assignees, approve work or merge pull requests.

## Recovery and cache initialization

- Tracker and Chat consume durable member-event queues.
- On a cache miss, they may call IdentityService.GetMember.
- If Identity is unavailable, existing cached records remain usable.
- Operations requiring fresh validation fail temporarily rather than
  accepting an unverified member.
- A fresh deployment must either seed member events or perform an
  authorized initial member synchronization.
- Lost or expired event history requires a reconciliation process;
  RabbitMQ alone is not assumed to be a permanent event archive.

## Implementation ownership

For the initial implementation:

- Tracker owns in-app notification records and their processing worker.
- Tracker also hosts the GitHub integration worker.
- These workers may run as separate processes from the same service codebase.
- AI/Agents owns scheduled agent execution, but stores no domain database.
- Chat owns persisted messages and WebSocket delivery.

These are implementation choices, not additional mandatory microservices.