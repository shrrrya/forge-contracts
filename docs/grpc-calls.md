# gRPC calls

## Common conventions

- IDs are strings. Human-readable task keys, such as CHK-142,
  are distinct from internal task IDs
- Authentication tokens and correlation IDs travel in gRPC metadata
- Each receiving service enforces authorization
- Actor IDs come from the authenticated identity, never a caller-supplied
  field pretending to identify the actor
- List operations use page_size and page_token and return next_page_token
  Default page_size is 25; maximum is 100
- Mutations accept request_id for safe retries. Repeating the same ID
  with identical input returns the original result without repeating
  side effects. Reusing it with different input is invalid
- Update operations accept expected_version to prevent silently
  overwriting another user's changes
- Database changes and their activity records are saved atomically
  Events are reliably published after commit, using a transactional outbox
- Consumers deduplicate events using event_id
- Internal comments and restricted activity are filtered according
  to the caller's permissions, including in search results

### Common errors

- INVALID_ARGUMENT: invalid or missing input
- UNAUTHENTICATED: missing, invalid or expired authentication
- PERMISSION_DENIED: insufficient permissions
- NOT_FOUND: requested resource does not exist
- FAILED_PRECONDITION: current resource state prevents the operation
- ABORTED: expected_version does not match the current version
- UNAVAILABLE: service or a required dependency is temporarily unavailable

Each operation uses the errors relevant to it

## IdentityService.GetMember

- Purpose: to get the member's shared info from Identity
- Called by: Tracker, Chat and API Gateway when member info is needed
- Request: GetMemberRequest containing member_id
- Response: GetMemberResponse containing a Member with member_id, display_name, avatar_url, active and member_version
- Errors:
  - INVALID_ARGUMENT: member_id is empty or has an invalid format
  - NOT_FOUND: no member exists with that ID
  - UNAVAILABLE: Identity cannot be reached or is temporarily unavailable
- Deactivated members: returned normally with active= false 
- Cache behaviour: Tracker and Chat use cached info for ordinary display reads instead of calling Identity on every request 

## TrackerService.GetTask

- Purpose: retrieve a task’s details for the task page, MCP tools
  or an authorized agent
- Called by: API Gateway and AI/MCP service
- Request: GetTaskRequest containing task_id, the task’s internal ID
- Response: GetTaskResponse containing:
  - Task ID, human-readable key, title and description
  - Acceptance criteria, status, priority and type
  - Project ID, milestone ID, labels, due date and estimate
  - Assignee and reviewer member IDs
  - Checklist items and task dependencies
  - Handoff information
  - Comments the caller is permitted to view
  - Activity timeline, linked pull requests and review results
- Authentication: The caller’s token is passed in gRPC metadata,
  not as a field in GetTaskRequest
- Authorization: Tracker checks the caller’s access to the task’s
  project. Internal comments and restricted activity are returned
  only when the caller has permission to view them
- Errors:
  - INVALID_ARGUMENT: task_id is empty or has an invalid format
  - UNAUTHENTICATED: the token is missing, invalid or expired
  - PERMISSION_DENIED: the caller cannot access this task
  - NOT_FOUND: the task does not exist
  - UNAVAILABLE: Tracker is temporarily unavailable
- Member information: Member IDs reference Identity. Any member
  names or avatars included for display come from Tracker’s local
  cache, without querying Identity’s database.

## TrackerService.ListTasks

- Purpose: Retrieve a filtered, paginated list of task summaries
  for the board, task list, My Tasks view or MCP tools
- Called by: API Gateway and AI/MCP service
- Request: ListTasksRequest containing:
  - project_id: optional project filter
  - states: optional workflow-state filter
  - priorities: optional priority filter
  - assignee_member_id: optional assignee filter
  - label_ids: optional label filter; match all supplied labels
  - due_from and due_to: optional inclusive due-date range
  - page_size: maximum results requested; default 25, maximum 100
  - page_token: continuation token from a previous response
- Response: ListTasksResponse containing:
  - Task summaries: task_id, task key, title, project_id, status,
    priority, type, assignee_member_id, labels and due date
  - next_page_token: empty when no further results remain
- Ordering: Most recently updated first, with task_id as a
  tie-breaker for consistent ordering
- Authentication: The caller's token is passed in gRPC metadata
- Authorization:
  - Return only tasks the caller is permitted to view
  - If project_id is supplied, verify access to that project
  - If project_id is omitted, search across accessible projects
  - An assignee filter does not grant access to another member's tasks
- Errors:
  - INVALID_ARGUMENT: invalid filters, date range, page size
    or page token
  - UNAUTHENTICATED: the token is missing, invalid or expired
  - PERMISSION_DENIED: the caller cannot access the requested project
  - NOT_FOUND: the requested project does not exist
  - UNAVAILABLE: Tracker is temporarily unavailable
- Empty results: Return an empty list, not an error
- My Tasks: Set assignee_member_id to the authenticated member's ID

## TrackerService.CreateTask

- Purpose: Create a new, initially unassigned task in a project
- Called by: API Gateway and AI/MCP service acting on a human
  mentor's or admin's instructions
- Request: CreateTaskRequest containing:
  - project_id: required
  - title: required, non-empty
  - description: optional
  - acceptance_criteria: optional at creation; required before review
  - priority: optional; defaults to Medium
  - type: optional; defaults to Chore
  - milestone_id: optional
  - label_ids: optional
  - due_date: optional
  - estimated_hours: optional, non-negative
  - request_id: required unique identifier for safely retrying creation
- Response: CreateTaskResponse containing the created task,
  including its generated task_id and human-readable task key
- Authentication: The caller's token is passed in gRPC metadata
- Authorization:
  - Only a project Mentor or platform Admin can create tasks
  - Autonomous bot identities cannot use this operation
  - MCP calls act with the authenticated human's permissions
- Validation:
  - The project must exist and be active
  - The milestone and labels, if supplied, must belong to that project
  - Priority and type must use the allowed values
- Server-generated values:
  - task_id: unique internal identifier
  - task_number: allocated atomically within the project
  - task key: project key plus task number, such as CHK-142
  - status: Backlog
  - created_by_member_id: taken from the authenticated identity
  - created_at and updated_at: server timestamps
  - assignee_member_id: initially unset
- Side effects:
  - Save the task and a task-created activity entry
  - Reliably publish task.created after the database transaction commits
  - The triage agent may consume this event and suggest type,
    priority and labels in an internal comment
- Retry behavior:
  - Repeating the same request_id with the same input returns
    the original result without creating another task or event
  - Reusing it with different input returns INVALID_ARGUMENT
  - Request IDs are scoped to the caller and this operation
- Errors:
  - INVALID_ARGUMENT: missing or invalid fields, or mismatched
    milestone or labels
  - UNAUTHENTICATED: the token is missing, invalid or expired
  - PERMISSION_DENIED: the caller cannot create tasks in this project
  - NOT_FOUND: a referenced project, milestone or label does not exist
  - FAILED_PRECONDITION: the project is archived
  - UNAVAILABLE: Tracker is temporarily unavailable

## TrackerService.HandoffTask

- Purpose: Assign or reassign a task to a developer with a handoff note
- Called by: API Gateway and AI/MCP service acting on a human
  mentor's or admin's explicit instructions
- Request: HandoffTaskRequest containing:
  - task_id: required internal task identifier
  - assignee_member_id: required, explicitly chosen by the human
  - note: required, non-empty handoff instructions
  - request_id: required unique identifier for safe retries
- Response: HandoffTaskResponse containing:
  - The updated task
  - The recorded handoff, including handoff_id, task_id,
    assigned_by_member_id, assigned_to_member_id, note and created_at
- Authentication: The caller's token is passed in gRPC metadata
- Authorization:
  - Only a Mentor of the task's project or a platform Admin
    can perform a handoff
  - Autonomous bot identities cannot assign or reassign tasks
  - MCP must use the assignee explicitly selected by the human
- Validation:
  - The task and proposed assignee must exist
  - The project must be active
  - The assignee must be an active member, validated through Identity
  - The assignee must hold the Developer role in this project,
    checked against Tracker's project memberships
  - Done or Cancelled tasks must be reopened before assignment
- Behavior:
  - Set assignee_member_id to the selected developer
  - Derive assigned_by_member_id from the authenticated identity
  - Move a Backlog task to Todo; otherwise preserve its current state
  - Record the handoff and an activity entry in the same
    database transaction as the task update
  - Preserve previous handoff records when reassigning
- Side effects:
  - Reliably publish task.handed_off after the transaction commits
  - Trigger an in-app notification for the assigned developer
  - Include the previous and new assignee IDs in the event
- Retry behavior:
  - Repeating the same request_id with identical input returns
    the original result without duplicating the handoff or event
  - Reusing it with different input returns INVALID_ARGUMENT
  - Request IDs are scoped to the caller and this operation
- Errors:
  - INVALID_ARGUMENT: missing or invalid task ID, assignee ID or note
  - UNAUTHENTICATED: the token is missing, invalid or expired
  - PERMISSION_DENIED: the caller cannot assign this task
  - NOT_FOUND: the task or proposed assignee does not exist
  - FAILED_PRECONDITION: the project is archived, the task is
    Done or Cancelled, or the assignee is inactive or does not
    hold the project's Developer role
  - UNAVAILABLE: Tracker or the required Identity validation
    is temporarily unavailable

    ## TrackerService.UpdateTask

- Purpose: Update a task's editable fields
- Called by: API Gateway and AI/MCP service
- Request:
  - task_id.
  - fields: proposed new values
  - update_mask: identifies exactly which fields are being changed
  - expected_version
  - request_id
- Editable fields:
  - title, description, acceptance_criteria, priority, type
  - reviewer_member_id, milestone_id, label_ids
  - due_date, estimated_hours
  - status, subject to workflow permissions
- Response: Updated task and its new version
- Authorization:
  - Project Mentors and Admins can edit task details
  - Developers can change permitted workflow states of their own tasks
  - Scoped bots may only perform explicitly permitted operations
- Rules:
  - Assignee changes must go through HandoffTask
  - In Review must be entered through SubmitTaskForReview
  - Done must be entered through ApproveTask
  - Developers cannot cancel, approve or reassign tasks
  - Mentors/Admins may reopen terminal tasks to Todo
  - New reviewers must be active project Mentors
  - Milestones and labels must belong to the task's project
  - Archived projects cannot be modified
- Side effects:
  - Record changes in the activity timeline
  - Publish task.updated
- Errors: Common errors, including ABORTED for conflicting edits


## TrackerService.AddComment

- Purpose: Add a Markdown comment to a task
- Called by: API Gateway and AI/MCP service
- Request:
  - task_id.
  - body_markdown
  - visibility: public or internal
  - mentioned_member_ids: optional
  - request_id
- Response: Created comment, including comment_id, author_member_id,
  visibility and created_at
- Authorization:
  - Mentors/Admins may comment on accessible project tasks
  - Developers may comment on their assigned tasks
  - Bots require an explicit comment-writing scope
  - Internal comments are restricted to project Mentors, Admins
    and explicitly authorized bots
- Rules:
  - Public means visible to authorized task viewers, not the public internet
  - Body must be non-empty
  - Mention notifications must not expose content to unauthorized recipients
- Side effects:
  - Record the comment activity
  - Publish task.comment_added
- Errors: Common errors


## TrackerService.ListProjects

- Purpose: List projects accessible to the caller
- Called by: API Gateway and AI/MCP service
- Request:
  - Optional status filter: Active or Archived
  - page_size and page_token
- Response:
  - Project summaries containing project_id, key, name,
    description, status and lead_member_id
  - next_page_token
- Authorization:
  - Members see projects they belong to
  - Admins may see all projects
- Errors: Common errors
- Empty results: Return an empty list


## TrackerService.GetProject

- Purpose: Retrieve a project's details
- Called by: API Gateway and AI/MCP service
- Request: project_id
- Response:
  - Project ID, key, name, description, GitHub repository,
    lead_member_id and status
- Authorization: Project members or Admins
- Errors: Common errors


## TrackerService.CreateProject

- Purpose: Create a project
- Called by: API Gateway
- Request:
  - key, name, description
  - github_repo_url
  - lead_member_id
  - request_id
- Response: Created project
- Authorization: Platform Admin only
- Rules:
  - Project key must be unique and follow the documented key format
  - Lead must be an active member
  - Create a Mentor membership for the lead atomically with the project
  - Initial project status is Active
- Side effects: Publish project.created
- Errors:
  - Common errors
  - ALREADY_EXISTS: project key is already in use


## TrackerService.UpdateProject

- Purpose: Edit project details or archive/reactivate a project
- Called by: API Gateway
- Request:
  - project_id, fields, update_mask, expected_version, request_id
- Response: Updated project
- Authorization: Platform Admin only
- Rules:
  - Project key is immutable in this initial design
  - A replacement lead must be an active project Mentor
  - Archiving preserves tasks and history but prevents further writes
- Side effects: Publish project.updated
- Errors: Common errors


## TrackerService.ListProjectMembers

- Purpose: List a project's members and project-specific roles
- Called by: API Gateway, Chat and AI/MCP service
- Request:
  - project_id
  - Optional role filter
  - page_size and page_token
- Response:
  - Member IDs, their project roles and cached display information
  - next_page_token
- Authorization: Project members, Admins or an appropriately scoped
  service acting for an authorized user
- Errors: Common errors


## TrackerService.SetProjectMemberRoles

- Purpose: Add a project member, change their roles or remove membership
- Called by: API Gateway
- Request:
  - project_id, member_id
  - roles: Mentor, Developer, both, or empty for removal
  - expected_version and request_id
- Response: Updated membership and version
- Authorization: Platform Admin only
- Rules:
  - New role grants require an active member
  - Removing membership does not erase historical references
  - A project lead must retain Mentor membership until replaced
  - Removing Developer access flags their open assignments
    for human reassignment
- Side effects:
  - Publish project.membership_changed
  - Chat consumes the event to update project-channel access
- Errors: Common errors


## TrackerService.CheckProjectPermission

- Purpose: Let another service check a user's project-level permission
- Called by: Chat and other authorized internal services
- Request:
  - project_id
  - permission being checked (currently PROJECT_PERMISSION_VIEW_PROJECT)
- Response: allowed and an optional denial reason
- Authorization:
  - Evaluate the user represented by verified authentication metadata
  - Do not trust an arbitrary user ID supplied in the request body
- Rules:
  - Reject blank project IDs and unspecified or unknown permissions with INVALID_ARGUMENT.
  - Tracker evaluates current project memberships
  - Viewing a project does not grant permission to send messages.
  - The receiving service remains responsible for its own object-level checks
- Errors: Common errors

## TrackerService.ListMilestones

- Purpose: List milestones in a project.
- Called by: API Gateway and AI/MCP service.
- Request: project_id, page_size, page_token.
- Response: Milestones and next_page_token.
- Authorization: Authorized project viewers.
- Errors: Common errors.


## TrackerService.CreateMilestone

- Purpose: Create a project milestone.
- Called by: API Gateway.
- Request: project_id, name, due_date, request_id.
- Response: Created milestone.
- Authorization: Project Mentor or Admin.
- Rules: Project must be active.
- Errors: Common errors.


## TrackerService.UpdateMilestone

- Purpose: Change a milestone's name or due date.
- Called by: API Gateway.
- Request: milestone_id, fields, update_mask, expected_version, request_id.
- Response: Updated milestone.
- Authorization: Project Mentor or Admin.
- Rules: The milestone cannot be moved to another project.
- Errors: Common errors.


## TrackerService.ListLabels

- Purpose: List labels available in a project.
- Called by: API Gateway and AI/MCP service.
- Request: project_id, page_size, page_token.
- Response: Labels and next_page_token.
- Authorization: Authorized project viewers.
- Errors: Common errors.


## TrackerService.CreateLabel

- Purpose: Create a reusable project label.
- Called by: API Gateway.
- Request: project_id, name, color, request_id.
- Response: Created label.
- Authorization: Project Mentor or Admin.
- Rules: Label names must be unique within the project.
- Errors: Common errors and ALREADY_EXISTS for a duplicate name.


## TrackerService.AddChecklistItem

- Purpose: Add a checklist item to a task.
- Called by: API Gateway.
- Request: task_id, description, position, request_id.
- Response: Created checklist item.
- Authorization: Project Mentor or Admin.
- Side effects: Record task activity and publish task.updated.
- Errors: Common errors.


## TrackerService.UpdateChecklistItem

- Purpose: Edit an item or mark it complete/incomplete.
- Called by: API Gateway.
- Request: item_id, fields, update_mask, expected_version, request_id.
- Response: Updated checklist item.
- Authorization:
  - Mentors/Admins may edit the description, position and completion state.
  - The assigned Developer may change the completion state.
- Side effects: Record task activity and publish task.updated.
- Errors: Common errors.


## TrackerService.RemoveChecklistItem

- Purpose: Remove a checklist item.
- Called by: API Gateway.
- Request: item_id, expected_version, request_id.
- Response: Confirmation.
- Authorization: Project Mentor or Admin.
- Side effects: Record task activity and publish task.updated.
- Errors: Common errors.


## TrackerService.AddTaskDependency

- Purpose: Record that one task is blocked by another.
- Called by: API Gateway.
- Request: waiting_task_id, blocking_task_id, request_id.
- Response: Created dependency.
- Authorization: Project Mentor or Admin.
- Rules:
  - Both tasks must belong to the same project in this initial design.
  - Reject self-dependencies and dependency cycles.
- Side effects: Record activity and publish task.updated.
- Errors: Common errors and ALREADY_EXISTS for a duplicate dependency.


## TrackerService.RemoveTaskDependency

- Purpose: Remove a blocking relationship.
- Called by: API Gateway.
- Request: waiting_task_id, blocking_task_id, request_id.
- Response: Confirmation.
- Authorization: Project Mentor or Admin.
- Side effects: Record activity and publish task.updated.
- Errors: Common errors.

## TrackerService.SubmitTaskForReview

- Purpose: Move a task into review and initiate the GitHub review workflow.
- Called by: API Gateway.
- Request: task_id, expected_version, request_id, pull_request_id, head_sha.
- Response: Updated task, submission ID and review-trigger status. RECORDED means Tracker saved the submission only. The current local setup syncs checks separately and does not dispatch GitHub workflows.
- Authorization: Assigned Developer, project Mentor or Admin.
- Rules:
  - Task must be In Progress.
  - Acceptance criteria and a linked open PR must exist.
  - Blocking dependencies must be resolved.
  - Project must be active.
- Side effects:
  - Move the task to In Review and record activity.
  - Publish task.submitted_for_review.
  - The integration handler uses the GitHub App to mark the PR ready.
  - GitHub Actions runs CI and the AI review.
- Failure handling:
  - An external GitHub failure is recorded and retried.
  - Do not report the GitHub operation as successful until confirmed.
- Errors: Common errors.


## TrackerService.RecordPullRequestLink

- Purpose: Link a GitHub PR to a task using its task key.
- Called by: The trusted GitHub webhook/integration handler.
- Request:
  - task_key, github_repo, pr_number, url, head_sha, pr_state.
  - GitHub delivery identifier.
- Response: Linked PR record.
- Authorization: Restricted integration identity.
- Rules:
  - The webhook signature must have been verified before this call.
  - Repository must match the task's project repository.
  - Reject ambiguous task-key matches.
  - Deduplicate webhook deliveries.
- Side effects:
  - Record the link on the activity timeline.
  - Publish task.pull_request_linked.
- Errors: Common errors.


## TrackerService.RecordReviewResult

- Purpose: Record CI outcomes and AI review findings from GitHub.
- Called by: The trusted GitHub webhook/integration handler.
- Request:
  - Linked PR identifier and head_sha.
  - Result kind: CI or AI review.
  - GitHub run/review identifier, status, summary and URL.
  - GitHub delivery identifier.
- Response: Stored result.
- Authorization: Restricted integration identity.
- Rules:
  - Deduplicate repeated deliveries.
  - Track results against their commit SHA.
  - Results for older commits must not count as current checks.
  - This operation cannot approve a task or mark it Done.
- Side effects:
  - Append a timeline entry.
  - Publish task.review_result_recorded.
- Errors: Common errors.


## TrackerService.ApproveTask

- Purpose: Record human approval and complete a reviewed task.
- Called by: API Gateway.
- Request: task_id, expected_version, optional note, request_id, pull_request_id, head_sha, confirmation_task_key (must match the task key).
- Response: Updated task and approval record.
- Authorization: Human project Mentor or platform Admin.
- Rules:
  - Bots cannot approve.
  - Task must be In Review.
  - Required CI checks for the latest linked PR commit must have passed.
  - The AI review for that commit must be available.
  - The human makes the final decision.
- Side effects:
  - Set status to Done.
  - Record approver, time and note.
  - Publish task.approved.
  - Optional GitHub PR approval is a separate integration action.
  - Do not automatically merge the PR.
- Errors: Common errors.


## TrackerService.Search

- Purpose: Search accessible projects and tasks by keyword or task key.
- Called by: API Gateway and AI/MCP service.
- Request:
  - query.
  - Optional project_id and resource-type filters.
  - page_size and page_token.
- Response:
  - Matching resource IDs, task keys where applicable,
    titles and permitted snippets.
  - next_page_token.
- Authorization: Return only resources the caller may access.
- Rules:
  - Do not leak internal comments through snippets.
  - Exact task-key matches can resolve a key to an internal task ID.
  - Semantic search is outside the initial scope.
- Errors: Common errors.

## IdentityService.RegisterMember

- Purpose: Begin email/password registration.
- Called by: API Gateway.
- Request: email, password, display_name, request_id.
- Response: Verification challenge identifier and expiry.
- Rules:
  - Store only a password hash.
  - Send an expiring OTP to the email address.
  - Never include passwords or OTPs in logs.
  - Registration does not grant Admin or project roles.
- Errors: Invalid input, rate limiting or temporary unavailability.


## IdentityService.VerifyEmail

- Purpose: Verify the registration OTP.
- Called by: API Gateway.
- Request: challenge_id, OTP, request_id.
- Response: Verification confirmation.
- Rules:
  - Enforce expiry, attempt limits and one-time use.
  - Mark the email verified on success.
  - Publish member.created when the usable member account is established.
- Errors: Invalid, expired or already-used challenge; rate limiting.


## IdentityService.Login

- Purpose: Authenticate an email/password member.
- Called by: API Gateway.
- Request: email and password.
- Response: Signed internal access token, expiry and Member information.
- Rules:
  - Require verified email and an active account.
  - Return a generic authentication failure for invalid credentials.
  - Token carries member ID and role claims.
  - Tracker still checks current project memberships for project access.
- Errors: UNAUTHENTICATED, RESOURCE_EXHAUSTED, UNAVAILABLE.


## IdentityService.CompleteChannelILogin

- Purpose: Complete Channel i OAuth login and issue an internal token.
- Called by: API Gateway's OAuth callback handler.
- Request: Authorization code, configured redirect URI and flow verifier
  where applicable.
- Response: Internal access token, expiry and Member information.
- Rules:
  - Gateway validates the OAuth state against the initiated login flow.
  - Identity exchanges the code with Channel i and verifies the identity.
  - Never accept an arbitrary browser-supplied profile as proof of identity.
  - Do not automatically link accounts based only on an unverified email.
  - New accounts receive no automatic Admin or project membership grants.
- Side effects: Publish member.created or member.updated when appropriate.
- Errors: INVALID_ARGUMENT, UNAUTHENTICATED, UNAVAILABLE.


## IdentityService.UpdateMember

- Purpose: Update a member's display name or avatar.
- Called by: API Gateway.
- Request: member_id, fields, update_mask, expected_version, request_id.
- Response: Updated Member.
- Authorization: The member themselves or a platform Admin.
- Rules:
  - Account status and role changes are not allowed through this operation.
  - Increment member_version.
- Side effects: Publish member.updated.
- Errors: Common errors.


## IdentityService.SetMemberActive

- Purpose: Activate or deactivate an account.
- Called by: API Gateway.
- Request: member_id, active, expected_version, request_id.
- Response: Updated Member.
- Authorization: Platform Admin only.
- Rules:
  - Increment member_version.
  - Deactivation prevents new login and token issuance.
  - Services consume deactivation events to update local account status.
- Side effects:
  - Publish member.deactivated for deactivation.
  - Publish member.updated for reactivation.
- Errors: Common errors.


## IdentityService.SetAdminAccess

- Purpose: Grant or revoke platform-wide Admin access.
- Called by: API Gateway.
- Request: member_id, has_admin_access, expected_version, request_id.
- Response: Updated role assignment.
- Authorization: Platform Admin only.
- Rules:
  - Prevent removal of the last active Admin.
  - Project Mentor/Developer grants remain owned by Tracker memberships.
  - Audit the actor and change.
- Side effects: Publish member.roles_updated.
- Errors: Common errors.


## PersonalAccessTokenService.CreatePersonalAccessToken

- Purpose: Create a scoped token for mentor/admin MCP access.
- Called by: API Gateway from the user's settings page.
- Request: name, scopes, expires_at, request_id.
- Response: Token ID, plaintext token shown once, scopes and expiry.
- Authorization: Human Mentor or Admin.
- Rules:
  - Supported scopes: tasks:read and tasks:write.
  - Store the token hash, never the plaintext token.
  - A token cannot grant permissions its owner does not have.
  - Do not persist plaintext tokens in generic retry-response storage.
  - If the initial token response is lost, revoke and create a new token.
- Errors: Common errors.


## PersonalAccessTokenService.ListPersonalAccessTokens

- Purpose: Show the caller's token metadata.
- Called by: API Gateway.
- Request: page_size and page_token.
- Response: Token IDs, names, scopes, expiry and revocation status.
- Rules: Never return token hashes or plaintext tokens.
- Errors: Common errors.


## PersonalAccessTokenService.RevokePersonalAccessToken

- Purpose: Revoke one of the caller's MCP tokens.
- Called by: API Gateway.
- Request: token_id and request_id.
- Response: Revocation confirmation.
- Rules: Repeated revocation is harmless.
- Errors: Common errors.


## PersonalAccessTokenService.ValidatePersonalAccessToken

- Purpose: Validate a token presented to the MCP server.
- Called by: AI/MCP service.
- Request: PAT, sent only over an authenticated encrypted connection.
- Response: Member ID, scopes, expiry and verified caller context
  usable for downstream authorized calls.
- Rules:
  - Reject expired, revoked or inactive-owner tokens.
  - Never log the PAT.
  - Project permissions are checked by Tracker at execution time.
  - Do not convert a member ID alone into trusted downstream authentication.
- Errors: UNAUTHENTICATED, PERMISSION_DENIED, UNAVAILABLE.

## ChatService.ListChannels

- Purpose: List accessible project rooms, task threads and DMs.
- Called by: API Gateway.
- Request: Optional project_id, page_size, page_token.
- Response: Channel summaries, unread counts and next_page_token.
- Authorization: Return only channels the caller may access.
- Errors: Common errors.


## ChatService.GetOrCreateChannel

- Purpose: Open a project room, task thread or direct conversation.
- Called by: API Gateway.
- Request:
  - Channel type.
  - project_id for a project room, task_id for a task thread,
    or recipient_member_id for a DM.
  - request_id.
- Response: Existing or newly created channel.
- Rules:
  - Validate access to the referenced project/task.
  - A DM must contain the caller and the specified recipient.
  - Enforce uniqueness to avoid duplicate rooms or threads.
  - Cross-service IDs are references, not database foreign keys.
- Errors: Common errors.


## ChatService.ListMessages

- Purpose: Retrieve channel history.
- Called by: API Gateway.
- Request: channel_id, page_size, page_token.
- Response: Messages with author IDs, permitted cached display information
  and next_page_token.
- Authorization: Caller must have access to the channel.
- Errors: Common errors.


## ChatService.SendMessage

- Purpose: Send a message through an authorized internal integration,
  such as a scheduled project standup.
- Called by: AI/Agents service with an explicitly scoped bot identity.
- Request: channel_id, body, optional mentioned_member_ids, request_id.
- Response: Created message.
- Rules:
  - Derive author_member_id from the authenticated identity.
  - Enforce channel access and the bot's messaging scope.
  - Browser messages use the WebSocket protocol, not this gRPC endpoint.
- Side effects:
  - Persist the message.
  - Broadcast it to authorized connected clients.
  - Update unread state and deliver permitted mention notifications.
- Errors: Common errors.


## ChatService.MarkRead

- Purpose: Advance the caller's read position in a channel.
- Called by: API Gateway.
- Request: channel_id, last_read_message_id, request_id.
- Response: Updated read position and unread count.
- Rules:
  - Caller must have channel access.
  - The message must belong to the specified channel.
  - Do not move the read position backward.
- Errors: Common errors.


## ChatService.GetPresence

- Purpose: Retrieve online status for members visible to the caller.
- Called by: API Gateway.
- Request: member_ids.
- Response: Visible members' online/offline status.
- Rules:
  - Presence is transient state maintained by Chat.
  - Filter results according to shared project or conversation access.
- Errors: Common errors.


## TrackerService.ListProjectActivity

- Purpose: Supply recent project activity for scheduled standups.
- Called by: AI/Agents service.
- Request: project_id, from_time, to_time, page_size, page_token.
- Response: Authorized activity records and next_page_token.
- Authorization: Scoped bot with access to the project.
- Rules:
  - Exclude restricted content the bot cannot read.
  - Standups posted to a project room must not expose internal-only content.
- Errors: Common errors.


## TrackerService.RecordAgentRun

- Purpose: Persist an audit record for an agent run without giving
  AI/Agents its own domain database.
- Called by: AI/Agents service.
- Request:
  - run_id, agent_type, project_id, optional task_id.
  - trigger_event_id or scheduled trigger.
  - started_at, finished_at, status, correlation_id.
  - Tool-call audit entries with operation, sanitized inputs,
    outcome and timestamps.
  - request_id.
- Response: Stored audit record identifier.
- Authorization: Restricted agent identity for the relevant project.
- Rules:
  - Audit records are append-only.
  - Never log credentials or secrets.
  - Record failed runs and failed tool calls as well as successes.
- Errors: Common errors.


## Project management transport

The project operations described above share ChangeProject and GetProjectCatalog
in v1. The change oneof selects create, full settings replacement, membership
replacement, label creation or milestone creation/edit. Use the project version
for settings and membership version for roles (zero for a new member).
An empty role list removes membership. The lead retains Mentor access.
Milestone IDs and versions are required together for edits. GetProjectCatalog
returns both collections in a single authorized snapshot without pagination.
