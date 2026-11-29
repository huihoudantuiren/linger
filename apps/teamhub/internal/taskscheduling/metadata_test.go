package taskscheduling

import (
	"encoding/json"
	"math"
	"strings"
	"testing"
	"time"
)

func TestMetadataValidation(t *testing.T) {
	score := func(v float64) *float64 { return &v }
	expires := time.Date(2026, 11, 28, 15, 0, 0, 0, time.UTC)
	cases := []struct {
		name     string
		metadata Metadata
		valid    bool
	}{
		{"zero", Metadata{BasePriority: 0, Reason: "Lower importance"}, true},
		{"maximum override", Metadata{BasePriority: 20, OverridePriority: score(100), OverrideExpiresAt: &expires, Reason: "Due today"}, true},
		{"lower priority", Metadata{BasePriority: 90, OverridePriority: score(10), Reason: "Can wait"}, true},
		{"negative", Metadata{BasePriority: -1, Reason: "invalid"}, false},
		{"too high", Metadata{BasePriority: 101, Reason: "invalid"}, false},
		{"nonfinite", Metadata{BasePriority: math.NaN(), Reason: "invalid"}, false},
		{"infinite feature", Metadata{BasePriority: 50, Urgency: score(math.Inf(1)), Reason: "invalid"}, false},
		{"expiry without override", Metadata{BasePriority: 50, OverrideExpiresAt: &expires, Reason: "invalid"}, false},
		{"blank reason", Metadata{BasePriority: 50, Reason: "  "}, false},
		{"long reason", Metadata{BasePriority: 50, Reason: strings.Repeat("x", 1001)}, false},
	}
	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			if err := Validate(test.metadata); (err == nil) != test.valid {
				t.Fatalf("valid=%v, err=%v", test.valid, err)
			}
		})
	}
}

func TestMetadataRejectsAmbiguousTimestamp(t *testing.T) {
	var metadata Metadata
	if err := json.Unmarshal([]byte(`{"base_priority":50,"reason":"Due soon","deadline":"today at three"}`), &metadata); err == nil {
		t.Fatal("accepted an ambiguous deadline")
	}
}
