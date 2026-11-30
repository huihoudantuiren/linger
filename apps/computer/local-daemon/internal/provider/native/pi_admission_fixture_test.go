//go:build pi_integration && !windows

package native

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

// These opt-in fixtures use the installed Pi and the existing native Runtime.
// All provider URLs are owned loopback servers; no credentials are inherited.
type piAdmissionRecord struct {
	Kind string `json:"kind"`
	ID   string `json:"id"`
}

type piAdmissionTrace struct {
	mu      sync.Mutex
	records []piAdmissionRecord
	changed chan struct{}
}

func (s *piAdmissionTrace) add(kind, id string) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.records = append(s.records, piAdmissionRecord{kind, id})
	close(s.changed)
	s.changed = make(chan struct{})
}

func (s *piAdmissionTrace) snapshot() []piAdmissionRecord {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]piAdmissionRecord(nil), s.records...)
}

func (s *piAdmissionTrace) wait(t *testing.T, kind, id string) {
	t.Helper()
	deadline := time.NewTimer(25 * time.Second)
	defer deadline.Stop()
	for {
		s.mu.Lock()
		found := false
		for _, record := range s.records {
			found = found || record == (piAdmissionRecord{kind, id})
		}
		changed := s.changed
		s.mu.Unlock()
		if found {
			return
		}
		select {
		case <-changed:
		case <-deadline.C:
			t.Fatalf("missing %s/%s: %+v", kind, id, s.snapshot())
		}
	}
}

type piAdmissionPrompt struct {
	Workflow string `json:"workflow"`
	Tool     string `json:"tool,omitempty"`
}

type piAdmissionPayload struct {
	Model    string `json:"model"`
	Stream   bool   `json:"stream"`
	Messages []struct {
		Role    string          `json:"role"`
		Content json.RawMessage `json:"content"`
	} `json:"messages"`
}

func piAdmissionInput(data []byte) (piAdmissionPrompt, bool, error) {
	var request piAdmissionPayload
	if err := json.Unmarshal(data, &request); err != nil {
		return piAdmissionPrompt{}, false, err
	}
	if request.Model != "fixture" || !request.Stream {
		return piAdmissionPrompt{}, false, fmt.Errorf("unexpected model or stream mode")
	}
	var prompt piAdmissionPrompt
	hasTool := false
	for _, message := range request.Messages {
		if message.Role == "tool" {
			hasTool = true
		}
		if message.Role != "user" {
			continue
		}
		var text string
		if err := json.Unmarshal(message.Content, &text); err != nil {
			var parts []struct {
				Text string `json:"text"`
			}
			if err := json.Unmarshal(message.Content, &parts); err != nil || len(parts) != 1 {
				return prompt, false, fmt.Errorf("unexpected user content")
			}
			text = parts[0].Text
		}
		if err := json.Unmarshal([]byte(text), &prompt); err != nil {
			return prompt, false, err
		}
	}
	if prompt.Workflow == "" {
		return prompt, false, fmt.Errorf("missing fixture workflow")
	}
	return prompt, hasTool, nil
}

// piAdmissionGate is a test-only transport adapter, not a deployment proxy.
// Only a complete response with this owned backend's explicit stop trailer
// proves fixture completion. Ordinary OpenAI-compatible EOF is insufficient.
// Neither client cancellation nor an upstream transport error returns a permit.
type piAdmissionGate struct {
	server *httptest.Server
	client *http.Client
	permit chan struct{}
}

const piAdmissionStopTrailer = "X-Fixture-Work-Stopped"

func piNewAdmissionGate(t *testing.T, upstream *httptest.Server, trace *piAdmissionTrace) *piAdmissionGate {
	t.Helper()
	parsed, err := url.Parse(upstream.URL)
	if err != nil || parsed.Hostname() != "127.0.0.1" {
		t.Fatal("fixture upstream must be an owned loopback server")
	}
	ctx, cancel := context.WithCancel(context.Background())
	g := &piAdmissionGate{client: upstream.Client(), permit: make(chan struct{}, 1)}
	g.permit <- struct{}{}
	g.server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/v1/chat/completions" {
			http.Error(w, "fixture route refused", http.StatusNotFound)
			return
		}
		body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
		prompt, _, parseErr := piAdmissionInput(body)
		if err != nil || parseErr != nil {
			http.Error(w, "invalid fixture request", http.StatusBadRequest)
			return
		}
		trace.add("queued", prompt.Workflow)
		select {
		case <-r.Context().Done():
			trace.add("queued_cancelled", prompt.Workflow)
			return
		case <-ctx.Done():
			return
		case <-g.permit:
		}
		// Close the grant/cancel race before dispatching any upstream work.
		if r.Context().Err() != nil || ctx.Err() != nil {
			trace.add("queued_cancelled", prompt.Workflow)
			g.permit <- struct{}{}
			return
		}
		requestCtx, requestCancel := context.WithTimeout(ctx, 25*time.Second)
		defer requestCancel()
		request, err := http.NewRequestWithContext(requestCtx, http.MethodPost, upstream.URL+r.URL.Path, bytes.NewReader(body))
		if err != nil {
			panic(err)
		}
		request.Header.Set("Content-Type", "application/json")
		trace.add("dispatched", prompt.Workflow)
		response, err := g.client.Do(request)
		if err != nil {
			trace.add("unconfirmed", prompt.Workflow)
			http.Error(w, "fixture upstream unconfirmed", http.StatusBadGateway)
			return
		}
		defer response.Body.Close()
		w.Header().Set("Content-Type", response.Header.Get("Content-Type"))
		w.WriteHeader(response.StatusCode)
		flusher := w.(http.Flusher)
		flusher.Flush()
		buffer := make([]byte, 4096)
		connected := true
		for {
			n, readErr := response.Body.Read(buffer)
			if n > 0 && connected {
				_, writeErr := w.Write(buffer[:n])
				flusher.Flush()
				connected = writeErr == nil && r.Context().Err() == nil
			}
			if readErr == io.EOF {
				if response.StatusCode != http.StatusOK || response.Trailer.Get(piAdmissionStopTrailer) != "true" {
					trace.add("unconfirmed", prompt.Workflow)
					return
				}
				trace.add("released", prompt.Workflow)
				g.permit <- struct{}{}
				return
			}
			if readErr != nil {
				trace.add("unconfirmed", prompt.Workflow)
				return
			}
		}
	}))
	t.Cleanup(func() {
		cancel()
		g.server.Close()
		g.client.CloseIdleConnections()
	})
	return g
}

func piAdmissionSSE(w http.ResponseWriter, workflow, tool string) {
	delta := map[string]any{"role": "assistant", "content": "done:" + workflow}
	finish := "stop"
	if tool != "" {
		args, _ := json.Marshal(map[string]string{"command": tool})
		delta = map[string]any{"role": "assistant", "tool_calls": []any{map[string]any{
			"index": 0, "id": "tool-" + workflow, "type": "function",
			"function": map[string]any{"name": "bash", "arguments": string(args)},
		}}}
		finish = "tool_calls"
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Trailer", piAdmissionStopTrailer)
	chunk := func(delta map[string]any, reason any) {
		encoded, _ := json.Marshal(map[string]any{
			"id": "fixture-" + workflow, "object": "chat.completion.chunk", "created": 1, "model": "fixture",
			"choices": []any{map[string]any{"index": 0, "delta": delta, "finish_reason": reason}},
		})
		_, _ = fmt.Fprintf(w, "data: %s\n\n", encoded)
	}
	chunk(delta, nil)
	chunk(map[string]any{}, finish)
	_, _ = io.WriteString(w, "data: [DONE]\n\n")
	w.(http.Flusher).Flush()
	w.Header().Set(piAdmissionStopTrailer, "true")
}

type piAdmissionHome struct {
	dir     string
	profile Profile
}

func piNewAdmissionHome(t *testing.T, gate *piAdmissionGate, extension string) *piAdmissionHome {
	t.Helper()
	computer, err := filepath.Abs("../../../..")
	if err != nil {
		t.Fatal(err)
	}
	program := filepath.Join(computer, "node_modules", ".bin", "pi")
	if _, err := os.Stat(program); err != nil {
		t.Fatalf("install this worktree's pinned dependencies before pi_integration: %v", err)
	}
	node, err := exec.LookPath("node")
	if err != nil {
		t.Fatal(err)
	}
	root := t.TempDir()
	agent := filepath.Join(root, "agent")
	dir := filepath.Join(root, "workspace")
	for _, path := range []string{agent, dir} {
		if err := os.Mkdir(path, 0o700); err != nil {
			t.Fatal(err)
		}
	}
	writeJSON := func(name string, value any) {
		data, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(agent, name), data, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	writeJSON("models.json", map[string]any{"providers": map[string]any{"admission-fixture": map[string]any{
		"baseUrl": gate.server.URL + "/v1", "api": "openai-completions", "apiKey": "fixture-only",
		"models": []any{map[string]any{"id": "fixture", "contextWindow": 32768, "maxTokens": 512}},
	}}})
	writeJSON("settings.json", map[string]any{
		"retry":      map[string]any{"enabled": false, "provider": map[string]any{"maxRetries": 0}},
		"compaction": map[string]any{"enabled": false}, "enableAnalytics": false, "enableInstallTelemetry": false,
	})
	if extension == "" {
		extension = filepath.Join(computer, "tools", "pi-mcp.mjs")
	}
	return &piAdmissionHome{dir: dir, profile: Profile{
		Program: program, ManagedMCPExtension: extension, Logger: slog.New(slog.NewTextHandler(io.Discard, nil)),
		Env: map[string]string{
			"HOME": root, "PATH": filepath.Dir(node) + ":/usr/bin:/bin", "PI_CODING_AGENT_DIR": agent,
			piSessionRootKey: filepath.Join(root, "sessions"), "TMPDIR": root,
		},
	}}
}

func (h *piAdmissionHome) start(t *testing.T, ctx context.Context, prompt piAdmissionPrompt) *Run {
	t.Helper()
	rt, err := Open("pi", h.profile)
	if err != nil {
		t.Fatal(err)
	}
	encoded, _ := json.Marshal(prompt)
	run, err := rt.Start(ctx, string(encoded), RunSpec{
		Dir: h.dir, Model: "admission-fixture/fixture", Effort: "off", Budget: 25 * time.Second,
		AssignSessionID: "fixture-" + prompt.Workflow,
	})
	if err != nil {
		t.Fatal(err)
	}
	return run
}

func piAdmissionCompleted(t *testing.T, run *Run, workflow string) {
	t.Helper()
	_, outcome := piCollect(t, run)
	if outcome.Status != statusCompleted || outcome.Output != "done:"+workflow || !outcome.ExitConfirmed {
		t.Fatalf("unexpected fixture outcome: %+v", outcome)
	}
}
