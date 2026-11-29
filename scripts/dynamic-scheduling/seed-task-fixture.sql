-- Explicit test input only. This does not prove the managed Task creation flow.
-- The owned snapshot has one Human and no enrolled Computer, so this record
-- cannot start inference or cause external side effects.
WITH owner AS (
    SELECT id, tenant_id, account_id FROM actors
    WHERE kind = 'human' ORDER BY created_at, id LIMIT 1
), allocated AS (
    UPDATE accounts SET work_item_last_number = work_item_last_number + 1
    WHERE id = (SELECT account_id FROM owner)
    RETURNING work_item_last_number
)
INSERT INTO work_items (
    id, tenant_id, number, kind, title, description, priority, state,
    version, created_by_actor_id, updated_by_actor_id
)
SELECT 'work_item_dynamic_fixture', owner.tenant_id, allocated.work_item_last_number,
    'task', 'Dynamic scheduling fixture Task',
    'Owned SQL fixture for authenticated scheduling API persistence verification.',
    'low', 'open', 1, owner.id, owner.id
FROM owner CROSS JOIN allocated;
