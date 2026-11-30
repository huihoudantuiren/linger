//go:build pi_integration && pi_tool_benchmark && linux

package native

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"
)

var (
	piToolOutput = flag.String("tool-granularity-output", "", "fresh private result directory")
	piToolRounds = flag.Int("tool-granularity-rounds", 6, "one qualification round or six measured rounds")
)

type piToolInterval struct {
	Workflow string  `json:"workflow"`
	Kind     string  `json:"kind"`
	StartMS  float64 `json:"start_ms"`
	EndMS    float64 `json:"end_ms"`
}

type piToolResources struct {
	RootFreeGiB float64 `json:"root_free_gib"`
	WorkFreeGiB float64 `json:"work_free_gib"`
	MemFreeGiB  float64 `json:"mem_available_gib"`
	Load1       float64 `json:"load_1"`
	CPUs        int     `json:"logical_cpus"`
}

type piToolTrial struct {
	ID            string            `json:"id"`
	Round         int               `json:"round"`
	Workload      string            `json:"workload"`
	Arm           string            `json:"arm"`
	ModelMS       int               `json:"model_ms"`
	Status        string            `json:"status"`
	PreparationMS float64           `json:"preparation_ms"`
	BatchMS       float64           `json:"batch_ms"`
	FlowMS        []float64         `json:"flow_ms"`
	ModelRequests int               `json:"model_requests"`
	ToolCalls     int               `json:"tool_calls"`
	PeakBackend   int32             `json:"peak_backend"`
	PeakTools     int               `json:"peak_tools"`
	ToolCPUMS     float64           `json:"tool_cpu_ms"`
	ToolMaxRSSKiB int64             `json:"tool_max_rss_kib"`
	NativeReuses  int               `json:"native_reuses"`
	OutputHashes  map[string]string `json:"output_sha256"`
	Intervals     []piToolInterval  `json:"intervals"`
	Resources     piToolResources   `json:"resources"`
	Errors        []string          `json:"errors"`
}

func piToolResourceSnapshot(t *testing.T, directory string) piToolResources {
	t.Helper()
	free := func(path string) float64 {
		var s syscall.Statfs_t
		if err := syscall.Statfs(path, &s); err != nil {
			t.Fatal(err)
		}
		return float64(s.Bavail) * float64(s.Bsize) / (1 << 30)
	}
	mem, err := os.ReadFile("/proc/meminfo")
	if err != nil {
		t.Fatal(err)
	}
	var available float64
	for _, line := range strings.Split(string(mem), "\n") {
		fields := strings.Fields(line)
		if len(fields) >= 2 && fields[0] == "MemAvailable:" {
			available, err = strconv.ParseFloat(fields[1], 64)
			if err != nil {
				t.Fatal(err)
			}
		}
	}
	load, err := os.ReadFile("/proc/loadavg")
	if err != nil {
		t.Fatal(err)
	}
	load1, err := strconv.ParseFloat(strings.Fields(string(load))[0], 64)
	if err != nil {
		t.Fatal(err)
	}
	return piToolResources{free("/"), free(directory), available / (1 << 20), load1, runtime.NumCPU()}
}

func piToolWriteJSON(t *testing.T, path string, value any) {
	t.Helper()
	data, err := json.MarshalIndent(value, "", "  ")
	if err != nil {
		t.Fatal(err)
	}
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o600)
	if err != nil {
		t.Fatal(err)
	}
	_, err = f.Write(append(data, '\n'))
	closeErr := f.Close()
	if err != nil {
		t.Fatal(err)
	}
	if closeErr != nil {
		t.Fatal(closeErr)
	}
}

type piToolCommand struct{ stage, command string }

func piToolResponse(w http.ResponseWriter, workflow string, commands []piToolCommand) {
	if len(commands) == 0 {
		piAdmissionSSE(w, workflow, "")
		return
	}
	calls := make([]any, 0, len(commands))
	for index, command := range commands {
		args, _ := json.Marshal(map[string]string{"command": command.command})
		calls = append(calls, map[string]any{"index": index, "id": workflow + "-" + command.stage,
			"type": "function", "function": map[string]any{"name": "bash", "arguments": string(args)}})
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Trailer", piAdmissionStopTrailer)
	for index, delta := range []map[string]any{{"role": "assistant", "tool_calls": calls}, {}} {
		var finish any
		if index == 1 {
			finish = "tool_calls"
		}
		chunk, _ := json.Marshal(map[string]any{"id": "fixture-" + workflow, "object": "chat.completion.chunk", "model": "fixture", "created": 1,
			"choices": []any{map[string]any{"index": 0, "delta": delta, "finish_reason": finish}}})
		_, _ = fmt.Fprintf(w, "data: %s\n\n", chunk)
	}
	_, _ = io.WriteString(w, "data: [DONE]\n\n")
	w.(http.Flusher).Flush()
	w.Header().Set(piAdmissionStopTrailer, "true")
}

func piToolPeak(intervals []piToolInterval) int {
	type point struct {
		at    float64
		delta int
	}
	var points []point
	for _, interval := range intervals {
		if interval.Kind == "tool" {
			points = append(points, point{interval.StartMS, 1}, point{interval.EndMS, -1})
		}
	}
	sort.Slice(points, func(i, j int) bool {
		if points[i].at == points[j].at {
			return points[i].delta < points[j].delta
		}
		return points[i].at < points[j].at
	})
	active, peak := 0, 0
	for _, p := range points {
		active += p.delta
		peak = max(peak, active)
	}
	return peak
}

func TestPiToolGranularity(t *testing.T) {
	if *piToolOutput == "" || (*piToolRounds != 1 && *piToolRounds != 6) {
		t.Fatal("provide a fresh -tool-granularity-output and one qualification or six measured rounds")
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
	piToolWriteJSON(t, filepath.Join(output, "plan.json"), map[string]any{
		"rounds": *piToolRounds, "model_ms": []int{0, 80}, "arms": arms,
		"workloads": []string{"independent-sqlite", "dependent-sqlite", "model-only"},
		"evidence":  "warm native Runtime, real local tools, scripted fake model; not real LLM performance",
	})
	for round := 0; round < *piToolRounds; round++ {
		for _, workload := range []string{"independent-sqlite", "dependent-sqlite", "model-only"} {
			for _, modelMS := range []int{0, 80} {
				for position := range arms {
					arm := arms[(position+round)%len(arms)]
					id := fmt.Sprintf("r%d-%s-m%d-%s", round, workload, modelMS, arm)
					if !t.Run(id, func(t *testing.T) { piRunToolTrial(t, output, id, round, workload, modelMS, arm) }) {
						t.Fatal("matrix stopped after a failed attempt; preserve this output directory")
					}
				}
			}
		}
	}
}

func piRunToolTrial(t *testing.T, output, id string, round int, workload string, modelMS int, arm string) {
	t.Helper()
	trial := piToolTrial{ID: id, Round: round, Workload: workload, Arm: arm, ModelMS: modelMS, Status: "failed",
		FlowMS: make([]float64, 2), OutputHashes: map[string]string{}, Errors: []string{}}
	directory := filepath.Join(output, id)
	if err := os.Mkdir(directory, 0o700); err != nil {
		t.Fatal(err)
	}
	defer func() { piToolWriteJSON(t, filepath.Join(directory, "trial.json"), trial) }()
	trial.Resources = piToolResourceSnapshot(t, output)
	r := trial.Resources
	if r.WorkFreeGiB < 5 || r.RootFreeGiB < .25 || r.MemFreeGiB < 2 || r.Load1 > .8*float64(r.CPUs) {
		trial.Errors = append(trial.Errors, "resource stop before dispatch")
		t.Fatalf("resource stop: %+v", r)
	}
	setupStarted := time.Now()
	var start time.Time
	var mu sync.Mutex
	var modelIntervals []piToolInterval
	var backendErrors []string
	var active, peak, calls atomic.Int32
	var backendDone sync.WaitGroup
	commands := map[string][]piToolCommand{}
	trace := &piAdmissionTrace{changed: make(chan struct{})}
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		backendDone.Add(1)
		defer backendDone.Done()
		data, _ := io.ReadAll(io.LimitReader(req.Body, 1<<20))
		prompt, _, err := piAdmissionInput(data)
		if err != nil {
			mu.Lock()
			backendErrors = append(backendErrors, err.Error())
			mu.Unlock()
			http.Error(w, "invalid fixture", 400)
			return
		}
		var payload piAdmissionPayload
		_ = json.Unmarshal(data, &payload)
		completed := 0
		for _, message := range payload.Messages {
			if message.Role == "tool" {
				completed++
			}
		}
		calls.Add(1)
		n := active.Add(1)
		for old := peak.Load(); n > old; old = peak.Load() {
			if peak.CompareAndSwap(old, n) {
				break
			}
		}
		began := time.Now()
		if modelMS > 0 {
			time.Sleep(time.Duration(modelMS) * time.Millisecond)
		}
		var chosen []piToolCommand
		mu.Lock()
		plan := commands[prompt.Workflow]
		epoch := start
		mu.Unlock()
		if completed < len(plan) {
			count := 1
			if arm == "native-batch" && workload == "independent-sqlite" && completed == 0 {
				count = 2
			}
			chosen = plan[completed : completed+count]
		}
		piToolResponse(w, prompt.Workflow, chosen)
		ended := time.Now()
		active.Add(-1)
		mu.Lock()
		modelIntervals = append(modelIntervals, piToolInterval{prompt.Workflow, "model", float64(began.Sub(epoch)) / float64(time.Millisecond), float64(ended.Sub(epoch)) / float64(time.Millisecond)})
		mu.Unlock()
	}))
	t.Cleanup(backend.Close)
	gate := piNewAdmissionGate(t, backend, trace)
	python, err := exec.LookPath("python3")
	if err != nil {
		t.Fatal(err)
	}
	toolSource, err := os.ReadFile("testdata/tool_granularity.py")
	if err != nil {
		t.Fatal(err)
	}
	quote := func(s string) string { return "'" + strings.ReplaceAll(s, "'", "'\"'\"'") + "'" }
	homes := []*piAdmissionHome{piNewAdmissionHome(t, gate, ""), piNewAdmissionHome(t, gate, "")}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	for index, home := range homes {
		workflow := string(rune('A' + index))
		home.profile.ContextKey = "tool-fixture-" + home.dir
		home.profile.AgentID = "tool-fixture-" + workflow
		t.Cleanup(func() { _, _ = StopParkedResidentsForContext(home.profile.ContextKey) })
		if workload != "model-only" {
			if err := os.WriteFile(filepath.Join(home.dir, "tool.py"), toolSource, 0o600); err != nil {
				t.Fatal(err)
			}
			var input strings.Builder
			for key := 0; key < 20000; key++ {
				fmt.Fprintf(&input, "{\"key\":%d,\"value\":%d}\n", key, key%997)
			}
			if err := os.WriteFile(filepath.Join(home.dir, "input.jsonl"), []byte(input.String()), 0o600); err != nil {
				t.Fatal(err)
			}
			for _, stage := range []string{"left", "right", "merge"} {
				command := quote(python) + " tool.py " + stage
				if workload == "dependent-sqlite" {
					command += " --dependent"
				}
				mu.Lock()
				commands[workflow] = append(commands[workflow], piToolCommand{stage, command})
				mu.Unlock()
			}
		}
		rt, err := Open("pi", home.profile)
		if err != nil {
			t.Fatal(err)
		}
		encoded, _ := json.Marshal(piAdmissionPrompt{Workflow: workflow})
		run, err := rt.Start(ctx, string(encoded), RunSpec{Dir: home.dir, Model: "admission-fixture/fixture", Effort: "off", AssignSessionID: "fixture-" + workflow, PrepareOnly: true})
		if err != nil {
			t.Fatal(err)
		}
		_, outcome := piCollect(t, run)
		if outcome.Status != statusCompleted || !outcome.Parked {
			t.Fatalf("preparation failed: %+v", outcome)
		}
	}
	if calls.Load() != 0 {
		t.Fatal("preparation unexpectedly called the backend")
	}
	trial.PreparationMS = float64(time.Since(setupStarted)) / float64(time.Millisecond)
	mu.Lock()
	start = time.Now()
	mu.Unlock()
	type completedRun struct {
		index     int
		flow      float64
		reused    bool
		tools     int
		intervals []piToolInterval
		errors    []string
	}
	finished := make(chan completedRun, 2)
	execute := func(index int) {
		result := completedRun{index: index}
		defer func() { result.flow = float64(time.Since(start)) / float64(time.Millisecond); finished <- result }()
		workflow := string(rune('A' + index))
		rt, err := Open("pi", homes[index].profile)
		if err != nil {
			result.errors = append(result.errors, err.Error())
			return
		}
		encoded, _ := json.Marshal(piAdmissionPrompt{Workflow: workflow})
		run, err := rt.Start(ctx, string(encoded), RunSpec{Dir: homes[index].dir, Model: "admission-fixture/fixture", Effort: "off", AssignSessionID: "fixture-" + workflow, Budget: 25 * time.Second})
		if err != nil {
			result.errors = append(result.errors, err.Error())
			return
		}
		pending := map[string]time.Time{}
		for event := range run.Events {
			if event.ProcessReused != nil && *event.ProcessReused {
				result.reused = true
			}
			if event.Kind == EventToolCall {
				pending[event.InvocationID] = event.ObservedAt
				result.tools++
			}
			if event.Kind == EventToolOutput {
				began, ok := pending[event.InvocationID]
				if !ok || began.IsZero() || event.ObservedAt.Before(began) {
					result.errors = append(result.errors, "unmatched tool event")
					continue
				}
				delete(pending, event.InvocationID)
				result.intervals = append(result.intervals, piToolInterval{workflow, "tool", float64(began.Sub(start)) / float64(time.Millisecond), float64(event.ObservedAt.Sub(start)) / float64(time.Millisecond)})
				if event.Status == "failed" {
					result.errors = append(result.errors, "native tool failed")
				}
			}
		}
		outcome := <-run.Outcome
		if outcome.Status != statusCompleted || outcome.Output != "done:"+workflow || outcome.ExitConfirmed || outcome.ExitUnconfirmed || !result.reused || len(pending) != 0 {
			result.errors = append(result.errors, fmt.Sprintf("native result status=%s exited=%t exit_uncertain=%t reused=%t pending=%d", outcome.Status, outcome.ExitConfirmed, outcome.ExitUnconfirmed, result.reused, len(pending)))
		}
	}
	if arm == "overlap-two" {
		go execute(0)
		go execute(1)
	} else {
		execute(0)
		execute(1)
	}
	for range 2 {
		result := <-finished
		trial.FlowMS[result.index] = result.flow
		trial.ToolCalls += result.tools
		trial.Intervals = append(trial.Intervals, result.intervals...)
		trial.Errors = append(trial.Errors, result.errors...)
		if result.reused {
			trial.NativeReuses++
		}
	}
	trial.BatchMS = float64(time.Since(start)) / float64(time.Millisecond)
	backendDone.Wait()
	mu.Lock()
	trial.Intervals = append(trial.Intervals, modelIntervals...)
	trial.Errors = append(trial.Errors, backendErrors...)
	mu.Unlock()
	trial.ModelRequests, trial.PeakBackend = int(calls.Load()), peak.Load()
	trial.PeakTools = piToolPeak(trial.Intervals)
	expectedRequests, expectedTools := 8, 6
	if workload == "model-only" {
		expectedRequests, expectedTools = 2, 0
	} else if workload == "independent-sqlite" && arm == "native-batch" {
		expectedRequests = 6
	}
	if trial.ModelRequests != expectedRequests || trial.ToolCalls != expectedTools || trial.PeakBackend != 1 || trial.PeakTools > 2 || trial.NativeReuses != 2 {
		trial.Errors = append(trial.Errors, "request/tool count, concurrency or reuse mismatch")
	}
	sum := func(n int) int { q, r := n/997, n%997; return q*997*996/2 + r*(r-1)/2 }
	for index, home := range homes {
		workflow := string(rune('A' + index))
		if stopped, err := StopParkedResidentsForContext(home.profile.ContextKey); stopped != 1 || err != nil {
			trial.Errors = append(trial.Errors, "resident cleanup unconfirmed")
		}
		if workload == "model-only" {
			continue
		}
		for stage, total := range map[string]int{"left": sum(10000), "right": sum(20000) - sum(10000), "merge": sum(20000)} {
			data, err := os.ReadFile(filepath.Join(home.dir, stage+".json"))
			rows := 10000
			if stage == "merge" {
				rows = 20000
			}
			if err != nil || string(data) != fmt.Sprintf("{\"rows\":%d,\"sum\":%d}\n", rows, total) {
				trial.Errors = append(trial.Errors, "tool effect mismatch")
				continue
			}
			name := workflow + "-" + stage + ".json"
			trial.OutputHashes[name] = fmt.Sprintf("%x", sha256.Sum256(data))
			if err := os.WriteFile(filepath.Join(directory, name), data, 0o600); err != nil {
				t.Fatal(err)
			}
			metrics, err := os.ReadFile(filepath.Join(home.dir, stage+"-metrics.json"))
			if err != nil {
				t.Fatal(err)
			}
			var values struct {
				CPUMS     float64 `json:"cpu_ms"`
				MaxRSSKiB int64   `json:"max_rss_kib"`
			}
			if err := json.Unmarshal(metrics, &values); err != nil {
				t.Fatal(err)
			}
			trial.ToolCPUMS += values.CPUMS
			trial.ToolMaxRSSKiB = max(trial.ToolMaxRSSKiB, values.MaxRSSKiB)
			if err := os.WriteFile(filepath.Join(directory, workflow+"-"+stage+"-metrics.json"), metrics, 0o600); err != nil {
				t.Fatal(err)
			}
		}
	}
	if len(trial.Errors) != 0 {
		t.Fatalf("trial invalid: %v", trial.Errors)
	}
	trial.Status = "passed"
	t.Logf("batch_ms=%.3f preparation_ms=%.3f calls=%d tools=%d peak_tools=%d", trial.BatchMS, trial.PreparationMS, trial.ModelRequests, trial.ToolCalls, trial.PeakTools)
}
