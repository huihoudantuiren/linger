//go:build pi_integration && pi_tool_benchmark && linux

package native

import (
	"fmt"
	"os"
	"path/filepath"
	"testing"
)

func TestPiToolGranularitySlowModel(t *testing.T) {
	if *piToolOutput == "" || *piToolRounds != 3 {
		t.Fatal("provide a fresh output directory and exactly three supplement rounds")
	}
	output, err := filepath.Abs(*piToolOutput)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(output, 0o700); err != nil {
		t.Fatal(err)
	}
	piEnableResidency(t, 2)
	arms := []string{"serial-turns", "overlap-two", "native-batch"}
	workloads := []string{"independent-sqlite", "dependent-sqlite", "model-only"}
	piToolWriteJSON(t, filepath.Join(output, "plan.json"), map[string]any{
		"rounds": 3, "model_ms": []int{2000}, "arms": arms, "workloads": workloads,
		"evidence": "separate slow fake-model sensitivity; not real LLM performance",
	})
	for round := 0; round < 3; round++ {
		for _, workload := range workloads {
			for position := range arms {
				arm := arms[(position+round)%len(arms)]
				id := fmt.Sprintf("r%d-%s-m2000-%s", round, workload, arm)
				if !t.Run(id, func(t *testing.T) { piRunToolTrial(t, output, id, round, workload, 2000, arm) }) {
					t.Fatal("supplement stopped after a failed attempt; preserve this directory")
				}
			}
		}
	}
}
