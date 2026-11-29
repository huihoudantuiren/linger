-- Test-only principal in a different Tenant. A normal deployment has one Human.
-- Reuse the disposable owner's hash without printing or exporting credentials.
INSERT INTO accounts(id, email, password_hash)
SELECT 'account_dynamic_foreign', 'foreign-dynamic@example.test', password_hash
FROM accounts WHERE id <> 'account_dynamic_foreign' ORDER BY created_at, id LIMIT 1
ON CONFLICT (id) DO NOTHING;
INSERT INTO actors(id, tenant_id, kind, display_name, account_id)
VALUES ('actor_dynamic_foreign', 'tenant_dynamic_foreign', 'human', 'Foreign fixture', 'account_dynamic_foreign')
ON CONFLICT (id) DO NOTHING;
