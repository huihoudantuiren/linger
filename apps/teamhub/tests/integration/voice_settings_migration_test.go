//go:build integration_migration_history

package integration_test

import (
	"context"
	"errors"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

func TestVoiceSettingsMigrationRetainsAccountAndPreferenceConstraints(t *testing.T) {
	databaseURL := newMigratedDatabase(t)
	pool, err := pgxpool.New(context.Background(), databaseURL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	var phantomTenantTable bool
	if err := pool.QueryRow(t.Context(), "SELECT to_regclass('public.tenants') IS NOT NULL").Scan(&phantomTenantTable); err != nil || phantomTenantTable {
		t.Fatalf("unexpected tenants table=%v error=%v", phantomTenantTable, err)
	}
	_, err = pool.Exec(t.Context(), "INSERT INTO public.voice_settings(account_id, tenant_id) VALUES ('absent-account', 'tenant-local')")
	var pgError *pgconn.PgError
	if !errors.As(err, &pgError) || pgError.Code != "23503" {
		t.Fatalf("missing account must violate foreign key: %v", err)
	}
	if _, err := pool.Exec(t.Context(), "INSERT INTO public.accounts(id, password_hash, email) VALUES ('voice-owner', 'test-only', 'voice-owner@example.com')"); err != nil {
		t.Fatal(err)
	}
	for _, setting := range []string{"speech_provider = 'invalid'", "silence_timeout_seconds = -1", "keep_loaded_seconds = -2"} {
		if _, err := pool.Exec(t.Context(), "INSERT INTO public.voice_settings(account_id, tenant_id) VALUES ('voice-owner', 'tenant-local') ON CONFLICT DO NOTHING"); err != nil {
			t.Fatal(err)
		}
		_, err := pool.Exec(t.Context(), "UPDATE public.voice_settings SET "+setting)
		if !errors.As(err, &pgError) || pgError.Code != "23514" {
			t.Fatalf("invalid preference must violate check: %s: %v", setting, err)
		}
	}
	if _, err := pool.Exec(t.Context(), "DELETE FROM public.accounts WHERE id = 'voice-owner'"); err != nil {
		t.Fatal(err)
	}
	var remaining int
	if err := pool.QueryRow(t.Context(), "SELECT count(*) FROM public.voice_settings").Scan(&remaining); err != nil || remaining != 0 {
		t.Fatalf("account deletion must cascade: count=%d error=%v", remaining, err)
	}
}
