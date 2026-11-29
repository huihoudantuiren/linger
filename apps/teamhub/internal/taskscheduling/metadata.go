// Package taskscheduling holds the persisted scheduling intent for existing Tasks.
package taskscheduling

import (
	"errors"
	"math"
	"strings"
	"time"
	"unicode/utf8"
)

// Metadata is a complete replacement of a Task's scheduling policy. A missing
// override restores automatic scoring; a missing deadline clears the deadline.
type Metadata struct {
	BasePriority      float64    `json:"base_priority"`
	Importance        *float64   `json:"importance,omitempty"`
	Urgency           *float64   `json:"urgency,omitempty"`
	EventImpact       *float64   `json:"event_impact,omitempty"`
	DependencyImpact  *float64   `json:"dependency_impact,omitempty"`
	Deadline          *time.Time `json:"deadline,omitempty"`
	OverridePriority  *float64   `json:"override_priority,omitempty"`
	OverrideExpiresAt *time.Time `json:"override_expires_at,omitempty"`
	Reason            string     `json:"reason"`
	UpdatedAt         *time.Time `json:"updated_at,omitempty"`
}

// Validate rejects invalid scores and incomplete override policies.
func Validate(value Metadata) error {
	for _, score := range []*float64{&value.BasePriority, value.Importance, value.Urgency, value.EventImpact, value.DependencyImpact, value.OverridePriority} {
		if score != nil && (math.IsNaN(*score) || math.IsInf(*score, 0) || *score < 0 || *score > 100) {
			return errors.New("scheduling score must be between zero and one hundred")
		}
	}
	if strings.TrimSpace(value.Reason) == "" || utf8.RuneCountInString(value.Reason) > 1000 {
		return errors.New("scheduling reason is required and limited to 1000 characters")
	}
	if value.OverrideExpiresAt != nil && value.OverridePriority == nil {
		return errors.New("override expiry requires an override priority")
	}
	for _, timestamp := range []*time.Time{value.Deadline, value.OverrideExpiresAt} {
		if timestamp != nil && (timestamp.Year() < 1 || timestamp.Year() > 9999) {
			return errors.New("scheduling timestamp is invalid")
		}
	}
	return nil
}

// Event records the authenticated author and committed old and new policies.
type Event struct {
	ActorID    string    `json:"actor_id"`
	Old        *Metadata `json:"old,omitempty"`
	New        Metadata  `json:"new"`
	OccurredAt time.Time `json:"occurred_at"`
}
