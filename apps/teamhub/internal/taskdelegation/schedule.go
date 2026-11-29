package taskdelegation

import (
	"context"
	"encoding/json"
	"errors"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/simplexai-labs/linger/apps/teamhub/internal/agentauth"
	"github.com/simplexai-labs/linger/apps/teamhub/internal/ids"
	"github.com/simplexai-labs/linger/apps/teamhub/internal/messagecreation"
	"github.com/simplexai-labs/linger/apps/teamhub/internal/store"
	"github.com/simplexai-labs/linger/apps/teamhub/internal/taskscheduling"
	"github.com/simplexai-labs/linger/apps/teamhub/internal/workitem"
)

const scheduleTaskTool = "schedule_task"

// ScheduleInput adjusts automatic priority without overriding explicit Human policy.
type ScheduleInput struct {
	InvocationID    string
	TaskID          string
	ExpectedVersion int64
	Priority        float64
	Reason          string
	Deadline        *time.Time
	ClearDeadline   bool
}

// ScheduleResult records the committed policy and its verified Human input.
type ScheduleResult struct {
	TaskID          string  `json:"task_id"`
	Version         int64   `json:"version"`
	Priority        float64 `json:"priority"`
	SourceMessageID string  `json:"source_message_id"`
	Replay          bool    `json:"-"`
}

// Schedule applies one current Human request through its Room's authenticated Meta.
// A receipt retry may recover an earlier result after the originating Run ended.
func (s *Service) Schedule(ctx context.Context, token string, input ScheduleInput) (ScheduleResult, error) {
	input.TaskID = strings.TrimSpace(input.TaskID)
	input.Reason = strings.TrimSpace(input.Reason)
	if !invocationPattern.MatchString(input.InvocationID) || input.TaskID == "" || len(input.TaskID) > 255 || input.ExpectedVersion < 1 || input.ClearDeadline && input.Deadline != nil ||
		taskscheduling.Validate(taskscheduling.Metadata{BasePriority: input.Priority, Reason: input.Reason, Deadline: input.Deadline}) != nil {
		return ScheduleResult{}, ErrInvalid
	}
	if s == nil || s.pool == nil || s.contexts == nil {
		return ScheduleResult{}, ErrUnavailable
	}
	encoded, err := json.Marshal(input)
	if err != nil {
		return ScheduleResult{}, err
	}
	requestHash, err := hashParts(string(encoded))
	if err != nil {
		return ScheduleResult{}, err
	}
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return ScheduleResult{}, err
	}
	defer func() { _ = tx.Rollback(ctx) }()
	queries := store.New(tx)
	authority, err := s.authorizeRoomMeta(ctx, tx, token, scheduleTaskTool)
	if err != nil {
		return ScheduleResult{}, err
	}
	if _, err := coordinatedTask(ctx, queries, authority, input.TaskID); err != nil {
		return ScheduleResult{}, err
	}
	receipt, replay, err := agentauth.LookupReceipt(ctx, tx, authority.Principal, scheduleTaskTool, input.InvocationID, requestHash)
	if errors.Is(err, agentauth.ErrReceiptConflict) {
		return ScheduleResult{}, ErrIdempotencyConflict
	}
	if err != nil {
		return ScheduleResult{}, err
	}
	if replay {
		var result ScheduleResult
		if err := json.Unmarshal(receipt.Body, &result); err != nil || result.TaskID == "" {
			return ScheduleResult{}, ErrUnavailable
		}
		result.Replay = true
		return result, tx.Commit(ctx)
	}
	run, err := messagecreation.ResolveRunClaim(ctx, queries, authority.TenantID, authority.AgentActorID, authority.RoomID)
	if err != nil {
		return ScheduleResult{}, err
	}
	if !run.Valid {
		return ScheduleResult{}, ErrForbidden
	}
	source, err := queries.GetTaskScheduleHumanSource(ctx, store.GetTaskScheduleHumanSourceParams{RunID: run.String, TenantID: authority.TenantID, RoomID: authority.RoomID})
	if errors.Is(err, pgx.ErrNoRows) {
		return ScheduleResult{}, ErrForbidden
	}
	if err != nil {
		return ScheduleResult{}, err
	}
	item, err := queries.LockTaskSchedulingItem(ctx, store.LockTaskSchedulingItemParams{TaskID: input.TaskID, TenantID: authority.TenantID})
	if errors.Is(err, pgx.ErrNoRows) {
		return ScheduleResult{}, ErrNotFound
	}
	if err != nil {
		return ScheduleResult{}, err
	}
	if item.Version != input.ExpectedVersion {
		return ScheduleResult{}, ErrConflict
	}
	// Revalidate the current generation after obtaining the metadata row lock.
	task, err := coordinatedTask(ctx, queries, authority, input.TaskID)
	if err != nil {
		return ScheduleResult{}, err
	}
	policy := taskscheduling.Metadata{}
	if err := json.Unmarshal(task.Scheduling, &policy); err != nil {
		return ScheduleResult{}, err
	}
	now := time.Now().UTC()
	if policy.OverridePriority != nil && (policy.OverrideExpiresAt == nil || policy.OverrideExpiresAt.After(now)) {
		return ScheduleResult{}, ErrConflict
	}
	policy.BasePriority, policy.Reason, policy.UpdatedAt = input.Priority, input.Reason, &now
	// The requested priority replaces older inferred components; omitted scores
	// inherit this base in the native policy scorer.
	policy.Importance, policy.Urgency, policy.EventImpact, policy.DependencyImpact = nil, nil, nil, nil
	if input.Deadline != nil {
		policy.Deadline = input.Deadline
	}
	if input.ClearDeadline {
		policy.Deadline = nil
	}
	if err := taskscheduling.Validate(policy); err != nil {
		return ScheduleResult{}, ErrInvalid
	}
	metadata, err := json.Marshal(policy)
	if err != nil {
		return ScheduleResult{}, err
	}
	version, err := queries.AdvanceTaskSchedulingVersion(ctx, store.AdvanceTaskSchedulingVersionParams{TaskID: input.TaskID, TenantID: authority.TenantID, ActorID: authority.AgentActorID, ExpectedVersion: input.ExpectedVersion})
	if errors.Is(err, pgx.ErrNoRows) {
		return ScheduleResult{}, ErrConflict
	}
	if err != nil {
		return ScheduleResult{}, err
	}
	if err := queries.RecordTaskSchedulingEvent(ctx, store.RecordTaskSchedulingEventParams{WorkItemID: input.TaskID, ActorID: authority.AgentActorID, NewMetadata: metadata}); err != nil {
		return ScheduleResult{}, err
	}
	if err := queries.PutTaskScheduling(ctx, store.PutTaskSchedulingParams{WorkItemID: input.TaskID, Metadata: metadata}); err != nil {
		return ScheduleResult{}, err
	}
	if _, err := queries.CreateWorkItemActivity(ctx, store.CreateWorkItemActivityParams{ID: ids.New("activity"), WorkItemID: input.TaskID, TenantID: authority.TenantID, Kind: "metadata_updated", ActorID: authority.AgentActorID}); err != nil {
		return ScheduleResult{}, err
	}

	if err := queries.LockWorkItemDeliveryRooms(ctx, store.LockWorkItemDeliveryRoomsParams{TenantID: authority.TenantID, WorkItemID: input.TaskID, OriginRoomID: authority.RoomID}); err != nil {
		return ScheduleResult{}, err
	}
	if err := workitem.AppendChangedEvents(ctx, queries, workitem.ChangeEventContext{TenantID: authority.TenantID, WorkItemID: input.TaskID, OriginRoomID: &authority.RoomID, Version: version}, authority.AgentActorID); err != nil {
		return ScheduleResult{}, err
	}
	result := ScheduleResult{TaskID: input.TaskID, Version: version, Priority: policy.BasePriority, SourceMessageID: source}
	body, err := json.Marshal(result)
	if err != nil {
		return ScheduleResult{}, err
	}
	if err := agentauth.SaveReceipt(ctx, tx, authority.Principal, scheduleTaskTool, input.InvocationID, requestHash, agentauth.Receipt{ResourceID: input.TaskID, Body: body}); err != nil {
		return ScheduleResult{}, err
	}
	return result, tx.Commit(ctx)
}
