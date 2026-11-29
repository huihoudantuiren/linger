// Command live-proof exercises the actual Linger native Pi adapter and transcript resume.
// Copy this source beneath apps/computer/local-daemon before running it so Go's
// internal-package boundary remains intact. No TeamHub or browser proof is implied.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/simplexai-labs/linger/apps/computer/local-daemon/internal/provider/native"
)

func main() {
	if len(os.Args) != 5 && len(os.Args) != 6 {
		panic("usage: live-proof PI_PROGRAM PRIVATE_ROOT MODEL OUTPUT")
	}
	program, root, model, output := os.Args[1], os.Args[2], os.Args[3], os.Args[4]
	workspace := filepath.Join(root, "workspace")
	if err := os.MkdirAll(workspace, 0700); err != nil {
		panic(err)
	}
	if err := os.WriteFile(filepath.Join(workspace, "input.txt"), []byte("LINGER_NATIVE_PROOF_7C92\n"), 0600); err != nil {
		panic(err)
	}
	runtime, err := native.Open("pi", native.Profile{Program: program, ContextKey: "dynamic-proof", Env: map[string]string{"PATH": os.Getenv("PATH"), "TMPDIR": root, "LINGER_PI_SESSION_ROOT": filepath.Join(root, "sessions"), "PI_CODING_AGENT_DIR": filepath.Join(root, "pi"), "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}, TempBase: root})
	if err != nil {
		panic(err)
	}
	defer native.StopAllParkedResidents()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	var outcomes []native.Outcome
	var events [][]native.Event
	session := ""
	prompts := []string{"Use the read tool exactly once to read input.txt. Then reply with only the exact file contents, without formatting. Do not run commands or modify anything.", "Without calling any tool, reply with the exact marker you read in the preceding turn, and nothing else."}
	if len(os.Args) == 6 {
		session = os.Args[5]
		prompts = prompts[:1]
	}
	initialSession := session
	for _, prompt := range prompts {
		spec := native.RunSpec{Dir: workspace, Model: model, Budget: 240 * time.Second, Effort: "off", SystemPrompt: "You are running a bounded read-only verification. Follow the user's instructions exactly. Never access any file except input.txt in the current directory. Do not call tools unless explicitly requested.", ResumeID: session, ResumeRequired: session != ""}
		run, err := runtime.Start(ctx, prompt, spec)
		if err != nil {
			panic(err)
		}
		var turnEvents []native.Event
		for event := range run.Events {
			turnEvents = append(turnEvents, event)
		}
		outcome := <-run.Outcome
		outcomes = append(outcomes, outcome)
		events = append(events, turnEvents)
		session = outcome.SessionID
		if outcome.Status != "completed" {
			break
		}
	}
	passed := len(outcomes) == 2 || (initialSession != "" && len(outcomes) == 1 && outcomes[0].SessionID == initialSession)
	for _, outcome := range outcomes {
		passed = passed && outcome.Status == "completed" && strings.TrimSpace(outcome.Output) == "LINGER_NATIVE_PROOF_7C92"
	}
	if len(outcomes) == 2 {
		passed = passed && outcomes[0].SessionID != "" && outcomes[0].SessionID == outcomes[1].SessionID
	}
	report := map[string]any{"experiment_type": "real_linger_native_pi_runtime", "timestamp_utc": time.Now().UTC().Format(time.RFC3339), "passed": passed, "resumed_interrupted_session": initialSession, "outcomes": outcomes, "events": events, "scope": "Native Pi adapter, real local LLM, real read tool and retained session resume. TeamHub, Task scheduling, dashboard and preemption are separate proofs."}
	data, _ := json.MarshalIndent(report, "", "  ")
	if err := os.WriteFile(output, append(data, '\n'), 0600); err != nil {
		panic(err)
	}
	fmt.Printf("native Pi turns=%d passed=%v\n", len(outcomes), passed)
	if !passed {
		_, _ = native.StopAllParkedResidents()
		os.Exit(1)
	}
}
