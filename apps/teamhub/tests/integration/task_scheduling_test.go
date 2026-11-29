package integration_test

import (
	"bytes"
	"context"
	"net/http"
	"testing"

	"github.com/simplexai-labs/linger/apps/teamhub/internal/taskscheduling"
)

func TestTaskSchedulingPersistsAndDeduplicates(t *testing.T) {
	allowParallelIntegrationTest(t)
	env, alice, existing, service, contextKey := newTaskArchiveContextFixture(t)
	status, _, body := env.request(alice, http.MethodGet, "/v0/work-items/"+existing.ID, nil, "")
	if status != http.StatusOK {
		t.Fatalf("read fixture: %d %s", status, body)
	}
	var item struct {
		ID         string                   `json:"id"`
		Version    int64                    `json:"version"`
		Scheduling *taskscheduling.Metadata `json:"scheduling"`
		History    []taskscheduling.Event   `json:"scheduling_history"`
	}
	decode(t, body, &item)
	path := "/v0/work-items/" + item.ID
	payload := map[string]any{"expected_version": item.Version, "scheduling": map[string]any{"base_priority": 20, "override_priority": 95, "deadline": "2026-11-28T18:00:00+08:00", "reason": "Submission moved earlier"}}
	status, _, first := env.request(alice, http.MethodPatch, path, payload, "schedule-update")
	if status != http.StatusOK {
		t.Fatalf("update: %d %s", status, first)
	}
	status, headers, replay := env.request(alice, http.MethodPatch, path, payload, "schedule-update")
	if status != http.StatusOK || headers.Get("Idempotent-Replay") != "true" || !bytes.Equal(first, replay) {
		t.Fatalf("replay: %d %s", status, replay)
	}
	status, _, body = env.request(alice, http.MethodGet, path, nil, "")
	if status != http.StatusOK {
		t.Fatalf("read: %d %s", status, body)
	}
	decode(t, body, &item)
	if item.Scheduling == nil || item.Scheduling.OverridePriority == nil || *item.Scheduling.OverridePriority != 95 || len(item.History) != 1 {
		t.Fatalf("schedule not persisted: %s", body)
	}
	runtimeContext, err := service.GetContext(t.Context(), contextKey)
	if err != nil || runtimeContext.TaskScheduling == nil || runtimeContext.TaskScheduling.OverridePriority == nil || *runtimeContext.TaskScheduling.OverridePriority != 95 {
		t.Fatalf("Runtime context did not expose persisted policy: %+v %v", runtimeContext.TaskScheduling, err)
	}
	if item.History[0].ActorID != "actor_acme_alice" || item.History[0].Old != nil {
		t.Fatalf("incorrect audit: %+v", item.History)
	}
	status, _, body = env.request(alice, http.MethodPatch, path, map[string]any{"expected_version": item.Version, "scheduling": map[string]any{"base_priority": 10, "reason": "Deadline removed"}}, "schedule-lower")
	if status != http.StatusOK {
		t.Fatalf("lower: %d %s", status, body)
	}
	item.Scheduling = nil
	decode(t, body, &item)
	if item.Scheduling.BasePriority != 10 || item.Scheduling.Deadline != nil || item.Scheduling.OverridePriority != nil || len(item.History) != 2 || item.History[0].Old == nil {
		t.Fatalf("replacement semantics failed: %s", body)
	}
	status, _, body = env.request(alice, http.MethodPatch, path, payload, "schedule-stale")
	if status != http.StatusConflict {
		t.Fatalf("stale write accepted: %d %s", status, body)
	}
	var count int
	if err := env.pool.QueryRow(context.Background(), "SELECT count(*) FROM task_scheduling_events WHERE work_item_id=$1", item.ID).Scan(&count); err != nil || count != 2 {
		t.Fatalf("audit count=%d err=%v", count, err)
	}
}
