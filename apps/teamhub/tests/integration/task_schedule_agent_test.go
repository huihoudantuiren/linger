package integration_test

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"sync"
	"testing"
)

// scheduleAgentRunFixture supplies persisted Runtime provenance to HTTP integration
// tests; real Computer execution is verified separately by the live demo.
func scheduleAgentRunFixture(t *testing.T, env *testEnv, roomID string) (string, string) {
	t.Helper()
	contextKey := fmt.Sprintf(`["meta",%q,"room",%q]`, acmeOfficialAgentManagementID, roomID)
	statements := []struct {
		sql  string
		args []any
	}{
		{`INSERT INTO agent_execution_contexts(context_key,tenant_id,agent_actor_id,agent_management_id,context_kind,room_id,room_kind,membership_epoch_id,target_residency)
		 SELECT $1,'tenant_acme',actor_id,$2,'meta',room_id,'collaboration',membership_epoch_id,'active'
		 FROM active_room_members WHERE room_id=$3 AND actor_id='actor_acme_official' ON CONFLICT DO NOTHING`, []any{contextKey, acmeOfficialAgentManagementID, roomID}},
		{`INSERT INTO messages(id,tenant_id,room_id,author_actor_id,body,segments) VALUES('schedule-human-source','tenant_acme',$1,'actor_acme_alice','Prioritize the existing report Task.','[{"type":"text","content":"Prioritize the existing report Task."}]')`, []any{roomID}},
		{`INSERT INTO agent_local_runs(run_id,context_key,status,started_at,status_room_id) VALUES('schedule-meta-run',$1,'running',clock_timestamp(),$2)`, []any{contextKey, roomID}},
		{`INSERT INTO agent_runtime_inputs(context_key,input_id,payload,payload_hash,source_kind,source_message_id,source_inbox_id,status,local_run_id)
		 VALUES($1,'schedule-input','{}',decode(repeat('00',32),'hex'),'inbox','schedule-human-source',$2,'handled','schedule-meta-run')`, []any{contextKey, "room:" + roomID}},
		{`INSERT INTO agent_local_run_inputs(run_id,context_key,input_id,relation,ordinal) VALUES('schedule-meta-run',$1,'schedule-input','initial',0)`, []any{contextKey}},
	}
	for _, statement := range statements {
		if _, err := env.pool.Exec(t.Context(), statement.sql, statement.args...); err != nil {
			t.Fatal(err)
		}
	}
	return "schedule-meta-run", "schedule-human-source"
}

func TestAgentTaskSchedulingRequiresHumanProvenanceAndAtomicPolicy(t *testing.T) {
	allowParallelIntegrationTest(t)
	env, alice, issued, roomID := newAgentCLIIdentity(t)
	task := createDelegatedTask(t, env, issued, "schedule-create", "Existing report", "Write the report.", roomID)
	headers := taskDelegationRoomContext(roomID)
	request := func(invocation string, version int64, priority float64) map[string]any {
		return map[string]any{"invocation_id": mcpCreationInvocationID(invocation), "task_id": task.TaskID, "expected_version": version, "priority": priority, "reason": "Human requested report first"}
	}
	post := func(body map[string]any, hdr http.Header) (int, []byte) {
		code, _, data := taskWorkerJSONRequest(t, env, http.MethodPost, "/api/agent/v1/tasks/schedule", issued.AccessToken, body, hdr)
		return code, data
	}
	if code, body := post(request("missing-run", 1, 95), headers); code != http.StatusForbidden {
		t.Fatalf("missing Run=%d %s", code, body)
	}
	runID, messageID := scheduleAgentRunFixture(t, env, roomID)
	headers.Set("X-TeamHub-Run-Id", "wrong-run")
	if code, body := post(request("wrong-run", 1, 95), headers); code != http.StatusForbidden {
		t.Fatalf("wrong Run=%d %s", code, body)
	}
	headers.Set("X-TeamHub-Run-Id", runID)
	missingPriority := request("missing-priority", 1, 95)
	delete(missingPriority, "priority")
	if code, data := post(missingPriority, headers); code != http.StatusBadRequest {
		t.Fatalf("missing priority=%d %s", code, data)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE agent_runtime_inputs SET source_kind='trusted_turn' WHERE input_id='schedule-input'`); err != nil {
		t.Fatal(err)
	}
	if code, data := post(request("non-human-input", 1, 95), headers); code != http.StatusForbidden {
		t.Fatalf("non-Inbox source=%d %s", code, data)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE agent_runtime_inputs SET source_kind='inbox' WHERE input_id='schedule-input'`); err != nil {
		t.Fatal(err)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE messages SET author_actor_id='actor_acme_official' WHERE id=$1`, messageID); err != nil {
		t.Fatal(err)
	}
	if code, data := post(request("agent-source", 1, 95), headers); code != http.StatusForbidden {
		t.Fatalf("Agent source=%d %s", code, data)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE messages SET author_actor_id='actor_acme_alice' WHERE id=$1`, messageID); err != nil {
		t.Fatal(err)
	}
	if _, err := env.pool.Exec(t.Context(), `INSERT INTO task_scheduling(work_item_id,metadata) VALUES($1,'{"base_priority":10,"importance":0,"urgency":0,"event_impact":0,"dependency_impact":0,"reason":"initial"}')`, task.TaskID); err != nil {
		t.Fatal(err)
	}

	invalid := request("invalid-priority", 1, 101)
	if code, body := post(invalid, headers); code != http.StatusBadRequest {
		t.Fatalf("invalid priority=%d %s", code, body)
	}
	checkCode, _, checkBody := taskWorkerJSONRequest(t, env, http.MethodPost, "/api/agent/v1/tasks/check", issued.AccessToken, map[string]any{"task_id": task.TaskID}, headers)
	var checked struct {
		Task struct {
			Version int64 `json:"version"`
		} `json:"task"`
	}
	if checkCode != http.StatusOK || json.Unmarshal(checkBody, &checked) != nil || checked.Task.Version != 1 {
		t.Fatalf("check version=%d %s", checkCode, checkBody)
	}
	body := request("schedule-once", checked.Task.Version, 95)
	body["deadline"] = "2030-01-01T00:00:00Z"
	for attempt := 0; attempt < 2; attempt++ {
		code, data := post(body, headers)
		var result struct {
			Version   int64  `json:"version"`
			Duplicate bool   `json:"duplicate_request"`
			Source    string `json:"source_message_id"`
		}
		if code != http.StatusOK || json.Unmarshal(data, &result) != nil || result.Version != 2 || result.Source != messageID || result.Duplicate != (attempt == 1) {
			t.Fatalf("schedule attempt %d=%d %s", attempt, code, data)
		}
	}
	if n := countRows(t, env, `SELECT count(*) FROM room_events WHERE room_id=$1 AND resource_id=$2 AND event_type='work_item.changed' AND payload->>'version'='2'`, roomID, task.TaskID); n != 1 {
		t.Fatalf("native UI invalidation count=%d", n)
	}
	if n := countRows(t, env, `SELECT count(*) FROM task_scheduling_events WHERE work_item_id=$1 AND actor_id='actor_acme_official'`, task.TaskID); n != 1 {
		t.Fatalf("authenticated audit count=%d", n)
	}
	if n := countRows(t, env, `SELECT count(*) FROM work_item_activities WHERE work_item_id=$1 AND actor_id='actor_acme_official' AND kind='metadata_updated'`, task.TaskID); n != 1 {
		t.Fatalf("authenticated activity count=%d", n)
	}
	if n := countRows(t, env, `SELECT count(*) FROM task_scheduling WHERE work_item_id=$1 AND metadata->>'base_priority'='95' AND NOT (metadata ?| ARRAY['importance','urgency','event_impact','dependency_impact'])`, task.TaskID); n != 1 {
		t.Fatalf("old score components survived: %d", n)
	}
	if code, data := post(request("schedule-once", 1, 20), headers); code != http.StatusConflict || !strings.Contains(string(data), "idempotency_conflict") {
		t.Fatalf("changed retry=%d %s", code, data)
	}
	if code, data := post(request("stale-version", 1, 20), headers); code != http.StatusConflict {
		t.Fatalf("stale CAS=%d %s", code, data)
	}
	otherRoom := createPrivateRoom(t, env, alice, "Other origin", "schedule-other-origin")
	if code, data := putRoomMember(t, env, alice, otherRoom, "actor_acme_official", "member"); code != http.StatusOK {
		t.Fatalf("add other Room=%d %s", code, data)
	}
	otherHeaders := taskDelegationRoomContext(otherRoom)
	otherHeaders.Set("X-TeamHub-Run-Id", runID)
	if code, data := post(request("cross-room", 2, 20), otherHeaders); code != http.StatusNotFound {
		t.Fatalf("cross-Room=%d %s", code, data)
	}
	taskHeaders := http.Header{"X-TeamHub-Context-Kind": {"task"}, "X-TeamHub-Context-Id": {task.TaskID}, "X-TeamHub-Run-Id": {runID}}
	if code, data := post(request("task-context", 2, 20), taskHeaders); code != http.StatusForbidden {
		t.Fatalf("Task Context=%d %s", code, data)
	}
	var wg sync.WaitGroup
	statuses := make(chan int, 2)
	for i := 0; i < 2; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			code, _ := post(request(fmt.Sprintf("concurrent-%d", i), 2, float64(30+i)), headers)
			statuses <- code
		}(i)
	}
	wg.Wait()
	close(statuses)
	success, conflict := 0, 0
	for code := range statuses {
		if code == http.StatusOK {
			success++
		}
		if code == http.StatusConflict {
			conflict++
		}
	}
	if success != 1 || conflict != 1 {
		t.Fatalf("concurrent CAS success=%d conflict=%d", success, conflict)
	}
	if n := countRows(t, env, `SELECT count(*) FROM task_scheduling WHERE work_item_id=$1 AND metadata->>'deadline'='2030-01-01T00:00:00Z'`, task.TaskID); n != 1 {
		t.Fatalf("deadline not preserved: %d", n)
	}
	zero := request("zero-clear-deadline", 3, 0)
	zero["clear_deadline"] = true
	if code, data := post(zero, headers); code != http.StatusOK {
		t.Fatalf("zero/clear deadline=%d %s", code, data)
	}
	if n := countRows(t, env, `SELECT count(*) FROM task_scheduling WHERE work_item_id=$1 AND metadata->>'base_priority'='0' AND NOT (metadata ? 'deadline')`, task.TaskID); n != 1 {
		t.Fatalf("zero/clear policy=%d", n)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE task_scheduling SET metadata=metadata||'{"override_priority":80}'::jsonb WHERE work_item_id=$1`, task.TaskID); err != nil {
		t.Fatal(err)
	}
	if code, data := post(request("manual-override", 4, 95), headers); code != http.StatusConflict {
		t.Fatalf("manual override=%d %s", code, data)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE task_scheduling SET metadata=metadata-'override_priority' WHERE work_item_id=$1`, task.TaskID); err != nil {
		t.Fatal(err)
	}
	if _, err := env.pool.Exec(t.Context(), `INSERT INTO messages(id,tenant_id,room_id,author_actor_id,body,segments) VALUES('newer-human-request','tenant_acme',$1,'actor_acme_alice','Keep the priorities.','[{"type":"text","content":"Keep the priorities."}]')`, roomID); err != nil {
		t.Fatal(err)
	}
	if code, data := post(request("old-human-source", 4, 95), headers); code != http.StatusForbidden {
		t.Fatalf("obsolete Human input=%d %s", code, data)
	}
	if n := countRows(t, env, `SELECT count(*) FROM task_scheduling_events WHERE work_item_id=$1`, task.TaskID); n != 3 {
		t.Fatalf("rejected writes changed audit=%d", n)
	}
	if _, err := env.pool.Exec(t.Context(), `UPDATE agent_local_runs SET status='succeeded',terminal='{"type":"succeeded"}',finished_at=clock_timestamp() WHERE run_id=$1`, runID); err != nil {
		t.Fatal(err)
	}
	if code, data := post(body, headers); code != http.StatusOK || !strings.Contains(string(data), `"duplicate_request":true`) {
		t.Fatalf("receipt after completed Run=%d %s", code, data)
	}

}
