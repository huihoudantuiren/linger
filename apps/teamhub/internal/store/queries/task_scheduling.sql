-- name: ListTaskScheduling :many
SELECT work_item_id, metadata FROM task_scheduling
WHERE work_item_id = ANY(sqlc.arg(work_item_ids)::text[]);

-- name: PutTaskScheduling :exec
INSERT INTO task_scheduling (work_item_id, metadata)
VALUES ($1, $2)
ON CONFLICT (work_item_id) DO UPDATE SET metadata = EXCLUDED.metadata, updated_at = clock_timestamp();

-- name: RecordTaskSchedulingEvent :exec
INSERT INTO task_scheduling_events (work_item_id, actor_id, old_metadata, new_metadata)
VALUES ($1, $2, (SELECT metadata FROM task_scheduling WHERE work_item_id = $1), $3);

-- name: ListTaskSchedulingEvents :many
SELECT work_item_id, actor_id, old_metadata, new_metadata, occurred_at
FROM (
    SELECT *, row_number() OVER (PARTITION BY work_item_id ORDER BY id DESC) AS position
    FROM task_scheduling_events
    WHERE work_item_id = ANY(sqlc.arg(work_item_ids)::text[])
) AS events
WHERE position <= 20
ORDER BY occurred_at DESC;

-- name: ListTaskSchedulingDefaults :many
SELECT id, priority FROM work_items
WHERE id = ANY(sqlc.arg(work_item_ids)::text[]) AND kind = 'task';

-- name: LockTaskSchedulingItem :one
SELECT id, tenant_id, version, priority FROM work_items
WHERE id=sqlc.arg(task_id)::text AND tenant_id=sqlc.arg(tenant_id)::text
  AND kind='task' AND archived_at IS NULL
FOR UPDATE;

-- name: GetTaskScheduleHumanSource :one
SELECT message.id
FROM agent_local_run_inputs relation
JOIN agent_runtime_inputs input ON input.context_key=relation.context_key AND input.input_id=relation.input_id
JOIN messages message ON message.id=input.source_message_id
JOIN actors author ON author.id=message.author_actor_id AND author.tenant_id=message.tenant_id
JOIN active_room_members member ON member.room_id=message.room_id AND member.actor_id=author.id
WHERE relation.run_id=sqlc.arg(run_id)::text
  AND input.source_kind='inbox' AND author.kind='human'
  AND message.tenant_id=sqlc.arg(tenant_id)::text AND message.room_id=sqlc.arg(room_id)::text
  AND message.message_kind='conversation'
  AND NOT EXISTS (
    SELECT 1 FROM messages newer JOIN actors actor ON actor.id=newer.author_actor_id
    WHERE newer.room_id=message.room_id AND newer.tenant_id=message.tenant_id
      AND actor.kind='human' AND newer.message_kind='conversation'
      AND (newer.created_at,newer.id)>(message.created_at,message.id)
  )
ORDER BY message.created_at DESC,message.id DESC
LIMIT 1;

-- name: AdvanceTaskSchedulingVersion :one
UPDATE work_items SET version=version+1,updated_at=clock_timestamp(),updated_by_actor_id=sqlc.arg(actor_id)::text
WHERE id=sqlc.arg(task_id)::text AND tenant_id=sqlc.arg(tenant_id)::text
  AND version=sqlc.arg(expected_version)::bigint
RETURNING version;
